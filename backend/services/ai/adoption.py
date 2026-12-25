"""Adopter une nouvelle version d'un modèle d'IA : ce que la veille décide le lundi, et ce que l'exploitant décide à la main.

Une version plus récente prend les étapes de sa famille si aucun de ses prix ne dépasse ceux de la version en service (la page
officielle : `tarifs_officiels.py`), et si elle réussit l'examen au moins aussi bien qu'elle (`examen_modele.py` : de vrais
appels, payés sur la clé de Synorix). Rangée dans `versions_ia`, elle sert partout en une minute, sans redémarrage ; celle
qu'elle remplace prend le relais quand elle décline.

Un examen ne se paie qu'une fois : ratée ou sans conclusion, la version est écartée pour de bon. Un prix plus haut ou pas
encore publié, une API en panne ne décident de rien : la question se repose le lundi suivant, et l'exploitant la voit une fois.
Une étape épinglée par sa variable d'environnement reste où elle est.

Les commandes de l'exploitant, dont le retour arrière : `scripts/veille_modeles_ia.py`, docs/changer-de-modele.md.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple, Optional

from database import SessionLocal
from models.version_ia import ADOPTEE, ECARTEE, VersionIA
from schemas.version_ia import FicheModele
from services.ai import appels, examen_modele, modeles
from services.ai.tarifs_officiels import PrixInconnu, Tarifs, en_dollars
from services.journaux import motif

if TYPE_CHECKING:
    from services.ai.veille_modeles import ModeleAPI

logger = logging.getLogger(__name__)

COMMANDE = "scripts/veille_modeles_ia.py"
_ARRETS = {appels.RESEAU: "l'API est injoignable", appels.DEBIT: "la limite de débit est atteinte",
           appels.SURCHARGE: "l'API est surchargée", appels.MODELE: "l'API refuse les demandes de Synorix à ce modèle"}
_IMPREVU = "erreur imprévue, au journal"


class Attente(NamedTuple):
    """Ce qui n'a pas pu être décidé, ou un prix qui a changé : à dire une fois à l'exploitant."""
    modele: str                 # "" : aucun en particulier
    raison: str                 # la même d'une semaine à l'autre tant que rien ne change
    texte: str

    @property
    def cle(self) -> str:
        return f"{self.modele}|{self.raison}"


class Refusee(ValueError):
    """Une décision demandée à la main et impossible. Le message est lisible tel quel."""


# ── Ce qui est décidé ─────────────────────────────────────────────────────────────────────────────────────────────────

def decisions() -> list[VersionIA]:
    """Les versions adoptées et écartées, la dernière décision d'abord."""
    with SessionLocal() as db:
        lignes = db.query(VersionIA).order_by(VersionIA.decide_le.desc(), VersionIA.id).all()
        db.expunge_all()
    return lignes


def _ranger(modele: str, famille: str, etat: str, decision: str, **colonnes) -> str:
    """Écrit la décision (`decision` : elle, en clair) : elle vaut ici tout de suite, dans les autres processus en une minute."""
    with SessionLocal() as db:
        ligne = db.get(VersionIA, modele) or VersionIA(id=modele)
        for nom, valeur in {"famille": famille, "etat": etat, "motif": decision, "decide_le": datetime.utcnow(), **colonnes}.items():
            setattr(ligne, nom, valeur)
        db.add(ligne)
        db.commit()
    modeles.rafraichir(tout_de_suite=True)
    logger.warning("Versions d'IA : %s", decision.splitlines()[0])
    return decision


# ── Le prix ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def fiche_du_jour(version: "ModeleAPI", tarifs: Tarifs) -> dict:
    """La fiche d'une version du catalogue : son prix sur la page officielle, et les réglages des modèles d'aujourd'hui (une
    réflexion qui se dose, aucune `temperature`) ; l'examen dit si elle les accepte. Lève `PrixInconnu`."""
    return FicheModele(**tarifs.de(version.nom), famille=version.famille, sorti_le=_date(version)).model_dump()


def _date(version: "ModeleAPI") -> str:
    return f"{version.sorti_le:%Y-%m-%d}" if version.sorti_le else ""


def _quatre_prix(fiche: dict, jetons: int) -> dict[str, float]:
    tarif = modeles.tarif_d_une_fiche(fiche, jetons)
    return {"l'entrée": tarif.entree, "la sortie": tarif.sortie, "la lecture du cache": tarif.entree * tarif.facteur_lecture_cache,
            "l'écriture du cache": tarif.entree * tarif.facteur_ecriture_cache}


def _differences(avant: dict, apres: dict) -> list[tuple[str, float, float]]:
    """(ce qui change de prix, avant, après), pour chaque longueur de requête où l'une des deux fiches change de tarif."""
    rendu, seuils = [], {fiche["palier"]["au_dela_de_jetons"] for fiche in (avant, apres) if fiche.get("palier")}
    for seuil in sorted({0, *seuils}):
        au_dela = f" au-delà de {seuil:,} jetons".replace(",", " ") if seuil else ""
        ancien, nouveau = _quatre_prix(avant, seuil + 1), _quatre_prix(apres, seuil + 1)
        rendu += [(quoi + au_dela, ancien[quoi], nouveau[quoi]) for quoi in ancien
                  if not math.isclose(ancien[quoi], nouveau[quoi], rel_tol=1e-4)]
    return rendu


def au_cent(usd: float) -> str:
    """Ce qu'un examen a coûté."""
    return en_dollars(round(usd, 2))


def _en_clair(differences: list[tuple[str, float, float]]) -> str:
    return ", ".join(f"{quoi} {en_dollars(apres)} au lieu de {en_dollars(avant)}" for quoi, avant, apres in differences)


def _prix_perimes(catalogue: list["ModeleAPI"], tarifs: Tarifs) -> list[Attente]:
    """Une version qui peut servir et dont le prix officiel n'est plus celui de sa fiche : sa dépense est mal comptée."""
    rendu, peuvent_servir = [], {modele for famille in modeles.familles() for modele in modeles.versions(famille)}
    for version in catalogue:
        if version.id not in peuvent_servir:
            continue
        try:
            changes = _en_clair(_differences(modeles.fiche_de(version.id), tarifs.de(version.nom)))
        except PrixInconnu as inconnu:
            logger.warning("Versions d'IA : le prix de %s n'a pas pu être vérifié (%s).", version.id, inconnu)
            continue
        if changes:
            remede = ("corriger sa fiche dans config/modeles_ia.py" if modeles.du_fichier(version.id)
                      else f"la remettre au prix du jour avec {COMMANDE} --adopter {version.id}")
            rendu.append(Attente(version.id, f"nouveau prix|{changes}",
                                 f"Le prix de {version.id} a changé : {changes}, par million de jetons. Les coûts et les plafonds d'IA "
                                 f"comptent encore l'ancien : {remede}."))
    return rendu


# ── Le lundi ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def decider(catalogue: list["ModeleAPI"]) -> list[Attente]:
    """Pour chaque famille, examine au plus une version plus récente que celle en service, et l'adopte ou l'écarte. Rend ce
    qui attend. Aucune session de base n'est tenue pendant un examen."""
    decidees = {ligne.id for ligne in decisions()}              # une base en panne se voit ici, avant tout appel payant
    modeles.rafraichir(tout_de_suite=True)
    tarifs, par_id = Tarifs(), {version.id: version for version in catalogue}
    attentes = _prix_perimes(catalogue, tarifs)
    for famille in modeles.familles():
        if all(modeles.forcee(role) for role in modeles.roles_de(famille)):
            continue
        # Celle qui sert ; retirée par le fournisseur, celle qui a pris le relais. Aucune au catalogue : rien à quoi comparer,
        # et la veille dit chaque semaine que les appels échouent.
        en_service = next((par_id[modele] for modele in modeles.versions(famille) if modele in par_id), None)
        if en_service is None:
            continue
        for version in _plus_recentes(en_service, famille, catalogue, decidees):
            fiche = _fiche_admise(version, en_service.id, tarifs)
            if isinstance(fiche, Attente):
                attentes.append(fiche)
                continue
            attentes += _examiner(version, fiche, famille, en_service.id)
            break
    return attentes


def _plus_recentes(en_service: "ModeleAPI", famille: str, catalogue: list["ModeleAPI"], decidees: set[str]) -> list["ModeleAPI"]:
    """Les versions de la famille sorties après celle en service et jamais décidées, la plus récente d'abord."""
    depuis = max(modeles.fiche_de(en_service.id)["sorti_le"], _date(en_service))
    return sorted((m for m in catalogue if m.famille == famille and m.etat == "active" and _date(m) > depuis
                   and m.id not in decidees and not modeles.du_fichier(m.id)), key=_date, reverse=True)


def _nommer(version: "ModeleAPI") -> str:
    return f"{version.id} (sortie le {version.sorti_le:%d/%m/%Y})"


def _fiche_admise(version: "ModeleAPI", en_service: str, tarifs: Tarifs) -> "dict | Attente":
    """Sa fiche, si aucun de ses prix ne dépasse ceux de la version en service ; sinon ce qui la retient."""
    try:
        fiche = fiche_du_jour(version, tarifs)
    except PrixInconnu as inconnu:
        return Attente(version.id, "prix inconnu",
                       f"{_nommer(version)} attend : son prix ne se lit pas sur la page officielle ({inconnu}). Nouvel essai lundi.")
    hausses = _en_clair([d for d in _differences(modeles.fiche_de(en_service), fiche) if d[2] > d[1]])
    if not hausses:
        return fiche
    return Attente(version.id, f"plus chère|{hausses}",
                   f"{_nommer(version)} attend une décision : elle coûte plus cher que {en_service} ({hausses}, par million de jetons). "
                   f"L'examiner sans rien changer : {COMMANDE} --examiner {version.id}. L'adopter : {COMMANDE} --adopter {version.id}.")


def arret_en_clair(arret: examen_modele.ExamenInterrompu) -> str:
    return f"{arret.modele} : {_ARRETS.get(arret.nature, _IMPREVU)}"


def _examiner(version: "ModeleAPI", fiche: dict, famille: str, en_service: str) -> list[Attente]:
    epreuves = examen_modele.epreuves_de(famille)
    try:
        examen = examen_modele.comparer(version.id, fiche, en_service, epreuves)
    except examen_modele.ExamenInterrompu as arret:
        logger.warning("Versions d'IA : %s", motif(arret))
        return [Attente(version.id, f"examen interrompu|{datetime.utcnow():%Y-%m-%d}",          # il a coûté : dit à chaque fois
                        f"{_nommer(version)} attend : son examen s'est arrêté ({arret_en_clair(arret)}), "
                        f"après {au_cent(arret.cout_usd)} de dépense. Nouvel essai lundi. Y renoncer : {COMMANDE} --ecarter {version.id}.")]
    if examen.issue == examen_modele.REUSSI:
        epingles = [role for role in modeles.roles_de(famille) if modeles.forcee(role)]
        etat, lignes = ADOPTEE, [
            f"{_nommer(version)} remplace {en_service}.",
            f"Prix : {_en_clair(_differences(modeles.fiche_de(en_service), fiche)) or 'les mêmes'}.",
            f"Examen réussi, pour {au_cent(examen.cout_usd)} :",
            *examen_modele.lignes_de(examen.nouvelle, epreuves, examen.en_service),
            *([f"Épinglé par une variable d'environnement, inchangé : {', '.join(epingles)}."] if epingles else []),
            f"Revenir à {en_service} : {COMMANDE} --ecarter {version.id}."]
    else:
        verdict = "l'examen est raté" if examen.issue == examen_modele.ECHOUE else "l'examen ne permet pas de conclure"
        etat, lignes = ECARTEE, [
            f"{_nommer(version)} ne remplace pas {en_service} : {verdict} ({au_cent(examen.cout_usd)}).",
            *(f"- {raison}" for raison in examen.raisons),
            f"Elle ne le repassera pas d'elle-même. L'adopter quand même : {COMMANDE} --adopter {version.id}."]
    _ranger(version.id, famille, etat, "\n".join(lignes), fiche=fiche, examen=examen_modele.en_donnees(examen))
    return []


# ── À la main ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def adopter(modele: str, version: "Optional[ModeleAPI]" = None, tarifs: Optional[Tarifs] = None) -> str:
    """La décision de l'exploitant, sans examen. Une version du fichier retrouve sa place ; pour une autre (`version` : sa ligne
    du catalogue), la fiche est écrite au prix du jour. Lève `Refusee` ou `PrixInconnu`."""
    if modeles.du_fichier(modele):
        famille, colonnes = modeles.fiche_de(modele)["famille"], {}
    elif version is None or version.famille not in modeles.familles() or not version.sorti_le or version.etat == "retired":
        raise Refusee(f"{modele} ne peut pas servir : inconnue de l'API, retirée, sans date de sortie, ou d'une autre famille que "
                      f"{' et '.join(modeles.familles())}.")
    else:
        famille, colonnes = version.famille, {"fiche": fiche_du_jour(version, tarifs or Tarifs())}
    decision = _ranger(modele, famille, ADOPTEE, f"{modele} est adoptée à la main.", **colonnes)
    premiere = modeles.versions(famille)[0]
    return decision if premiere == modele else f"{decision} {premiere}, plus récente, sert toujours : l'écarter pour revenir à {modele}."


def ecarter(modele: str, famille: Optional[str] = None) -> str:
    """Le retour arrière : la version ne sert plus, sa fiche reste (ses dépenses gardent leur prix). `famille` : celle d'une
    version encore inconnue ici, pour ne plus l'examiner. Lève `Refusee`."""
    famille = (modeles.fiche_de(modele) or {}).get("famille") or famille
    if famille not in modeles.familles():
        raise Refusee(f"{modele} n'est ni une version de Synorix, ni de la famille {' ou '.join(modeles.familles())}.")
    if modeles.versions(famille) == (modele,):
        raise Refusee(f"{modele} est la seule version de la famille {famille} qui reste : en adopter une autre d'abord.")
    return _ranger(modele, famille, ECARTEE, f"{modele} est écartée à la main.")
