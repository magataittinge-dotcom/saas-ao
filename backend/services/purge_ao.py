"""Purge des AO supprimés depuis plus de N jours (B18).

Un AO supprimé n'est que « soft-deleted » (``deleted_at``) : ses pièces restent sur le disque
du VPS (50 Go, un DCE pèse jusqu'à 380 Mo). Cette purge efface, pour les projets supprimés
depuis plus de ``SYNORIX_PURGE_AO_JOURS`` jours (30 par défaut) : les lignes en base (le projet et
toute ligne qu'une clé étrangère lui rattache : pièces, exigences, checklist, mémoire, plan de
mémoire…) et les fichiers de ``uploads/projects/<id_du_projet>/``.

Ordre (audit de décembre, point 20) : les lignes d'abord, dans une transaction encore ouverte ;
les fichiers ensuite ; la validation en dernier. Une ligne que la base refuse de supprimer ne coûte
donc aucun fichier, et un fichier qui résiste laisse les lignes en place : le dossier est repris au
passage suivant. Ce qui ne s'efface pas est dit à l'exploitant (``signaler_a_l_exploitant``).

Sécurité d'abord :
- ``SYNORIX_PURGE_AO_ACTIVE=0`` (défaut) : SIMULATION. On compte (projets, fichiers, octets) et
  on journalise ce qui serait supprimé ; rien n'est touché. ``=1`` pour purger pour de vrai.
- Rien n'est supprimé hors de ``uploads/projects/<id>/`` : chemins résolus, identifiant de
  projet strictement ``[A-Za-z0-9_-]+``, dossier jamais un lien symbolique, liens symboliques
  du dossier retirés sans jamais suivre leur cible.
- Un fichier encore référencé AILLEURS (pièce du coffre-fort, pièce d'un autre AO non purgé,
  DPGF remplie d'un autre AO) est conservé, même s'il se trouve dans le dossier du projet.
- Le journal ne contient que des comptes et des octets : jamais de nom de projet, de nom de
  fichier, de chemin ni de donnée personnelle.
- Les aperçus de « Voir dans le DCE » sont rangés par CONTENU (hachage), pas par projet
  (services/cache_apercus.py) : il n'y a rien à retirer par projet, l'éviction LRU les
  renouvelle. Les fichiers PDF convertis pour l'aperçu vivent dans le dossier du projet et
  partent avec lui.
"""
from __future__ import annotations

import logging
import os
import re
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import and_, delete, not_, or_, select, update
from sqlalchemy.orm import Session

from models.document import Document
from models.project import Project, ProjectDocument

logger = logging.getLogger(__name__)

JOURS_DEFAUT = 30
_ID_SUR = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def jours_de_conservation() -> int:
    """``SYNORIX_PURGE_AO_JOURS`` (défaut 30). Une valeur illisible ou < 1 revient à 30."""
    try:
        n = int(os.environ.get("SYNORIX_PURGE_AO_JOURS", "").strip() or JOURS_DEFAUT)
    except ValueError:
        return JOURS_DEFAUT
    return n if n >= 1 else JOURS_DEFAUT


def purge_active() -> bool:
    """``SYNORIX_PURGE_AO_ACTIVE=1`` pour purger pour de vrai ; tout le reste = simulation."""
    return os.environ.get("SYNORIX_PURGE_AO_ACTIVE", "0").strip() == "1"


@dataclass
class BilanPurge:
    active: bool
    jours: int
    projets: int = 0
    fichiers: int = 0
    octets: int = 0
    conserves: int = 0          # fichiers gardés car encore référencés ailleurs
    ignores: int = 0            # projets dont le dossier n'a pas pu être traité sans risque
    erreurs: int = 0
    _vus: set = field(default_factory=set, repr=False)

    def en_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "active", "jours", "projets", "fichiers", "octets", "conserves", "ignores", "erreurs")}


def _racine_uploads() -> Path:
    from services.file_storage import UPLOADS_ROOT
    return UPLOADS_ROOT


def _dossier_du_projet(project_id: str, uploads_root: Path) -> Path | None:
    """Dossier ``uploads/projects/<id>`` résolu, ou None s'il n'existe pas / n'est pas sûr."""
    if not _ID_SUR.match(project_id or ""):
        return None
    base = (uploads_root / "projects").resolve()
    brut = base / project_id
    if brut.is_symlink() or not brut.exists():
        return None
    dossier = brut.resolve()
    if dossier.parent != base or dossier.name != project_id or not dossier.is_dir():
        return None
    return dossier


def _urls_conservees(db: Session, project_ids: set, ids_projets_purges: set) -> set:
    """URL ``/uploads/projects/<id>/…`` des fichiers de ces projets qui sont encore
    référencés par autre chose qu'un projet purgé."""
    gardes: set = set()
    for pid in project_ids:
        prefixe = f"/uploads/projects/{pid}/"
        gardes.update(u for (u,) in db.query(Document.file_url)
                      .filter(Document.file_url.startswith(prefixe, autoescape=True)))
        for col in (ProjectDocument.file_url, ProjectDocument.pdf_preview_url):
            gardes.update(
                u for (u,) in db.query(col)
                .filter(col.startswith(prefixe, autoescape=True),
                        ProjectDocument.project_id.notin_(ids_projets_purges)))
        gardes.update(
            u for (u,) in db.query(Project.dpgf_remplie_url)
            .filter(Project.dpgf_remplie_url.startswith(prefixe, autoescape=True),
                    Project.id.notin_(ids_projets_purges)))
    return gardes


def _parcourir(dossier: Path, uploads_root: Path, gardes: set):
    """(à_supprimer, octets, conservés) : fichiers du dossier, sans suivre aucun lien."""
    base_url = "/uploads/" + dossier.relative_to(uploads_root.resolve()).as_posix()
    a_supprimer: list[Path] = []
    octets = conserves = 0
    for racine, dirs, fichiers in os.walk(dossier, followlinks=False):
        # Un lien symbolique vers un dossier est listé comme dossier : on retire le lien
        # lui-même, jamais son contenu.
        fichiers = list(fichiers) + [d for d in dirs if (Path(racine) / d).is_symlink()]
        for nom in fichiers:
            chemin = Path(racine) / nom
            rel = chemin.relative_to(dossier).as_posix()
            if f"{base_url}/{rel}" in gardes:
                conserves += 1
                continue
            try:
                taille = 0 if chemin.is_symlink() else chemin.stat().st_size
            except OSError:
                taille = 0
            a_supprimer.append(chemin)
            octets += taille
    return a_supprimer, octets, conserves


def _supprimer_fichiers(fichiers: list[Path], dossier: Path) -> int:
    """Supprime, en revérifiant chaque chemin RÉSOLU du parent contre le dossier du projet."""
    n = 0
    for chemin in fichiers:
        try:
            parent = chemin.parent.resolve()
            if parent != dossier and dossier not in parent.parents:
                continue                    # ne devrait pas arriver : jamais hors du dossier
            chemin.unlink()                 # un lien symbolique est retiré lui-même, pas sa cible
            n += 1
        except FileNotFoundError:
            continue
    # Dossiers devenus vides (du plus profond au plus haut) ; un dossier non vide reste.
    for racine, dirs, _f in os.walk(dossier, topdown=False, followlinks=False):
        for d in dirs:
            try:
                (Path(racine) / d).rmdir()
            except OSError:
                pass
    try:
        dossier.rmdir()
    except OSError:
        pass
    return n


def _lignes_du_projet(project_id: str, metadata=None) -> tuple[list, list]:
    """(à supprimer, à détacher), déduits des modèles comme pour la suppression d'un compte
    (services/suppression_compte.py). La liste écrite à la main avait oublié ``plans_memoire`` :
    la base refusait de supprimer tout AO qui avait un plan de mémoire.

    - À supprimer, des parents vers les enfants : le projet, les lignes dont une clé étrangère le
      désigne, puis celles dont une clé étrangère désigne une ligne déjà retenue.
    - À détacher : dans une table qui désigne elle-même son projet, la ligne d'un AUTRE dossier
      qui pointerait vers une ligne de celui-ci garde sa place ; seul ce lien est vidé.

    Une table qui doit survivre à l'AO ne porte donc aucune clé étrangère vers lui : c'est le cas
    de la quote-part de quota (``quota_consumptions``), gardée pour les statistiques d'usage."""
    if metadata is None:
        from database import Base
        import models  # noqa: F401 — toutes les tables enregistrées
        metadata = Base.metadata

    projets = metadata.tables["projects"]
    conditions = {projets: projets.c.id == project_id}
    a_detacher: list = []
    for table in metadata.sorted_tables:
        if table is projets:
            continue
        directs, indirects = [], []
        for fk in table.foreign_keys:
            parent = fk.column.table
            if parent not in conditions:    # dont une clé vers sa propre table : la table n'est pas encore retenue
                continue
            lien = fk.parent.in_(select(fk.column).where(conditions[parent]))
            (directs if parent is projets else indirects).append((fk.parent, lien))
        if directs:
            conditions[table] = or_(*(lien for _colonne, lien in directs))
            a_detacher += [(table, colonne, and_(lien, not_(conditions[table]))) for colonne, lien in indirects]
        elif indirects:
            conditions[table] = or_(*(lien for _colonne, lien in indirects))
    return list(conditions.items()), a_detacher


def _supprimer_lignes(db: Session, project_id: str, metadata=None) -> None:
    """Lignes du projet, par requêtes groupées (sans charger les textes extraits), SANS valider :
    l'appelant efface les fichiers puis valide. Les liens venus d'un autre dossier sont vidés, puis
    les tables sont vidées des enfants vers les parents : aucune clé étrangère n'est violée."""
    a_supprimer, a_detacher = _lignes_du_projet(project_id, metadata)
    for table, colonne, condition in a_detacher:
        db.execute(update(table).where(condition).values({colonne.name: None}))
    for table, condition in reversed(a_supprimer):
        db.execute(delete(table).where(condition))


def _encore_a_purger(db: Session, project_id: str, seuil: datetime) -> bool:
    """Revérifié juste avant d'effacer, ligne verrouillée jusqu'à la validation : un AO restauré
    (ou déjà purgé par un autre passage) depuis la lecture de la liste n'est pas touché."""
    return db.execute(
        select(Project.id)
        .where(Project.id == project_id, Project.deleted_at.isnot(None), Project.deleted_at < seuil)
        .with_for_update()
    ).first() is not None


def purger_ao_supprimes(
    db: Session,
    *,
    maintenant: datetime | None = None,
    uploads_root: Path | None = None,
    active: bool | None = None,
    jours: int | None = None,
) -> BilanPurge:
    """Purge (ou simule) les projets supprimés depuis plus de ``jours`` jours.

    Réglages lus à l'appel (``SYNORIX_PURGE_AO_JOURS`` / ``SYNORIX_PURGE_AO_ACTIVE``) sauf si
    passés en argument. Idempotent : un projet purgé n'existe plus, un projet dont les
    fichiers sont déjà partis est simplement retiré de la base."""
    jours = jours_de_conservation() if jours is None else jours
    active = purge_active() if active is None else active
    maintenant = maintenant or datetime.utcnow()
    uploads_root = (uploads_root or _racine_uploads())
    bilan = BilanPurge(active=active, jours=jours)

    seuil = maintenant - timedelta(days=jours)
    # Identifiants seulement, toujours dans le même ordre : deux passages simultanés se suivent au lieu de se bloquer.
    candidats = [pid for (pid,) in db.query(Project.id).filter(
        Project.deleted_at.isnot(None), Project.deleted_at < seuil).order_by(Project.id)]
    ids_purges = set(candidats)

    for pid in candidats:
        try:
            if active and not _encore_a_purger(db, pid, seuil):
                continue                    # restauré, ou purgé par un autre passage, depuis la lecture de la liste
            dossier = _dossier_du_projet(pid, uploads_root)
            fichiers: list[Path] = []
            octets = conserves = 0
            if dossier is not None:
                gardes = _urls_conservees(db, {pid}, ids_purges)
                fichiers, octets, conserves = _parcourir(dossier, uploads_root, gardes)
            elif _ID_SUR.match(pid or "") and os.path.lexists(uploads_root / "projects" / pid):
                bilan.ignores += 1          # présent mais pas sûr (lien symbolique…) : on ne touche à rien
                if active:
                    db.rollback()           # rend le verrou pris par la revérification
                continue
            if active:
                _supprimer_lignes(db, pid)  # un refus de la base arrive ici, avant le premier fichier
                if dossier is not None:
                    _supprimer_fichiers(fichiers, dossier)
                db.commit()
            # Le bilan ne compte que ce qui est fait (ou, en simulation, ce qui le serait).
            bilan.projets += 1
            bilan.fichiers += len(fichiers)
            bilan.octets += octets
            bilan.conserves += conserves
        except Exception as exc:
            db.rollback()
            bilan.erreurs += 1
            logger.error("Purge AO : échec sur un projet (%s), repris au prochain passage ; le suivant continue",
                         _motif(exc))
    _journaliser(bilan)
    return bilan


def _pluriel(nombre: int, un: str, plusieurs: str) -> str:
    return f"1 {un}" if nombre == 1 else f"{nombre} {plusieurs}"


def _mo(octets: int) -> str:
    return f"{octets / (1024 * 1024):,.1f}".replace(",", " ").replace(".", ",") + " Mo"


def signaler_a_l_exploitant(bilan: BilanPurge, maintenant: datetime | None = None) -> bool:
    """Ce qui ne s'efface pas ne reste plus dans le seul journal (audit de décembre, point 20 : « des données qu'un
    client a demandé d'effacer restent sur le disque, sans que personne le voie »). Un message à l'exploitant
    (``services/alertes_exploitant``), en comptes seulement, comme le journal :
    - à chaque passage qui laisse un dossier en échec, ou, purge réelle, un dossier de côté ;
    - le lundi, tant que la purge est en simulation et que des dossiers attendent.
    Rend True si un message est parti. Rien de configuré (``ALERTES_EMAIL``, ``SMTP_*``) : une ligne d'alerte au
    journal à la place."""
    from services import alertes_exploitant

    maintenant = maintenant or datetime.utcnow()
    parti = False
    effaces = (f"{_pluriel(bilan.projets, 'dossier', 'dossiers')}, {_pluriel(bilan.fichiers, 'fichier', 'fichiers')}, "
               f"{_mo(bilan.octets)}")

    if bilan.erreurs or (bilan.active and bilan.ignores):
        constats, lignes = [], []
        if bilan.erreurs:
            constats.append(_pluriel(bilan.erreurs, "dossier en échec", "dossiers en échec"))
            lignes.append("- En échec : la base ou le disque a refusé l’effacement. Le dossier reste en base et il est "
                          "repris au prochain passage. Le motif est au journal du worker, à la ligne « Purge AO : "
                          "échec sur un projet ».")
        if bilan.ignores:
            constats.append(_pluriel(bilan.ignores, "dossier laissé de côté", "dossiers laissés de côté"))
            lignes.append("- Laissé de côté : le dossier de fichiers de l’AO n’a pas la forme attendue (un lien "
                          "symbolique, par exemple). Rien n’y est touché tant qu’il reste ainsi.")
        mode = "purge réelle" if bilan.active else "simulation : rien n’est effacé"
        fait = "Effacé à ce passage" if bilan.active else "Compté à ce passage"
        sujet = "Synorix, purge des AO : " + ", ".join(constats)
        corps = "\n".join([f"Passage du {maintenant.strftime('%d/%m/%Y')} ({mode}).", "",
                           "À regarder : " + ", ".join(constats) + ".", *lignes, "", f"{fait} : {effaces}."])
        if alertes_exploitant.envoyer(sujet, corps):
            parti = True
        else:
            logger.warning("Purge AO : %s, message à l'exploitant non parti (ALERTES_EMAIL et SMTP_* à poser)",
                           ", ".join(constats))

    if not bilan.active and maintenant.weekday() == 0 and (bilan.projets or bilan.ignores):
        attente = _pluriel(bilan.projets, "appel d’offres supprimé", "appels d’offres supprimés")
        sujet = f"Synorix, purge des AO : {attente} sur le serveur, la purge est en simulation"
        lignes = [f"{attente} depuis plus de {bilan.jours} jours, encore sur le serveur : "
                  f"{_pluriel(bilan.fichiers, 'fichier', 'fichiers')}, {_mo(bilan.octets)}."]
        if bilan.ignores:
            lignes.append(_pluriel(bilan.ignores, "dossier laissé de côté", "dossiers laissés de côté")
                          + " : son dossier de fichiers n’a pas la forme attendue (un lien symbolique, par exemple).")
        lignes += ["",
                   "La purge tourne en simulation : elle compte, elle n’efface rien. L’écran de suppression annonce "
                   "pourtant au client une suppression définitive.",
                   "Pour effacer pour de vrai : SYNORIX_PURGE_AO_ACTIVE=1 dans le fichier d’environnement du serveur, "
                   "puis redémarrer le worker et le beat (docs/DEPLOYMENT.md, § 6).",
                   "", "Ce rappel part chaque lundi tant que des dossiers attendent."]
        if alertes_exploitant.envoyer(sujet, "\n".join(lignes)):
            parti = True
        else:
            logger.warning("Purge AO en simulation : %s depuis plus de %d jours, encore sur le serveur "
                           "(SYNORIX_PURGE_AO_ACTIVE=1 pour effacer) ; rappel à l'exploitant non parti "
                           "(ALERTES_EMAIL et SMTP_* à poser)", attente, bilan.jours)
    return parti


def _motif(exc: BaseException) -> str:
    """Ce qu'on peut écrire d'un échec sans rien citer du dossier (le texte d'une erreur peut porter un identifiant,
    un chemin, un nom de fichier) : le type de l'erreur, l'endroit du code, et, s'ils existent, la contrainte et la
    table que la base a opposées (noms du schéma) ou le libellé du système pour le disque."""
    details = [type(exc).__name__]
    ici = [cadre for cadre in traceback.extract_tb(exc.__traceback__) if cadre.filename == __file__]
    if ici:
        details.append(f"{ici[-1].name}, ligne {ici[-1].lineno}")
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    details += [str(d) for d in (getattr(diag, "constraint_name", None), getattr(diag, "table_name", None)) if d]
    if isinstance(exc, OSError) and exc.strerror:
        details.append(exc.strerror)
    return " ; ".join(details)


def _journaliser(b: BilanPurge) -> None:
    """Comptes et octets seulement (RGPD) : ni nom de projet, ni nom de fichier, ni chemin."""
    mo = b.octets / (1024 * 1024)
    if b.active:
        logger.info(
            "Purge AO (réelle, > %d j) : %d projet(s), %d fichier(s), %.1f Mo libérés, "
            "%d conservé(s), %d ignoré(s), %d erreur(s)",
            b.jours, b.projets, b.fichiers, mo, b.conserves, b.ignores, b.erreurs)
    else:
        logger.info(
            "Purge AO (SIMULATION, > %d j) : supprimerait %d projet(s), %d fichier(s), %.1f Mo ; "
            "%d conservé(s), %d ignoré(s)",
            b.jours, b.projets, b.fichiers, mo, b.conserves, b.ignores)
