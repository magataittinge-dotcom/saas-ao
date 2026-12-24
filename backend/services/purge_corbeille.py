"""Purge de la corbeille de « Mon entreprise » : pièces du coffre-fort, références et qualifications supprimées depuis
plus de N jours (audit de décembre, point 20 : un effacement annoncé au client s'efface pour de bon).

Les supprimer ne pose qu'une date (``deleted_at``), alors que l'écran du coffre-fort annonce un geste définitif : la
ligne et son fichier restaient sur le serveur tant que le compte vivait. Même délai et même interrupteur que les AO
(``SYNORIX_PURGE_AO_JOURS``, 30 ; ``SYNORIX_PURGE_AO_ACTIVE``, simulation par défaut : ``services/purge_ao.py``). Le
passage quotidien efface :
- la ligne ;
- ce que la base lui rattache, déduit des modèles (``_liens``). Une clé étrangère OBLIGATOIRE emporte la ligne qui la
  porte (lecture automatique du fichier, propositions tirées de son texte) ; une clé FACULTATIVE est vidée
  (justificatif d'une qualification, attestation d'une référence, pièce liée d'une checklist : elle redevient à
  fournir) ;
- le fichier, sauf s'il sert encore ailleurs (``_sert_encore``).

Mêmes gardes que la purge des AO : chaque ligne est revérifiée sous verrou juste avant d'être effacée ; les lignes
d'abord, le fichier ensuite, la validation en dernier ; un refus de la base ou du disque laisse tout en place pour le
passage suivant ; le journal et le message à l'exploitant ne portent que des comptes. Un fichier n'est effacé que dans
le dossier de SON entreprise ou d'un de ses AO : une adresse qui désigne autre chose est laissée de côté et signalée.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from models.checklist_item import ChecklistItem
from models.document import Document
from models.project import Project
from models.qualification import Qualification
from models.reference import Reference
from services import purge_ao
from services.journaux import motif
from services.purge_ao import _mo, _pluriel

logger = logging.getLogger(__name__)


@dataclass
class BilanCorbeille:
    active: bool
    jours: int
    documents: int = 0
    references: int = 0
    qualifications: int = 0
    fichiers: int = 0
    octets: int = 0
    conserves: int = 0          # fichiers gardés car ils servent encore ailleurs
    ignores: int = 0            # pièces dont l'adresse ne désigne pas un fichier de leur entreprise
    erreurs: int = 0

    @property
    def elements(self) -> int:
        return self.documents + self.references + self.qualifications

    def en_dict(self) -> dict:
        return dict(self.__dict__)


class _LaisserDeCote(Exception):
    """L'adresse de la pièce ne désigne pas un fichier de son entreprise sous ``uploads/`` : rien n'est touché."""


def _metadata():
    from database import Base
    import models  # noqa: F401 — toutes les tables enregistrées
    return Base.metadata


def _liens(table, ident: str, metadata=None) -> tuple[list, list]:
    """(à supprimer, à détacher) : la ligne et tout ce qui la désigne, de proche en proche, des parents vers les
    enfants. Déduit des modèles, comme pour un AO ou un compte : une table ajoutée demain n'est pas oubliée."""
    conditions = {table: table.c.id == ident}
    a_detacher: list = []
    for fille in (metadata or _metadata()).sorted_tables:
        if fille is table:
            continue
        obligatoires = []
        for fk in fille.foreign_keys:
            parent = fk.column.table
            if parent not in conditions:
                continue
            lien = fk.parent.in_(select(fk.column).where(conditions[parent]))
            if fk.parent.nullable:
                a_detacher.append((fille, fk.parent, lien))
            else:
                obligatoires.append(lien)
        if obligatoires:
            conditions[fille] = or_(*obligatoires)
    return list(conditions.items()), a_detacher


def _rouvrir_les_checklists(db: Session, document_id: str) -> None:
    """Une pièce de checklist comptée fournie grâce à ce document redevient à fournir, par la règle de l'écran
    (``checklist_builder.recaler_lignes_coffre``) : vider le lien sans toucher au statut la laisserait « fournie »
    pour toujours, sans document."""
    from services.checklist_builder import Coffre, recaler_lignes_coffre
    lignes = db.query(ChecklistItem).filter(ChecklistItem.linked_document_id == document_id).all()
    if recaler_lignes_coffre(lignes, Coffre([])):
        db.flush()


def _supprimer_lignes(db: Session, table, ident: str, metadata=None) -> None:
    """SANS valider : l'appelant efface le fichier puis valide."""
    if table is Document.__table__:
        _rouvrir_les_checklists(db, ident)
    a_supprimer, a_detacher = _liens(table, ident, metadata)
    for fille, colonne, condition in a_detacher:
        db.execute(update(fille).where(condition).values({colonne.name: None}))
    for fille, condition in reversed(a_supprimer):
        db.execute(delete(fille).where(condition))


def _sert_encore(db: Session, url: str, document_id: str) -> bool:
    """Une autre ligne, de n'importe quelle table, désigne-t-elle ce fichier ? Toute colonne ``…_url`` des modèles."""
    for table in _metadata().sorted_tables:
        for colonne in table.c:
            if not colonne.name.endswith("_url"):
                continue
            requete = select(colonne).where(colonne == url)
            if table is Document.__table__:
                requete = requete.where(table.c.id != document_id)
            if db.execute(requete.limit(1)).first() is not None:
                return True
    return False


def _fichier(db: Session, url: str, organisation: str, uploads_root: Path) -> Path | None:
    """Le fichier de la pièce, sous ``uploads/organizations/<son entreprise>/`` ou ``uploads/projects/<un de ses
    AO>/`` ; None s'il est déjà parti. Toute autre adresse lève ``_LaisserDeCote``. Un lien symbolique est rendu tel
    quel : c'est lui qui sera effacé, jamais sa cible."""
    parties = PurePosixPath(str(url).removeprefix("/uploads/")).parts
    if not str(url).startswith("/uploads/") or len(parties) < 3 or ".." in parties:
        raise _LaisserDeCote()
    genre, proprietaire = parties[:2]
    if genre == "projects":
        ao = db.execute(select(Project.organization_id).where(Project.id == proprietaire)).scalar_one_or_none()
        permis = ao is None or ao == organisation          # None : AO déjà purgé, son fichier gardé pour cette pièce
    else:
        permis = genre == "organizations" and proprietaire == organisation
    if not permis:
        raise _LaisserDeCote()
    brut = uploads_root.joinpath(*parties)
    if not os.path.lexists(brut):
        return None
    base = uploads_root.resolve() / genre / proprietaire
    dossier = brut.parent.resolve()
    if (dossier != base and base not in dossier.parents) or (brut.is_dir() and not brut.is_symlink()):
        raise _LaisserDeCote()
    return dossier / brut.name


def _purger(db: Session, modele, ident: str, seuil: datetime, uploads_root: Path, bilan: BilanCorbeille) -> bool:
    """Efface (ou, en simulation, compte) un élément ; faux s'il est ressorti de la corbeille entre-temps."""
    table = modele.__table__
    requete = select(table).where(table.c.id == ident, table.c.deleted_at.isnot(None), table.c.deleted_at < seuil)
    ligne = db.execute(requete.with_for_update() if bilan.active else requete).mappings().first()
    if ligne is None:
        db.rollback()
        return False
    fichier, octets, conserve = None, 0, False
    if modele is Document:
        fichier = _fichier(db, ligne["file_url"], ligne["organization_id"], uploads_root)
        if fichier is not None and _sert_encore(db, ligne["file_url"], ident):
            fichier, conserve = None, True
        elif fichier is not None:
            octets = fichier.lstat().st_size
    if bilan.active:
        _supprimer_lignes(db, table, ident)      # un refus de la base arrive ici, avant le fichier
        if fichier is not None:
            fichier.unlink(missing_ok=True)
        db.commit()
    bilan.fichiers += fichier is not None
    bilan.octets += octets
    bilan.conserves += conserve
    return True


def purger_corbeille(
    db: Session,
    *,
    maintenant: datetime | None = None,
    uploads_root: Path | None = None,
    active: bool | None = None,
    jours: int | None = None,
) -> BilanCorbeille:
    """Purge (ou simule) ce qui est à la corbeille depuis plus de ``jours`` jours. Idempotent."""
    bilan = BilanCorbeille(active=purge_ao.purge_active() if active is None else active,
                           jours=purge_ao.jours_de_conservation() if jours is None else jours)
    uploads_root = uploads_root or purge_ao._racine_uploads()
    seuil = (maintenant or datetime.utcnow()) - timedelta(days=bilan.jours)
    for modele, compteur in ((Qualification, "qualifications"), (Reference, "references"), (Document, "documents")):
        # Toujours dans le même ordre : deux passages simultanés se suivent au lieu de se bloquer.
        candidats = [i for (i,) in db.query(modele.id).filter(
            modele.deleted_at.isnot(None), modele.deleted_at < seuil).order_by(modele.id)]
        for ident in candidats:
            try:
                if _purger(db, modele, ident, seuil, uploads_root, bilan):
                    setattr(bilan, compteur, getattr(bilan, compteur) + 1)
            except _LaisserDeCote:
                db.rollback()                    # rend le verrou
                bilan.ignores += 1
            except Exception as exc:
                db.rollback()
                bilan.erreurs += 1
                logger.error("Purge de la corbeille : échec sur un élément (%s), repris au prochain passage ; le "
                             "suivant continue", motif(exc))
    logger.info(
        "Purge de la corbeille (%s, > %d j) : %d pièce(s) du coffre-fort, %d référence(s), %d qualification(s), "
        "%d fichier(s), %.1f Mo, %d conservé(s), %d ignoré(s), %d erreur(s)",
        "réelle" if bilan.active else "SIMULATION", bilan.jours, bilan.documents, bilan.references,
        bilan.qualifications, bilan.fichiers, bilan.octets / (1024 * 1024), bilan.conserves, bilan.ignores,
        bilan.erreurs)
    return bilan


def _detail(bilan: BilanCorbeille) -> str:
    return (f"{_pluriel(bilan.documents, 'pièce du coffre-fort', 'pièces du coffre-fort')}, "
            f"{_pluriel(bilan.references, 'référence', 'références')}, "
            f"{_pluriel(bilan.qualifications, 'qualification', 'qualifications')} ; "
            f"{_pluriel(bilan.fichiers, 'fichier', 'fichiers')}, {_mo(bilan.octets)}")


def signaler_a_l_exploitant(bilan: BilanCorbeille, maintenant: datetime | None = None) -> bool:
    """Un message à l'exploitant, en comptes seulement, aux mêmes moments que la purge des AO : à chaque passage qui
    laisse un élément en échec ou, purge réelle, de côté ; le lundi, tant que la purge est en simulation et que des
    éléments attendent. Rend True si un message est parti ; sinon, une ligne d'alerte au journal."""
    from services import alertes_exploitant

    maintenant = maintenant or datetime.utcnow()
    if bilan.erreurs or (bilan.active and bilan.ignores):
        constats, lignes = [], []
        if bilan.erreurs:
            constats.append(_pluriel(bilan.erreurs, "élément en échec", "éléments en échec"))
            lignes.append("- En échec : la base ou le disque a refusé l’effacement. L’élément reste en place et il est "
                          "repris au prochain passage. Le motif est au journal du worker, à la ligne « Purge de la "
                          "corbeille : échec sur un élément ».")
        if bilan.ignores:
            constats.append(_pluriel(bilan.ignores, "élément laissé de côté", "éléments laissés de côté"))
            lignes.append("- Laissé de côté : l’adresse de la pièce ne désigne pas un fichier de son entreprise sur ce "
                          "serveur. Rien n’y est touché tant qu’elle reste ainsi.")
        sujet = "Synorix, purge de la corbeille : " + ", ".join(constats)
        mode, fait = (("purge réelle", "Effacé à ce passage") if bilan.active
                      else ("simulation : rien n’est effacé", "Compté à ce passage"))
        corps = [f"Passage du {maintenant.strftime('%d/%m/%Y')} ({mode}).", "",
                 "À regarder : " + ", ".join(constats) + ".", *lignes, "", f"{fait} : {_detail(bilan)}."]
    elif not bilan.active and maintenant.weekday() == 0 and (bilan.elements or bilan.ignores):
        attente = _pluriel(bilan.elements + bilan.ignores, "élément supprimé", "éléments supprimés")
        sujet = f"Synorix, purge de la corbeille : {attente} sur le serveur, la purge est en simulation"
        corps = [f"{attente} depuis plus de {bilan.jours} jours, encore sur le serveur : {_detail(bilan)}.", "",
                 "La purge tourne en simulation : elle compte, elle n’efface rien. L’écran du coffre-fort annonce "
                 "pourtant au client un geste définitif.",
                 "Pour effacer pour de vrai, avec les AO supprimés : SYNORIX_PURGE_AO_ACTIVE=1 dans le fichier "
                 "d’environnement du serveur, puis redémarrer le worker et le beat (docs/DEPLOYMENT.md, § 6).",
                 "", "Ce rappel part chaque lundi tant que des éléments attendent."]
    else:
        return False
    if alertes_exploitant.envoyer(sujet, "\n".join(corps)):
        return True
    logger.warning("%s ; message à l'exploitant non parti (ALERTES_EMAIL et SMTP_* à poser)", sujet)
    return False
