"""Les appels au modèle : une seule façon de les faire, quel que soit le modèle du jour.

`en_flux` (analyse, mémoire, import d'un ancien mémoire) et `repondre` (tâches courtes, réponse d'un bloc) sont les deux
seules portes vers les messages d'Anthropic. Ce qu'elles garantissent à tous leurs appelants :
- une réponse se lit par ses blocs de TEXTE : un modèle récent réfléchit avant d'écrire, et sa réflexion n'en porte pas ;
- une demande déclinée (`stop_reason: refusal`), une réponse sans texte, ou illisible pour l'appelant (`lisible`), n'est
  jamais rendue comme une réponse ;
- une coupure, une limite de débit ou une surcharge se réessaie, même quand elle tombe au milieu d'un flux ;
- un modèle qui décline, n'accepte pas la demande, n'existe plus ou reste surchargé laisse la place au modèle de secours
  du rôle (`modeles.parametres(…, secours=True)`) ;
- chaque essai payé va au journal et à la collecte des jetons (`services/jetons.py`), au nom du modèle qui l'a servi.

Les deux sont synchrones : côté API, toujours dans un fil (`asyncio.to_thread`).
"""
from __future__ import annotations

import json
import logging
import time
from typing import Callable, Mapping, NamedTuple, Optional

import anthropic
import httpx
from json_repair import repair_json

from services.ai import modeles
from services.jetons import ligne_jetons, ligne_jetons_interrompu
from services.journaux import motif

logger = logging.getLogger(__name__)

ESSAIS_D_UN_FLUX = 3
PAS_D_AVANCEMENT_S = 0.3        # au plus trois signes d'avancement par seconde
DELAI_COURT_S = 120.0           # une tâche courte : quelqu'un attend devant l'écran
# Rien ne dit, pendant qu'un modèle réfléchit, ce qu'il a déjà écrit : un flux coupé alors se compte au temps passé.
JETONS_DE_REFLEXION_PAR_S = 150
# Un appel d'un bloc au-delà de 21 333 jetons de sortie est refusé par les SDK récents (réponse trop longue sans flux).
SORTIE_MAX_SANS_FLUX = 21_000

# Ce qu'une erreur veut dire, et l'attente (secondes) avant chaque nouvel essai. Débit : la fenêtre d'une minute se vide.
RESEAU, DEBIT, SURCHARGE, MODELE, AUTRE = "reseau", "debit", "surcharge", "modele", "autre"
_ATTENTES_D_UN_FLUX: Mapping[str, tuple[int, ...]] = {RESEAU: (3, 3), DEBIT: (20, 45), SURCHARGE: (5, 5)}
_ERREURS_EN_COURS_DE_FLUX = {"rate_limit_error": DEBIT, "overloaded_error": SURCHARGE, "api_error": SURCHARGE,
                             "timeout_error": SURCHARGE}
_CLES_USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


class SansReponse(Exception):
    """Le modèle a répondu, et ses jetons sont payés, mais rien de ce qu'il rend ne sert."""


class Refus(SansReponse):
    """Il a décliné la demande : ce qu'il a pu commencer à écrire ne sert pas."""


class ReponseVide(SansReponse):
    """Il n'a écrit aucun texte (sa réflexion a pris toute la place, par exemple)."""


class ReponseIllisible(SansReponse):
    """Il a écrit autre chose que ce qui lui était demandé (l'appelant n'y trouve rien à lire)."""


class FluxInacheve(Exception):
    """Le flux s'est terminé sans la fin du message : le texte reçu n'est pas entier."""


class Reponse(NamedTuple):
    texte: str
    modele: str               # celui qui a répondu (le modèle de secours, s'il a fallu)
    usage: dict               # les quatre comptes de jetons, réponses rejetées comprises, et « modele »
    arret: Optional[str]      # « end_turn », « max_tokens »…
    duree_s: float


def texte_de(message: object) -> str:
    """Le texte d'une réponse d'un bloc. Le SDK installé donne aussi un attribut `text`, vide (`None`), aux blocs de réflexion."""
    return "".join(bloc.text for bloc in message.content if getattr(bloc, "type", "text") == "text")


def modele_de(usage: dict, role: str) -> str:
    """Le modèle à inscrire au registre des coûts : celui qui a répondu (`Reponse.usage`), sinon celui du rôle."""
    return usage.get("modele") or modeles.modele_pour(role)


def objet_json(texte: str) -> dict:
    """L'objet JSON d'une réponse, réparé s'il est abîmé ou coupé ; {} s'il n'y en a pas."""
    debut = texte.find("{")
    if debut == -1:
        return {}
    try:
        return json.JSONDecoder().raw_decode(texte, debut)[0]
    except json.JSONDecodeError:
        try:
            repare = repair_json(texte[debut:], return_objects=True)
        except Exception:
            return {}
        # Une note qui suit l'objet, avec ses propres accolades, donne une liste : l'objet d'abord.
        return next((o for o in (repare if isinstance(repare, list) else [repare]) if isinstance(o, dict)), {})


def nature(erreur: BaseException) -> str:
    """Ce que veut dire l'erreur d'un appel : réseau, débit, surcharge, modèle (l'essayer ailleurs) ou autre (rien à réessayer).

    Au milieu d'un flux, le SDK rend une erreur du service avec le statut 200 de la réponse déjà ouverte : c'est son corps
    qui dit laquelle. Une coupure y arrive telle que la bibliothèque HTTP la lève."""
    if isinstance(erreur, (anthropic.APIConnectionError, httpx.TransportError, FluxInacheve)):
        return RESEAU
    if isinstance(erreur, SansReponse):
        return MODELE
    if not isinstance(erreur, anthropic.APIStatusError):
        return AUTRE
    corps = erreur.body if isinstance(erreur.body, dict) else {}
    detail = corps.get("error")
    dite = _ERREURS_EN_COURS_DE_FLUX.get(detail.get("type")) if isinstance(detail, dict) else None
    if erreur.status_code == 429:
        return DEBIT
    if erreur.status_code >= 500:
        return SURCHARGE
    if erreur.status_code in (400, 403, 404):
        return MODELE
    return dite or AUTRE


def en_flux(client: "anthropic.Anthropic", role: str, *, systeme, message, sortie: int, etape: str,
            temperature: Optional[float] = None, avant_essai: Optional[Callable[[], None]] = None,
            au_fil: Optional[Callable[[int], None]] = None, lisible: Optional[Callable[[str], bool]] = None) -> Reponse:
    """Un appel en flux, trois essais au plus. `sortie` : jetons de texte au plus, la réflexion en plus.

    `avant_essai` est appelée avant chaque essai (garde de coût) : ce qu'elle lève arrête tout. `au_fil` reçoit le nombre de
    caractères reçus. `lisible` dit si le texte est ce qui était demandé. Lève l'erreur du dernier essai."""
    def un_essai(reglages: dict) -> Reponse:
        debut = dernier_signe = time.monotonic()
        premier_texte: Optional[float] = None
        recu, flux = "", None
        try:
            with client.messages.stream(**reglages, system=systeme,
                                        messages=[{"role": "user", "content": message}]) as flux:
                for morceau in flux.text_stream:
                    premier_texte = premier_texte or time.monotonic()
                    recu += morceau
                    if au_fil is not None and time.monotonic() - dernier_signe >= PAS_D_AVANCEMENT_S:
                        au_fil(len(recu))
                        dernier_signe = time.monotonic()
                fin = flux.get_final_message()
            arret = getattr(fin, "stop_reason", "inconnu")
            if arret is None:
                raise FluxInacheve(f"{reglages['model']} : flux terminé sans la fin du message")
        except Exception:
            # Un flux coupé après son démarrage est payé : ses jetons vont au journal, à la collecte et à la garde de coût.
            reflexion = min(reglages["max_tokens"] - sortie,
                            int(((premier_texte or time.monotonic()) - debut) * JETONS_DE_REFLEXION_PAR_S))
            coupee = ligne_jetons_interrompu(etape, reglages["model"], flux, recu, reflexion)
            if coupee:
                print(coupee, flush=True)
            raise
        usage = getattr(fin, "usage", None)
        print(ligne_jetons(etape, reglages["model"], usage), flush=True)
        return Reponse(recu, reglages["model"], _en_dict(usage), arret, time.monotonic() - debut)

    return _essayer(un_essai, role, etape, ESSAIS_D_UN_FLUX, _ATTENTES_D_UN_FLUX, avant_essai, lisible,
                    sortie=sortie, temperature=temperature)


def repondre(role: str, systeme: str, message: str, sortie: int, etape: str, *, effort: Optional[str] = None,
             delai_s: float = DELAI_COURT_S) -> Reponse:
    """Un appel court, réponse d'un bloc. Le SDK réessaie une fois le réseau, le débit et la surcharge ; ici, seul le modèle
    de secours est essayé en plus. `effort` : celui de l'appel, s'il est plus simple que son rôle."""
    from config import get_settings
    client = anthropic.Anthropic(api_key=get_settings().ANTHROPIC_API_KEY, timeout=delai_s, max_retries=1)

    def un_essai(reglages: dict) -> Reponse:
        debut = time.monotonic()
        reglages = {**reglages, "max_tokens": min(reglages["max_tokens"], SORTIE_MAX_SANS_FLUX)}
        rendu = client.messages.create(**reglages, system=systeme, messages=[{"role": "user", "content": message}])
        usage = getattr(rendu, "usage", None)
        print(ligne_jetons(etape, reglages["model"], usage), flush=True)
        return Reponse(texte_de(rendu), reglages["model"], _en_dict(usage), getattr(rendu, "stop_reason", None),
                       time.monotonic() - debut)

    return _essayer(un_essai, role, etape, 2, {SURCHARGE: (0,)}, None, None, sortie=sortie, effort=effort)


def _essayer(un_essai: Callable[[dict], Reponse], role: str, etape: str, essais: int, attentes: Mapping[str, tuple[int, ...]],
             avant_essai: Optional[Callable[[], None]], lisible: Optional[Callable[[str], bool]], **demande) -> Reponse:
    """Joue `un_essai` jusqu'à une réponse. Un modèle en cause passe la main tout de suite ; une surcharge, au dernier essai."""
    modeles.rafraichir()
    secours, payes = False, []
    for rang in range(1, essais + 1):
        if avant_essai is not None:
            avant_essai()           # hors du `try` : un arrêt de coût n'est pas une panne à réessayer
        try:
            reponse = un_essai(modeles.parametres(role, secours=secours, **demande))
            payes.append(reponse.usage)
            rejet = _rejet(reponse, lisible)
            if rejet is not None:
                raise rejet(f"{reponse.modele} : arrêt {reponse.arret}")
            return reponse._replace(usage={**_somme(payes), "modele": reponse.modele})
        except Exception as erreur:
            quoi = nature(erreur)
            a_un_secours = not secours and modeles.a_un_secours(role)
            if rang == essais or not (a_un_secours if quoi == MODELE else quoi in attentes):
                raise
            logger.warning("Appel au modèle (%s), essai %d sur %d : %s", etape, rang, essais, motif(erreur))
            if a_un_secours and (quoi == MODELE or (quoi == SURCHARGE and rang == essais - 1)):
                secours = True
            if quoi in attentes:
                time.sleep(attentes[quoi][rang - 1])
    raise AssertionError("aucun essai demandé")


def _rejet(reponse: Reponse, lisible: Optional[Callable[[str], bool]]) -> "Optional[type[SansReponse]]":
    if reponse.arret == "refusal":
        return Refus
    if not reponse.texte.strip():
        return ReponseVide
    return ReponseIllisible if lisible is not None and not lisible(reponse.texte) else None


def _en_dict(usage: object) -> dict:
    lire = usage.get if isinstance(usage, dict) else (lambda cle, defaut=0: getattr(usage, cle, defaut))
    return {cle: int(lire(cle, 0) or 0) for cle in _CLES_USAGE}


def _somme(usages: list[dict]) -> dict:
    return {cle: sum(u[cle] for u in usages) for cle in _CLES_USAGE}
