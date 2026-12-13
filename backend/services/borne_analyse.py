"""Coût d'une analyse en unités (tranche 1a-1) : fonction pure, sans base ni appel au modèle.

Le nombre d'appels au modèle d'un texte est exactement `len(_build_call_texts(texte))`. Une analyse lit :
- la passe 1 UNE fois par lancement, et PAS DU TOUT si des exigences de portée « _commun » existent déjà ;
- les pièces communes techniques (`pass2_commun`) pour CHAQUE lot ;
- les pièces propres au lot (`pass2_text`) une fois par lot.

`appels_reels` est le nombre réel d'appels du lancement. `appels_ponderes` compte la relecture des pièces communes
au coefficient `ANALYSE_COEF_RELECTURE` (seule leur entrée passe au tarif du cache ; la sortie est payée plein tarif à chaque lot) : la plus grande lecture
commune compte une fois en plein, les autres au coefficient. Unités = plafond(pondérés / `ANALYSE_TRANCHES_PAR_UNITE`),
au moins 1.

Réglages lus dans l'environnement à chaque appel :
- `ANALYSE_TRANCHES_PAR_UNITE` (30) : appels pondérés couverts par une unité ;
- `ANALYSE_COEF_RELECTURE` (0,75), borné à [0, 1] ;
- `ANALYSE_APPELS_MAX_PAR_LANCEMENT` (300) : plafond dur d'appels réels ; 0 le coupe ;
- `ANALYSE_COUT_MAX_EUR` (8) : coût réel toléré par unité décomptée au lancement (1c, `services/garde_cout.py`) ;
  au-delà, l'analyse s'arrête et rend toutes ses unités ; 0 coupe la garde.

`unites_pour` recalcule sur un sous-ensemble de lots à partir des comptes déjà faits, sans relire les textes
(remboursement partiel d'un lancement dont certains lots ont échoué). `ligne_calibrage` : la ligne de journal laissée
par chaque lancement (prévu contre réel), sans aucun texte."""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

from services.ai import dce_analyzer
from services.budget_ia import _nombre_env

TRANCHES_PAR_UNITE_DEFAUT = 30
COEF_RELECTURE_DEFAUT = 0.75
APPELS_MAX_DEFAUT = 300
COUT_MAX_EUR_DEFAUT = 8.0
ISSUES = ("livre", "partiel", "echec", "arret_cout")
_NON_SUR = re.compile(r"[^A-Za-z0-9_.+-]+")


def tranches_par_unite() -> int:
    n = int(_nombre_env("ANALYSE_TRANCHES_PAR_UNITE", TRANCHES_PAR_UNITE_DEFAUT))
    return n if n >= 1 else TRANCHES_PAR_UNITE_DEFAUT


def coef_relecture() -> float:
    return min(1.0, max(0.0, _brut_signe("ANALYSE_COEF_RELECTURE", COEF_RELECTURE_DEFAUT)))


def appels_max_par_lancement() -> int:
    return int(_nombre_env("ANALYSE_APPELS_MAX_PAR_LANCEMENT", APPELS_MAX_DEFAUT))


def cout_max_eur() -> float:
    """Euros de coût réel tolérés par unité décomptée ; 0 coupe la garde (valeur illisible ou négative : défaut)."""
    return _nombre_env("ANALYSE_COUT_MAX_EUR", COUT_MAX_EUR_DEFAUT)


def _brut_signe(nom: str, defaut: float) -> float:
    """Comme `_nombre_env`, mais une valeur négative est lue telle quelle (puis bornée par l'appelant)."""
    brut = os.environ.get(nom)
    if brut is None or not brut.strip():
        return defaut
    try:
        return float(brut)
    except ValueError:
        return defaut


@dataclass(frozen=True)
class LotEstime:
    lot_id: str
    appels_communs: int
    appels_propres: int


@dataclass(frozen=True)
class Estimation:
    appels_passe1: int
    lots: tuple[LotEstime, ...]
    tranches_par_unite: int
    coef_relecture: float
    appels_max: int

    @property
    def appels_reels(self) -> int:
        return self.appels_passe1 + sum(l.appels_communs + l.appels_propres for l in self.lots)

    @property
    def appels_ponderes(self) -> float:
        return _ponderes(self.appels_passe1, self.lots, self.coef_relecture)

    @property
    def unites(self) -> int:
        return _unites(self.appels_ponderes, self.tranches_par_unite)

    @property
    def depasse_plafond_dur(self) -> bool:
        return self.appels_max > 0 and self.appels_reels > self.appels_max


def _ponderes(appels_passe1: int, lots, coef: float) -> float:
    communs = sorted((l.appels_communs for l in lots), reverse=True)
    relus = sum(communs[1:])
    propres = sum(l.appels_propres for l in lots)
    return appels_passe1 + (communs[0] if communs else 0) + coef * relus + propres


def _unites(ponderes: float, tranches: int) -> int:
    return max(1, math.ceil(round(ponderes / tranches, 6)))


def _appels(texte: str | None) -> int:
    return len(dce_analyzer._build_call_texts(texte)) if texte else 0


def estimer(pass1_text: str | None, lot_specs: list[dict], passe1_deja_lue: bool) -> Estimation:
    """Compte les appels de chaque texte (fonction pure : aucun appel au modèle) et en tire les unités.

    Découpage coûteux (texte entier parcouru) : appelée hors de la boucle d'événements (`asyncio.to_thread`), et chaque
    texte distinct n'est découpé qu'une fois par appel (les pièces communes sont identiques d'un lot à l'autre).
    Mémoire locale à l'appel, jamais de cache global."""
    comptes: dict[str, int] = {}

    def compter(texte: str | None) -> int:
        if not texte:
            return 0
        if texte not in comptes:
            comptes[texte] = _appels(texte)
        return comptes[texte]

    return Estimation(
        appels_passe1=0 if passe1_deja_lue else compter(pass1_text),
        lots=tuple(LotEstime(str(s["lot_id"]), compter(s.get("pass2_commun")), compter(s.get("pass2_text")))
                   for s in lot_specs),
        tranches_par_unite=tranches_par_unite(),
        coef_relecture=coef_relecture(),
        appels_max=appels_max_par_lancement(),
    )


def unites_pour(estimation: Estimation, lot_ids) -> int:
    """Unités des seuls lots donnés (même formule, passe 1 comprise, comptes déjà faits) ; 0 si aucun lot n'est connu."""
    voulus = set(lot_ids)
    lots = [l for l in estimation.lots if l.lot_id in voulus]
    if not lots:
        return 0
    return _unites(_ponderes(estimation.appels_passe1, lots, estimation.coef_relecture),
                   estimation.tranches_par_unite)


def ligne_calibrage(estimation: Estimation, *, appels_reels: int, unites: int, unites_rendues: int, cout_eur: float,
                    plafond_eur: float, issue: str, projet: str | None = None) -> str:
    """La ligne de journal d'un lancement (1c) : le prévu (`estimation`) contre le réel (lignes « jetons » collectées,
    coût en euros), les unités décomptées au lancement et rendues, l'issue (`ISSUES`). Des nombres seulement, plus
    l'identifiant du projet (déjà au journal de ce module) : aucun texte du DCE, aucun nom de fichier ni de lot."""
    if issue not in ISSUES:
        raise ValueError(f"issue inconnue : {issue!r}")
    ligne = (
        f"calibrage analyse lots={len(estimation.lots)} appels_prevus={estimation.appels_reels} "
        f"appels_ponderes={estimation.appels_ponderes:.2f} appels_reels={int(appels_reels)} unites={int(unites)} "
        f"unites_rendues={int(unites_rendues)} cout_eur={float(cout_eur):.4f} plafond_eur={float(plafond_eur):.2f} "
        f"issue={issue}"
    )
    if projet:
        ligne += f" projet={_NON_SUR.sub('_', str(projet))[:64]}"
    return ligne
