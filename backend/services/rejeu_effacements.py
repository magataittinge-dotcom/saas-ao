"""Rejeu des effacements après une restauration (audit de décembre, point 20, défaut 3).

Une base restaurée revient à l'état de sa sauvegarde : un compte supprimé depuis y existe de nouveau, une demande de
suppression y manque, la corbeille n'y est plus la même, une personne retirée de l'équipe y est revenue. Le journal
tenu hors de la base (``services/journal_effacements.py``) dit ce qui a été fait depuis ; ce module compare et refait
ce qui manque. Ce qui est déjà conforme n'est pas touché : un second passage ne fait rien.

Pour chaque compte et chaque objet, seul le DERNIER geste du journal compte :
- compte supprimé, revenu dans la base : supprimé de nouveau (lignes, fichiers, comptes Clerk) ;
- suppression programmée, absente de la base ou à une autre date : reposée, avec son échéance et les abonnements
  qu'elle avait arrêtés ;
- demande retirée, encore posée dans la base : retirée (sinon la fin de l'abonnement effacerait le compte) ;
- objet mis à la corbeille, revenu hors corbeille : remis à la corbeille à la date d'origine (la purge fait la suite) ;
- objet ressorti de la corbeille, encore dedans : ressorti ;
- personne retirée de l'équipe, revenue : retirée de nouveau.
Une ligne qui ne colle pas à la base (objet d'une autre organisation, compte créé après sa « suppression ») ne
déclenche rien : elle est comptée à part, à regarder à la main. De même un compte supprimé, revenu, où quelqu'un est
passé depuis : le service a été rouvert avant le rejeu, et la personne, réinscrite avec la même adresse, a retrouvé son
ancien compte. ``garder`` note qu'elle le garde. Rien n'est demandé au fournisseur de paiement : chez lui, rien n'a été
restauré.

Simulation par défaut : rien n'est changé, le bilan dit ce qui le serait. Ce qui est refait reçoit une ligne neuve au
journal, datée du rejeu : une sauvegarde prise entre la restauration et le rejeu contient encore ce qui vient d'être
effacé, et vivra plus longtemps que la ligne d'origine.
Le bilan ne porte que des identifiants techniques.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, func, update
from sqlalchemy.orm import Session

from services import journal_effacements as je

logger = logging.getLogger(__name__)

_PAR_REQUETE = 500


def _modele(type_objet: str):
    from models.document import Document
    from models.project import Project
    from models.qualification import Qualification
    from models.reference import Reference
    from models.team_member import TeamMember
    return {"projet": Project, "document": Document, "reference": Reference, "qualification": Qualification,
            "membre": TeamMember}[type_objet]


@dataclass
class Bilan:
    applique: bool
    lignes: int = 0
    illisibles: int = 0
    comptes_a_supprimer: list[str] = field(default_factory=list)
    demandes_a_reposer: list[str] = field(default_factory=list)
    demandes_a_retirer: list[str] = field(default_factory=list)
    a_remettre_a_la_corbeille: list[tuple[str, str]] = field(default_factory=list)
    a_sortir_de_la_corbeille: list[tuple[str, str]] = field(default_factory=list)
    a_effacer_de_nouveau: list[tuple[str, str]] = field(default_factory=list)
    a_regarder: list[str] = field(default_factory=list)
    erreurs: list[str] = field(default_factory=list)

    @property
    def a_faire(self) -> int:
        return (len(self.comptes_a_supprimer) + len(self.demandes_a_reposer) + len(self.demandes_a_retirer)
                + len(self.a_remettre_a_la_corbeille) + len(self.a_sortir_de_la_corbeille)
                + len(self.a_effacer_de_nouveau))

    def en_texte(self) -> str:
        verbe = ("refaits" if self.a_faire > 1 else "refait") if self.applique else "à refaire"
        lignes = [f"Journal des effacements : {self.lignes} lignes lues, {self.illisibles} illisibles.",
                  f"{'Rejeu appliqué' if self.applique else 'SIMULATION, rien n’est changé'} : {self.a_faire} {verbe}."]
        for titre, valeurs in (("Comptes supprimés revenus dans la base", self.comptes_a_supprimer),
                               ("Suppressions programmées à reposer", self.demandes_a_reposer),
                               ("Demandes de suppression à retirer", self.demandes_a_retirer),
                               ("À remettre à la corbeille", [f"{t} {i}" for t, i in self.a_remettre_a_la_corbeille]),
                               ("À ressortir de la corbeille", [f"{t} {i}" for t, i in self.a_sortir_de_la_corbeille]),
                               ("À effacer de nouveau", [f"{t} {i}" for t, i in self.a_effacer_de_nouveau]),
                               ("À regarder à la main, rien n’est fait", self.a_regarder),
                               ("ERREURS", self.erreurs)):
            if valeurs:
                lignes.append(f"- {titre} ({len(valeurs)}) : " + ", ".join(valeurs))
        return "\n".join(lignes)


def _par_paquets(valeurs: list) -> list[list]:
    return [valeurs[i:i + _PAR_REQUETE] for i in range(0, len(valeurs), _PAR_REQUETE)]


def _derniers_gestes(lignes: list[dict]) -> tuple[dict, dict]:
    """Le dernier geste par compte et par objet. Rangé par date (tri stable : à la même seconde, l'ordre du fichier),
    car des lignes ajoutées après coup (``journal_effacements.fusionner``) ne sont pas à leur place."""
    comptes: dict[str, dict] = {}
    objets: dict[tuple[str, str], dict] = {}
    for ligne in sorted(lignes, key=lambda l: l["quand"]):
        if ligne["evenement"] in (je.OBJET_SUPPRIME, je.OBJET_RESTAURE, je.OBJET_EFFACE):
            objets[(ligne["type"], ligne["objet"])] = ligne
        else:
            comptes[ligne["organisation"]] = ligne
    return comptes, objets


def _dernier_usage(db: Session, comptes: list[str]) -> dict[str, datetime]:
    """Par compte, la dernière chose qu'une personne y a faite : un geste au journal d'audit (s'y reconnecter avec un
    nouveau compte Clerk en est un, ``compte.relie``), ou un AO créé. Les traces des tâches automatiques (``user_id``
    vide) ne comptent pas."""
    from models.audit_log import AuditLog
    from models.project import Project
    derniers: dict[str, datetime] = {}
    for paquet in _par_paquets(comptes):
        for modele, filtre in ((AuditLog, AuditLog.user_id.isnot(None)), (Project, Project.id.isnot(None))):
            for org_id, quand in (db.query(modele.organization_id, func.max(modele.created_at))
                                  .filter(modele.organization_id.in_(paquet), filtre)
                                  .group_by(modele.organization_id)):
                if quand is not None:
                    derniers[org_id] = max(quand, derniers.get(org_id, quand))
    return derniers


def rejouer(db: Session, *, appliquer: bool = False, racine: Path | None = None) -> Bilan:
    """Compare le journal à la base et, avec ``appliquer``, refait ce qui manque. Un échec sur un compte ou un objet
    est noté au bilan (``erreurs``) et les suivants continuent. Lève seulement si le journal ou la base ne se lisent
    pas du tout."""
    from models.organization import Organization

    lignes, illisibles = je.lire()
    bilan = Bilan(applique=appliquer, lignes=len(lignes), illisibles=illisibles)
    comptes, objets = _derniers_gestes(lignes)

    # ── Les comptes d'abord : un compte supprimé emporte ses objets ──────────────────────────────────────────────
    en_base: dict[str, tuple] = {}
    for paquet in _par_paquets(sorted(comptes)):
        for oid, prevue, creee in db.query(Organization.id, Organization.suppression_prevue_le,
                                           Organization.created_at).filter(Organization.id.in_(paquet)):
            en_base[oid] = (prevue, creee)
    usages = _dernier_usage(db, [oid for oid in sorted(en_base) if comptes[oid]["evenement"] == je.COMPTE_SUPPRIME])
    supprimes: set[str] = set()
    for org_id, ligne in sorted(comptes.items()):
        if org_id not in en_base:
            continue                                 # absent de la base : rien à refaire
        prevue, creee = en_base[org_id]
        quand = je.lire_date(ligne["quand"])
        if ligne["evenement"] == je.COMPTE_SUPPRIME:
            # À la seconde, comme le journal : supprimé dans la seconde de sa création, il n'est pas « créé après ».
            if creee is not None and creee.replace(microsecond=0) > quand:
                bilan.a_regarder.append(f"compte {org_id} créé après sa suppression au journal")
                continue
            if org_id in usages and usages[org_id].replace(microsecond=0) > quand:
                bilan.a_regarder.append(f"compte {org_id} utilisé depuis sa suppression au journal")
                continue
            bilan.comptes_a_supprimer.append(org_id)
            supprimes.add(org_id)
            if appliquer:
                _refaire(db, bilan, f"compte {org_id}", lambda o=org_id: _supprimer_le_compte(db, o, racine))
        elif ligne["evenement"] == je.COMPTE_DEMANDE:
            echeance = je.lire_date(ligne.get("echeance"))
            if echeance is None:
                bilan.a_regarder.append(f"compte {org_id} : suppression programmée sans échéance lisible")
                continue
            if prevue is not None and prevue.replace(microsecond=0) == echeance:
                continue                             # la demande est là, à la bonne date
            bilan.demandes_a_reposer.append(org_id)
            if appliquer:
                abonnements = [a for a in (ligne.get("abonnements") or []) if isinstance(a, str)]
                _refaire(db, bilan, f"demande {org_id}",
                         lambda o=org_id, e=echeance, a=abonnements: _reposer_la_demande(db, o, e, a))
        elif ligne["evenement"] == je.COMPTE_DEMANDE_RETIREE and prevue is not None:
            bilan.demandes_a_retirer.append(org_id)
            if appliquer:
                _refaire(db, bilan, f"retrait {org_id}", lambda o=org_id: _retirer_la_demande(db, o))

    # ── Puis les objets, type par type : la corbeille, et ce qui s'efface sans corbeille ─────────────────────────
    for type_objet in je.TYPES_D_OBJET + je.TYPES_EFFACES:
        modele = _modele(type_objet)
        du_type = {ident: ligne for (t, ident), ligne in objets.items()
                   if t == type_objet and ligne["organisation"] not in supprimes}
        colonnes = [modele.id, modele.organization_id]
        if type_objet in je.TYPES_D_OBJET:
            colonnes.append(modele.deleted_at)
        for paquet in _par_paquets(sorted(du_type)):
            for ident, org_id, *reste in db.query(*colonnes).filter(modele.id.in_(paquet)).all():
                ligne = du_type[ident]
                if org_id != ligne["organisation"]:
                    bilan.a_regarder.append(f"{type_objet} {ident} : pas dans l'organisation du journal")
                    continue
                if ligne["evenement"] == je.OBJET_EFFACE:
                    bilan.a_effacer_de_nouveau.append((type_objet, ident))
                    if appliquer:
                        _refaire(db, bilan, f"{type_objet} {ident}",
                                 lambda m=modele, i=ident, l=ligne: _effacer(db, m, i, l))
                elif ligne["evenement"] == je.OBJET_SUPPRIME and reste[0] is None:
                    bilan.a_remettre_a_la_corbeille.append((type_objet, ident))
                    if appliquer:
                        _refaire(db, bilan, f"{type_objet} {ident}", lambda m=modele, i=ident, l=ligne: _corbeille(
                            db, m, i, l, je.lire_date(l["quand"])))
                elif ligne["evenement"] == je.OBJET_RESTAURE and reste[0] is not None:
                    bilan.a_sortir_de_la_corbeille.append((type_objet, ident))
                    if appliquer:
                        _refaire(db, bilan, f"{type_objet} {ident}",
                                 lambda m=modele, i=ident, l=ligne: _corbeille(db, m, i, l, None))
    return bilan


def garder(db: Session, org_id: str) -> bool:
    """Un compte supprimé au journal, revenu avec la sauvegarde, que son client a repris et veut garder : sa
    suppression est notée annulée, le rejeu ne l'efface plus. Faux si la base n'a pas ce compte, ou si le journal ne
    s'écrit pas."""
    from models.organization import Organization
    return db.get(Organization, org_id) is not None and je.inscrire(je.COMPTE_DEMANDE_RETIREE, org_id)


def _refaire(db: Session, bilan: Bilan, quoi: str, geste) -> None:
    try:
        geste()
    except Exception as exc:
        db.rollback()
        bilan.erreurs.append(f"{quoi} ({type(exc).__name__})")
        logger.error("Rejeu des effacements : échec sur un élément (%s)", type(exc).__name__)


def _supprimer_le_compte(db: Session, org_id: str, racine: Path | None) -> None:
    from services import resiliation_compte
    resiliation_compte.executer_suppression(db, org_id, racine=racine)       # écrit sa ligne neuve au journal


def _reposer_la_demande(db: Session, org_id: str, echeance: datetime, abonnements: list[str]) -> None:
    from models.organization import Organization
    from services import resiliation_compte
    org = db.get(Organization, org_id)
    org.suppression_prevue_le = echeance
    resiliation_compte.noter_demande(db, org, None, abonnements)
    db.commit()
    je.inscrire(je.COMPTE_DEMANDE, org_id, echeance=echeance, abonnements=abonnements)


def _retirer_la_demande(db: Session, org_id: str) -> None:
    from models.organization import Organization
    from services import resiliation_compte
    resiliation_compte.retirer_demande(db, db.get(Organization, org_id), "rejeu")
    db.commit()
    je.inscrire(je.COMPTE_DEMANDE_RETIREE, org_id)


def _corbeille(db: Session, modele, ident: str, ligne: dict, supprime_le: datetime | None) -> None:
    db.execute(update(modele).where(modele.id == ident, modele.organization_id == ligne["organisation"])
               .values(deleted_at=supprime_le))
    db.commit()
    je.inscrire(je.OBJET_SUPPRIME if supprime_le is not None else je.OBJET_RESTAURE, ligne["organisation"],
                type_objet=ligne["type"], objet=ident)


def _effacer(db: Session, modele, ident: str, ligne: dict) -> None:
    db.execute(delete(modele).where(modele.id == ident, modele.organization_id == ligne["organisation"]))
    db.commit()
    je.inscrire(je.OBJET_EFFACE, ligne["organisation"], type_objet=ligne["type"], objet=ident)


def surveiller(db: Session) -> Bilan:
    """Passage quotidien : la base contredit-elle le journal ? En marche normale, non : chaque geste est validé par
    la base avant d'être écrit au journal. Un écart veut dire qu'une sauvegarde a été restaurée sans rejeu (ou qu'une
    ligne n'a pas pu s'écrire : il y a alors eu une alerte « journal des effacements »). Une ligne illisible ou qui
    ne colle pas à la base est signalée aussi : le geste qu'elle portait ne serait pas rejoué. Rien n'est refait ici :
    l'exploitant est prévenu, par une ligne ERROR et par e-mail, chaque jour tant que l'écart dure, et décide."""
    bilan = rejouer(db, appliquer=False)
    if bilan.a_faire or bilan.a_regarder or bilan.illisibles:
        logger.error("ALERTE effacements : %d à refaire, %d à regarder, %d lignes illisibles au journal (sauvegarde "
                     "restaurée sans rejeu ?) ; voir docs/BACKUP_RECOVERY.md § 3.3", bilan.a_faire,
                     len(bilan.a_regarder), bilan.illisibles)
        from services import alertes_exploitant
        alertes_exploitant.envoyer(
            "Synorix : le journal des effacements demande un regard",
            "La base contredit le journal des effacements (des données effacées y sont revenues, ou une demande de "
            "suppression n'y est plus dans le même état), ou des lignes du journal demandent un regard.\n\n"
            "Après une restauration : lancer le rejeu (docs/BACKUP_RECOVERY.md, § 3.3).\n"
            "Sans restauration récente : ne rien appliquer, et chercher une alerte « journal des effacements » "
            "(une ligne n'a pas pu s'écrire).\n"
            "À regarder à la main, ou lignes illisibles : même paragraphe, « Ce que la commande laisse ».\n\n"
            + bilan.en_texte() + "\n")
    return bilan
