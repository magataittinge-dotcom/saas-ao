"""Veille des modèles d'IA (étape 5 du plan coûts) : ce que l'API propose de plus récent que les modèles configurés.

- Le constat (`constater`) ne coûte rien et ne change rien : des lectures du catalogue (`GET /v1/models`, puis
  `GET /v1/models/{id}` pour un modèle configuré absent de la liste), sans aucun jeton.
- Le passage du lundi décide d'abord des nouvelles versions des familles en service (`adoption.py` : prix, examen payant,
  mise en service), sauf si `MODELES_ADOPTION_AUTO=false` ; puis il constate, et retient ce qu'il a déjà dit (un ensemble
  Redis). Un modèle d'une autre famille est signalé, jamais adopté : quelle famille sert quelle étape se décide à la main
  (docs/changer-de-modele.md).

Le constat dit, pour chaque rôle de `config/modeles_ia.py` servi par un modèle de messages : son modèle (variable de
rôle comprise), et s'il est déprécié (avec la date de retrait annoncée), retiré ou inconnu de l'API. Puis les modèles
actifs sortis après au moins un modèle configuré, avec leur tarif si Synorix a leur fiche ; pas ceux qu'une version plus
récente de leur famille a déjà remplacés ici.

Référence de l'API lue le 20/12/2026 : https://platform.claude.com/docs/en/api/models/list (champs `id`,
`display_name`, `created_at`, `line`, `lifecycle`, `retires_at` ; pagination `after_id` / `has_more`). La famille vient
du champ `line`, jamais du nom (« do not infer a line from the id »). Sans filtre, la liste rend les modèles actifs et
dépréciés : un modèle retiré n'y est plus, d'où la lecture à l'unité.

Le SDK épinglé (requirements.txt) n'a pas encore `client.models` : la lecture passe par `client.get`, qui porte la
clé, la version d'API, le délai et les relances du SDK. À remplacer par `client.models.list()` le jour où le SDK monte.

Deux entrées : la commande `scripts/veille_modeles_ia.py` (tout le constat, à la demande, sans mémoire) et le passage
hebdomadaire `tasks/veille_modeles_ia.py` (`passage_hebdomadaire` : un e-mail à l'exploitant seulement pour une décision,
une version qui attend, un modèle jamais signalé ou un modèle configuré à traiter).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

from models.version_ia import ADOPTEE
from services.ai import modeles
from services.ai.tarifs_officiels import PAGE as PAGE_TARIFS
from services.ai.tarifs_officiels import en_dollars
from services.journaux import motif

logger = logging.getLogger(__name__)

PROCEDURE = "docs/changer-de-modele.md"
JOURS_RETRAIT_PROCHE = 30     # un retrait à moins de 30 jours est redit à chaque passage hebdomadaire
CLE_MEMOIRE = "synorix:veille_modeles:signales"       # ensemble Redis : ce que le passage hebdomadaire a déjà signalé
_TAILLE_PAGE = 1000           # maximum de l'API
_PAGES_MAX = 20
_ETATS = {"active": "actif", "deprecated": "déprécié", "retired": "retiré"}


class VeilleErreur(Exception):
    """La liste des modèles n'a pas pu être lue. Le message est lisible tel quel et ne contient jamais la clé."""


@dataclass(frozen=True)
class ModeleAPI:
    id: str
    nom: str
    sorti_le: Optional[datetime]      # UTC naïf ; None = date de sortie inconnue
    famille: Optional[str]            # champ `line` de l'API
    etat: str                         # active, deprecated, retired
    retrait_le: Optional[datetime]


@dataclass(frozen=True)
class RoleSurveille:
    role: str
    modele: str                       # le nom configuré (variable de rôle, sinon la version la plus récente de sa famille)
    fiche: Optional[ModeleAPI]        # None = inconnu de l'API
    epingle: Optional[str] = None     # la variable d'environnement qui le force, s'il y en a une


@dataclass(frozen=True)
class Candidat:
    modele: ModeleAPI
    tarif: Optional[modeles.Tarif]            # None = Synorix n'a pas sa fiche
    roles_plus_anciens: tuple[str, ...]       # rôles dont le modèle est sorti avant
    roles_meme_famille: tuple[str, ...]       # parmi eux, ceux de la même famille


@dataclass(frozen=True)
class Alerte:
    cle: str                          # la même d'une semaine à l'autre tant que rien ne change
    texte: str
    urgente: bool                     # les appels échouent déjà, ou le retrait est à moins de 30 jours


@dataclass
class Constat:
    fait_le: datetime
    roles: list[RoleSurveille] = field(default_factory=list)
    candidats: list[Candidat] = field(default_factory=list)       # du plus récent au plus ancien
    alertes: list[Alerte] = field(default_factory=list)           # modèles configurés à traiter
    sans_date: list[ModeleAPI] = field(default_factory=list)      # actifs, non configurés, date de sortie inconnue


# ── Lecture de l'API ──────────────────────────────────────────────────────────────────────────────────────────────

def _client():
    import anthropic
    from config import get_settings
    cle = (get_settings().ANTHROPIC_API_KEY or "").strip()
    if not cle:
        raise VeilleErreur("ANTHROPIC_API_KEY est vide : la liste des modèles ne peut pas être lue.")
    return anthropic.Anthropic(api_key=cle, max_retries=1, timeout=15.0)


def _lire(client, chemin: str, params: Optional[dict] = None):
    """Une lecture (GET) par le SDK. `NotFoundError` remonte tel quel ; toute autre panne devient `VeilleErreur`."""
    import anthropic
    try:
        return client.get(chemin, cast_to=object, options={"params": params} if params else {})
    except anthropic.NotFoundError:
        raise
    except anthropic.APIStatusError as exc:
        raise VeilleErreur(f"L'API a répondu {exc.status_code} à la lecture des modèles.") from None
    except anthropic.APIConnectionError:
        raise VeilleErreur("L'API est injoignable : la liste des modèles n'a pas pu être lue.") from None
    except Exception as exc:
        raise VeilleErreur(f"Lecture des modèles impossible ({type(exc).__name__}).") from None


def _date(texte) -> Optional[datetime]:
    """RFC 3339 -> UTC naïf. Vide, illisible ou « époque » (date de sortie inconnue, selon la référence) : None."""
    if not isinstance(texte, str) or not texte.strip():
        return None
    try:
        lue = datetime.fromisoformat(texte.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if lue.tzinfo is not None:
        lue = lue.astimezone(timezone.utc).replace(tzinfo=None)
    return lue if lue.year >= 2000 else None


def _fiche(brut) -> Optional[ModeleAPI]:
    """Une entrée de l'API, lue champ par champ : un champ nouveau est ignoré, un champ absent prend une valeur neutre."""
    if not isinstance(brut, dict) or not isinstance(brut.get("id"), str) or not brut["id"]:
        return None
    famille = brut.get("line")
    etat = brut.get("lifecycle")
    return ModeleAPI(
        id=brut["id"],
        nom=brut["display_name"] if isinstance(brut.get("display_name"), str) and brut["display_name"] else brut["id"],
        sorti_le=_date(brut.get("created_at")),
        famille=famille if isinstance(famille, str) and famille else None,
        etat=etat if isinstance(etat, str) and etat else "active",
        retrait_le=_date(brut.get("retires_at")),
    )


def lister_modeles(client, taille_page: int = _TAILLE_PAGE) -> list[ModeleAPI]:
    """Tous les modèles de la liste (actifs et dépréciés), page par page."""
    lus: list[ModeleAPI] = []
    apres: Optional[str] = None
    for _ in range(_PAGES_MAX):
        params: dict = {"limit": taille_page}
        if apres:
            params["after_id"] = apres
        page = _lire(client, "/v1/models", params)
        donnees = page.get("data") if isinstance(page, dict) else None
        if not isinstance(donnees, list):
            raise VeilleErreur("Réponse inattendue de l'API : la liste des modèles est illisible.")
        lus += [fiche for fiche in map(_fiche, donnees) if fiche is not None]
        if not page.get("has_more") or not donnees:
            return lus
        suivant = page.get("last_id") or (donnees[-1].get("id") if isinstance(donnees[-1], dict) else None)
        if not suivant or suivant == apres:
            break
        apres = suivant
    raise VeilleErreur("La liste des modèles ne se termine pas : lecture abandonnée.")


def lire_modele(client, modele: str) -> Optional[ModeleAPI]:
    """La fiche d'un modèle par son identifiant ou son alias ; None si l'API ne le connaît pas (404)."""
    import anthropic
    try:
        return _fiche(_lire(client, "/v1/models/" + quote(modele, safe="")))
    except anthropic.NotFoundError:
        return None


# ── Le constat ────────────────────────────────────────────────────────────────────────────────────────────────────

def _jour(moment: Optional[datetime]) -> str:
    return moment.strftime("%d/%m/%Y") if moment else "date inconnue"


def _alerte(role: str, modele: str, fiche: Optional[ModeleAPI], maintenant: datetime) -> Optional[Alerte]:
    cle = f"{role}|{modele}|"
    if fiche is None:
        return Alerte(cle + "inconnu", f"{role} : {modele} est inconnu de l'API (retiré du catalogue ou mal nommé). "
                                       "Les appels de ce rôle échouent ou vont échouer.", True)
    if fiche.etat == "retired":
        return Alerte(cle + "retire", f"{role} : {modele} est retiré. Les appels de ce rôle échouent : choisir son "
                                      "remplaçant maintenant.", True)
    if fiche.etat == "deprecated":
        if fiche.retrait_le is None:
            return Alerte(cle + "deprecie", f"{role} : {modele} est déprécié, date de retrait non annoncée. Choisir "
                                            "son remplaçant avant le retrait.", False)
        jours = (fiche.retrait_le - maintenant).days
        dans = f"dans {jours} jours" if jours > 1 else "imminent"
        return Alerte(cle + f"deprecie|{fiche.retrait_le:%Y-%m-%d}",
                      f"{role} : {modele} est déprécié, retrait prévu le {_jour(fiche.retrait_le)} ({dans}). Choisir "
                      "son remplaçant avant le retrait.", jours <= JOURS_RETRAIT_PROCHE)
    return None


def constater(client=None, maintenant: Optional[datetime] = None, catalogue: Optional[list[ModeleAPI]] = None) -> Constat:
    """Compare le catalogue (celui donné, sinon lu ici) aux modèles configurés. Lève `VeilleErreur` si la liste ne peut pas être
    lue."""
    client = client or _client()
    constat = Constat(fait_le=maintenant or datetime.utcnow())
    catalogue = lister_modeles(client) if catalogue is None else catalogue
    par_id = {m.id: m for m in catalogue}
    hors_liste: dict[str, Optional[ModeleAPI]] = {}

    for role in modeles.roles_anthropic():
        try:
            modele = modeles.modele_pour(role)
        except modeles.ModeleSansTarif as exc:
            modele = exc.modele
            constat.alertes.append(Alerte(f"{role}|{modele}|sans-tarif", f"{role} : {modele} n'a pas de tarif dans "
                                          "config/modeles_ia.py. L'API de Synorix refuse de démarrer dans cet état.",
                                          True))
        fiche = par_id.get(modele)
        if fiche is None:
            if modele not in hors_liste:
                hors_liste[modele] = lire_modele(client, modele)
            fiche = hors_liste[modele]
        constat.roles.append(RoleSurveille(role, modele, fiche, (modeles.forcee(role) or (None, None))[1]))
        alerte = _alerte(role, modele, fiche, constat.fait_le)
        if alerte:
            constat.alertes.append(alerte)

    configures = {r.modele for r in constat.roles} | {r.fiche.id for r in constat.roles if r.fiche}
    sert_depuis = {}                    # la famille -> la sortie de sa version configurée la plus récente
    for r in constat.roles:
        if r.fiche and r.fiche.famille and r.fiche.sorti_le:
            sert_depuis[r.fiche.famille] = max(r.fiche.sorti_le, sert_depuis.get(r.fiche.famille, r.fiche.sorti_le))
    for modele_api in catalogue:
        if modele_api.etat != "active" or modele_api.id in configures:
            continue
        if modele_api.sorti_le is None:
            constat.sans_date.append(modele_api)
            continue
        plus_anciens = tuple(r.role for r in constat.roles
                             if r.fiche and r.fiche.sorti_le and r.fiche.sorti_le < modele_api.sorti_le)
        if not plus_anciens or modele_api.sorti_le <= sert_depuis.get(modele_api.famille, datetime.min):
            continue
        meme_famille = tuple(r.role for r in constat.roles
                             if r.role in plus_anciens and modele_api.famille and r.fiche.famille == modele_api.famille)
        try:
            tarif = modeles.tarif(modele_api.id)
        except modeles.ModeleSansTarif:
            tarif = None
        constat.candidats.append(Candidat(modele_api, tarif, plus_anciens, meme_famille))
    constat.candidats.sort(key=lambda c: c.modele.sorti_le, reverse=True)
    return constat


# ── Le texte ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _entree_sortie(tarif: modeles.Tarif) -> str:
    return f"entrée {en_dollars(tarif.entree)}, sortie {en_dollars(tarif.sortie)}"


def _ligne_role(role: RoleSurveille) -> str:
    epingle = f" ; épinglé par {role.epingle}, il ne suivra pas une nouvelle version" if role.epingle else ""
    if role.fiche is None:
        return f"- {role.role} : {role.modele}, inconnu de l'API{epingle}"
    etat = _ETATS.get(role.fiche.etat, role.fiche.etat)
    if role.fiche.etat == "deprecated" and role.fiche.retrait_le:
        etat += f", retrait prévu le {_jour(role.fiche.retrait_le)}"
    return f"- {role.role} : {role.modele} ({role.fiche.nom}, sorti le {_jour(role.fiche.sorti_le)}), {etat}{epingle}"


def _ligne_candidat(candidat: Candidat, constat: Constat) -> str:
    m = candidat.modele
    famille = f"famille {m.famille}, " if m.famille else ""
    ligne = f"- {m.id} ({m.nom}, {famille}sorti le {_jour(m.sorti_le)}) : "
    if candidat.tarif is None:
        ligne += "tarif à lire sur la page officielle."
    else:
        ligne += _entree_sortie(candidat.tarif) + " par million de jetons"
        palier = modeles.palier(m.id)
        if palier:
            seuil = f"{palier[0]:,}".replace(",", " ")
            ligne += f" (au-delà de {seuil} jetons par requête : {_entree_sortie(palier[1])})"
        ligne += "."
    # Les rôles de la même famille, regroupés par modèle actuel, avec le prix d'aujourd'hui quand il est connu.
    par_modele: dict[str, list[str]] = {}
    for role in constat.roles:
        if role.role in candidat.roles_meme_famille:
            par_modele.setdefault(role.modele, []).append(role.role)
    for modele_actuel, roles in par_modele.items():
        try:
            aujourd_hui = f" (aujourd'hui : {_entree_sortie(modeles.tarif(modele_actuel))})"
        except modeles.ModeleSansTarif:
            aujourd_hui = ""
        ligne += f" Même famille que {', '.join(roles)}{aujourd_hui}."
    return ligne


def en_texte(constat: Constat) -> str:
    """Le constat en clair, pour la commande et pour l'e-mail du passage hebdomadaire."""
    lignes = [f"Veille des modèles d'IA de Synorix, le {_jour(constat.fait_le)}", "", "Modèles configurés"]
    lignes += [_ligne_role(role) for role in constat.roles]
    if constat.alertes:
        lignes += ["", "À traiter"] + [f"- {alerte.texte}" for alerte in constat.alertes]
    lignes.append("")
    if constat.candidats:
        lignes.append("Modèles plus récents qu'au moins un modèle configuré, du plus récent au plus ancien")
        lignes += [_ligne_candidat(candidat, constat) for candidat in constat.candidats]
        lignes += ["", f"Tarifs officiels : {PAGE_TARIFS}"]
    else:
        lignes.append("Aucun modèle plus récent que ceux configurés.")
    if constat.sans_date:
        lignes += ["", "Date de sortie inconnue de l'API, à regarder à la main : "
                   + ", ".join(m.id for m in constat.sans_date)]
    lignes += ["", f"Examiner, adopter ou écarter une version : {PROCEDURE}."]
    return "\n".join(lignes)


# ── Le passage hebdomadaire ───────────────────────────────────────────────────────────────────────────────────────

def _memoire():
    """Ce que le passage hebdomadaire a déjà signalé : un ensemble dans le Redis de Celery. Rien d'autre n'y est écrit."""
    import redis
    from config import get_settings
    return redis.Redis.from_url(get_settings().REDIS_URL, decode_responses=True, socket_timeout=5,
                                socket_connect_timeout=5)


def _deja_signales(memoire) -> set[str]:
    """Mémoire absente ou illisible : rien n'est tenu pour signalé (un message en double vaut mieux qu'un modèle passé
    sous silence)."""
    if memoire is None:
        return set()
    try:
        return {str(cle) for cle in memoire.smembers(CLE_MEMOIRE)}
    except Exception as exc:
        logger.warning("Veille des modèles d'IA : mémoire illisible (%s), tout sera redit.", type(exc).__name__)
        return set()


def _retenir(memoire, cles: set[str]) -> None:
    if memoire is None or not cles:
        return
    try:
        memoire.sadd(CLE_MEMOIRE, *sorted(cles))
    except Exception as exc:
        logger.warning("Veille des modèles d'IA : mémoire non écrite (%s), le message sera redit.", type(exc).__name__)


def _pluriel(nombre: int, un: str, plusieurs: str) -> str:
    return f"1 {un}" if nombre == 1 else f"{nombre} {plusieurs}"


def _decider(catalogue: list[ModeleAPI]) -> list:
    """Examine, adopte ou écarte les versions plus récentes que celles en service ; rend ce qui attend (`adoption.Attente`).
    Une panne ici n'empêche pas le constat."""
    from config import get_settings
    if not get_settings().MODELES_ADOPTION_AUTO:
        return []
    from services.ai import adoption
    try:
        return adoption.decider(catalogue)
    except Exception as exc:
        logger.error("Veille des modèles d'IA : aucune version n'a pu être décidée : %s", motif(exc))
        return [adoption.Attente("", f"panne|{type(exc).__name__}", "Aucune nouvelle version n'a pu être examinée jusqu'au bout : "
                                                                    "erreur imprévue, au journal du worker. Nouvel essai lundi.")]


def decisions_lues() -> list:
    """Les versions adoptées et écartées, la dernière décision d'abord ; aucune si la base ne répond pas."""
    from services.ai import adoption
    try:
        return adoption.decisions()
    except Exception as exc:
        logger.warning("Veille des modèles d'IA : décisions illisibles : %s", motif(exc))
        return []


def _cle_decision(decision) -> str:
    return f"decision|{decision.id}|{decision.etat}|{decision.decide_le:%Y-%m-%dT%H:%M:%S}"


def passage_hebdomadaire(client=None, maintenant: Optional[datetime] = None, memoire=None) -> dict:
    """Le passage du lundi (`tasks/veille_modeles_ia.py`) : décide, puis constate. Un e-mail part à l'exploitant seulement
    pour une décision (celles prises à la main comprises), une version qui attend, un modèle jamais signalé, un modèle
    configuré dont le sort vient de changer, ou un point urgent (appels en échec, retrait à moins de 30 jours), redit chaque
    semaine. Rien n'est retenu tant que l'e-mail n'est pas parti. Ne lève jamais."""
    from services import alertes_exploitant
    try:
        client = client or _client()
        catalogue = lister_modeles(client)
        attentes = _decider(catalogue)
        constat = constater(client, maintenant, catalogue)          # après la décision : il montre la version qui sert maintenant
    except VeilleErreur as exc:
        logger.error("Veille des modèles d'IA : %s", exc)
        alertes_exploitant.envoyer("Synorix, modèles d'IA : la veille n'a pas pu lire la liste des modèles",
                                   f"{exc}\n\nProchain passage lundi. À la main, sur le serveur : {PROCEDURE}.")
        return {"erreur": str(exc)}

    for alerte in constat.alertes:
        logger.warning("Veille des modèles d'IA, à traiter : %s", alerte.texte)
    if memoire is None:
        try:
            memoire = _memoire()
        except Exception as exc:          # REDIS_URL illisible : la veille parle quand même
            logger.warning("Veille des modèles d'IA : mémoire indisponible (%s), tout sera redit.", type(exc).__name__)
    deja = _deja_signales(memoire)
    decidees = [d for d in decisions_lues() if _cle_decision(d) not in deja]
    en_attente = [a for a in attentes if a.cle not in deja]
    expliques = {d.id for d in decidees} | {a.modele for a in en_attente if a.modele}
    nouveaux = [m.id for m in [c.modele for c in constat.candidats] + constat.sans_date if m.id not in deja | expliques]
    a_dire = [a for a in constat.alertes if a.urgente or a.cle not in deja]
    bilan = {"decisions": [f"{d.id} {d.etat}" for d in decidees], "en_attente": [a.texte for a in attentes],
             "candidats": len(constat.candidats), "nouveaux": nouveaux,
             "a_traiter": [a.texte for a in constat.alertes], "email": False}
    if not (decidees or en_attente or nouveaux or a_dire):
        logger.info("Veille des modèles d'IA : rien de nouveau (%d modèle(s) plus récent(s), déjà signalé(s)).",
                    len(constat.candidats))
        return bilan

    titre = [f"{d.id} {'adoptée' if d.etat == ADOPTEE else 'écartée'}" for d in decidees]
    titre += [_pluriel(len(en_attente), "point en attente", "points en attente")] if en_attente else []
    titre += [_pluriel(len(nouveaux), "nouveau modèle", "nouveaux modèles")] if nouveaux else []
    titre += [_pluriel(len(a_dire), "point à traiter", "points à traiter")] if a_dire else []
    parties = [f"Décidé le {_jour(d.decide_le)} : {d.motif}" for d in decidees] + [a.texte for a in en_attente]
    if nouveaux:
        parties.append("Jamais signalés jusqu'ici : " + ", ".join(nouveaux) + ".")
    bilan["email"] = alertes_exploitant.envoyer("Synorix, modèles d'IA : " + ", ".join(titre), "\n\n".join([*parties, en_texte(constat)]))
    if bilan["email"]:
        _retenir(memoire, {_cle_decision(d) for d in decidees} | {a.cle for a in [*en_attente, *a_dire]} | expliques | set(nouveaux))
    else:
        logger.warning("Veille des modèles d'IA : %s, e-mail non parti (ALERTES_EMAIL et SMTP_* à poser). Le constat "
                       "complet : scripts/veille_modeles_ia.py.", ", ".join(titre))
    return bilan
