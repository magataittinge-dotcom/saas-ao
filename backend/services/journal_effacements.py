"""Journal des effacements, tenu HORS de la base (audit de décembre, point 20, défaut 3).

Les sauvegardes gardent jusqu'à six mois ce qu'un client a fait effacer depuis. Restaurer la base, c'est donc
ressusciter un compte supprimé, oublier une demande de suppression, ressortir de la corbeille ce qu'il y avait mis,
faire revenir une personne retirée de l'équipe. Ce journal note chacun de ces gestes au moment où la base le valide ;
après une restauration, ``scripts/rejouer_effacements.py`` (``services/rejeu_effacements.py``) le relit et refait ce
qui manque.

- Un fichier, une ligne JSON par geste : ``uploads/_journal/effacements.jsonl``. Il part avec les pièces dans la
  sauvegarde quotidienne et revient avec elles. Jamais servi : ``routers/file_serve`` refuse tout préfixe inconnu.
- Aucune donnée personnelle : une date, un genre de geste, des identifiants techniques (organisation, objet,
  abonnements arrêtés par une demande). Jamais de nom, d'adresse ni de titre.
- ``inscrire`` s'appelle APRÈS le commit (aucune ligne pour un geste que la base a refusé) et ne lève jamais : un
  journal qui ne s'écrit pas n'annule pas un effacement. L'échec part à l'exploitant (ligne ERROR).
- Les gestes sur un COMPTE partent aussi à l'exploitant par e-mail (``ALERTES_EMAIL``), avec la ligne telle quelle :
  c'est la seule trace, hors du serveur, de ce qui a été fait depuis la dernière sauvegarde.
- Conservation : ``JOURS_DE_CONSERVATION``. Au-delà, plus aucune sauvegarde ne contient ce que la ligne ferait
  effacer (``deploy/sauvegarde/synorix-sauvegarde.sh`` : six mois au plus). ``elaguer`` passe chaque jour.
"""
from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

COMPTE_DEMANDE = "compte.demande"                    # suppression programmée à la fin de la période payée
COMPTE_DEMANDE_RETIREE = "compte.demande_retiree"
COMPTE_SUPPRIME = "compte.supprime"
OBJET_SUPPRIME = "objet.supprime"                    # mis à la corbeille (``deleted_at``)
OBJET_RESTAURE = "objet.restaure"                    # ressorti de la corbeille
OBJET_EFFACE = "objet.efface"                        # supprimé pour de bon, sans corbeille
EVENEMENTS = (COMPTE_DEMANDE, COMPTE_DEMANDE_RETIREE, COMPTE_SUPPRIME, OBJET_SUPPRIME, OBJET_RESTAURE, OBJET_EFFACE)
_DE_COMPTE = (COMPTE_DEMANDE, COMPTE_DEMANDE_RETIREE, COMPTE_SUPPRIME)
TYPES_D_OBJET = ("projet", "document", "reference", "qualification")     # ceux qui ont une corbeille
TYPES_EFFACES = ("membre",)                                              # personne de l'équipe (``team_members``)
_TYPES_PAR_EVENEMENT = {OBJET_SUPPRIME: TYPES_D_OBJET, OBJET_RESTAURE: TYPES_D_OBJET, OBJET_EFFACE: TYPES_EFFACES}

# La plus vieille sauvegarde qu'on peut encore retrouver a 155 jours (BACKUP_RECOVERY.md § 2) ; deux mois de marge.
JOURS_DE_CONSERVATION = 215
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_CHAMPS = ("v", "quand", "evenement", "organisation", "type", "objet", "echeance", "abonnements")   # liste fermée


def chemin() -> Path:
    """Le fichier du journal. ``SYNORIX_JOURNAL_EFFACEMENTS`` le déplace (tests ; à laisser vide sur le serveur, où
    la sauvegarde et la restauration le prennent avec ``uploads/``)."""
    force = os.environ.get("SYNORIX_JOURNAL_EFFACEMENTS", "").strip()
    if force:
        return Path(force)
    from services.file_storage import UPLOADS_ROOT
    return UPLOADS_ROOT / "_journal" / "effacements.jsonl"


@contextmanager
def _verrou(fichier: Path):
    """Un seul écrivain à la fois, entre processus (API, worker) : une ligne ajoutée pendant qu'``elaguer`` réécrit le
    fichier serait perdue. Sans ``fcntl`` (hors Linux), pas de verrou : l'ajout reste d'un seul ``write``."""
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(fichier.with_name(fichier.name + ".verrou"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        except ImportError:
            pass
        yield
    finally:
        os.close(fd)                                 # fermer rend le verrou


def _date(quand: datetime | None) -> str:
    quand = quand or datetime.now(timezone.utc)
    if quand.tzinfo is not None:
        quand = quand.astimezone(timezone.utc).replace(tzinfo=None)
    return quand.strftime(_FORMAT)


def lire_date(texte) -> datetime | None:
    """La date d'une ligne, en UTC sans fuseau (comme les colonnes de la base) ; None si elle est illisible."""
    try:
        return datetime.strptime(str(texte), _FORMAT)
    except ValueError:
        return None


def _ajouter(fichier: Path, textes: list[str]) -> None:
    """Ajoute des lignes en fin de fichier, d'un seul ``write`` (à appeler sous le verrou). Si le fichier ne finit pas
    par un saut de ligne (écriture coupée par une panne), on en pose un d'abord : la ligne coupée reste seule
    illisible, la suivante n'est pas perdue avec elle."""
    fd = os.open(fichier, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        coupee = False
        if os.fstat(fd).st_size:
            os.lseek(fd, -1, os.SEEK_END)            # O_APPEND : l'écriture va à la fin, où que soit le curseur
            coupee = os.read(fd, 1) != b"\n"
        os.write(fd, (b"\n" if coupee else b"") + "".join(t + "\n" for t in textes).encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)


def inscrire(evenement: str, organisation: str, *, type_objet: str | None = None, objet: str | None = None,
             echeance: datetime | None = None, abonnements: list[str] | None = None,
             quand: datetime | None = None) -> bool:
    """Ajoute une ligne au journal ; True si elle est sur le disque. Ne lève jamais."""
    ligne: dict = {"v": 1, "quand": _date(quand), "evenement": evenement, "organisation": organisation}
    try:
        if evenement not in EVENEMENTS or not organisation:
            raise ValueError("événement ou organisation invalide")
        if evenement in _TYPES_PAR_EVENEMENT:
            if type_objet not in _TYPES_PAR_EVENEMENT[evenement] or not objet:
                raise ValueError("objet invalide")
            ligne.update(type=type_objet, objet=objet)
        if evenement == COMPTE_DEMANDE:
            ligne.update(echeance=_date(echeance) if echeance else None, abonnements=list(abonnements or []))
        texte = json.dumps(ligne, ensure_ascii=True, separators=(",", ":"))
        fichier = chemin()
        with _verrou(fichier):
            _ajouter(fichier, [texte])
    except Exception as exc:
        logger.error("ALERTE journal des effacements : ligne non écrite (%s, %s) ; cet effacement ne sera pas rejoué "
                     "après une restauration", evenement, type(exc).__name__)
        return False
    if evenement in _DE_COMPTE:
        _prevenir_l_exploitant(texte)
    return True


def _prevenir_l_exploitant(ligne: str) -> None:
    """Copie hors du serveur d'un geste sur un compte. Rien de configuré, ou envoi en échec : le journal suffit tant
    que le serveur vit (``alertes_exploitant.envoyer`` ne lève pas et l'écrit)."""
    try:
        from services import alertes_exploitant
        alertes_exploitant.envoyer(
            "Synorix : effacement à garder pour une restauration",
            "Un compte vient d'être supprimé, ou sa suppression programmée ou annulée.\n\n"
            "Rien à faire aujourd'hui. Gardez ce message : si le serveur est un jour restauré depuis une sauvegarde "
            "plus ancienne que lui, ajoutez la ligne ci-dessous au journal des effacements avant de le rejouer "
            "(docs/BACKUP_RECOVERY.md, § 3.3).\n\n" + ligne + "\n")
    except Exception as exc:                         # jamais d'échec de l'effacement pour un message
        logger.warning("Journal des effacements : message à l'exploitant en échec (%s)", type(exc).__name__)


def lire(fichier: Path | None = None) -> tuple[list[dict], int]:
    """(lignes valides dans l'ordre du fichier, nombre de lignes illisibles). Fichier absent : ([], 0)."""
    fichier = fichier or chemin()
    try:
        brut = fichier.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return [], 0
    lignes, illisibles = [], 0
    for texte in brut:
        if not texte.strip():
            continue
        ligne = _ligne_valide(texte)
        if ligne is not None:
            lignes.append(ligne)
        else:
            illisibles += 1
    return lignes, illisibles


def _ligne_valide(texte: str) -> dict | None:
    """La ligne du journal écrite dans ``texte``, ou None si ce n'en est pas une."""
    try:
        ligne = json.loads(texte)
    except ValueError:
        return None
    valide = (isinstance(ligne, dict) and ligne.get("evenement") in EVENEMENTS
              and isinstance(ligne.get("organisation"), str) and ligne["organisation"]
              and lire_date(ligne.get("quand")) is not None)
    if valide and ligne["evenement"] in _TYPES_PAR_EVENEMENT:
        valide = (ligne.get("type") in _TYPES_PAR_EVENEMENT[ligne["evenement"]]
                  and isinstance(ligne.get("objet"), str) and ligne["objet"])
    return ligne if valide else None


def fusionner(source: Path) -> tuple[int, int, int]:
    """Ajoute au journal les lignes valides de ``source`` qu'il n'a pas déjà ; rend (ajoutées, déjà connues, abîmées).

    Pour une restauration : ``source`` est un journal plus récent (mis de côté avant de restaurer ``uploads/``) ou un
    fichier où l'exploitant a collé les messages reçus depuis. On peut coller les messages entiers : tout ce qui n'est
    pas une ligne du journal est ignoré, et un préfixe de citation (« > ») devant une ligne ne gêne pas. « Abîmée » :
    une ligne qui ressemble à une ligne du journal mais ne se lit pas (coupée par la messagerie, par exemple) ; elle
    n'est pas ajoutée, à recopier à la main. Le rejeu range par date, l'ordre d'ajout ne compte pas."""
    nouvelles, abimees = [], 0
    for texte in source.read_text(encoding="utf-8", errors="replace").splitlines():
        debut, fin = texte.find("{"), texte.rfind("}")
        ligne = _ligne_valide(texte[debut:fin + 1]) if 0 <= debut < fin else None
        if ligne is not None:
            nouvelles.append({champ: ligne[champ] for champ in _CHAMPS if champ in ligne})   # rien d'autre n'entre
        elif '"evenement"' in texte:
            abimees += 1
    fichier = chemin()
    with _verrou(fichier):
        connues = {json.dumps(ligne, sort_keys=True) for ligne in lire(fichier)[0]}
        a_ajouter = []
        for ligne in nouvelles:
            cle = json.dumps(ligne, sort_keys=True)
            if cle not in connues:
                connues.add(cle)
                a_ajouter.append(json.dumps(ligne, ensure_ascii=True, separators=(",", ":")))
        if a_ajouter:
            _ajouter(fichier, a_ajouter)
    return len(a_ajouter), len(nouvelles) - len(a_ajouter), abimees


def elaguer(maintenant: datetime | None = None, jours: int = JOURS_DE_CONSERVATION) -> int:
    """Retire les lignes de plus de ``jours`` jours ; rend leur nombre. Une ligne illisible est gardée (elle se voit
    au rejeu). Le fichier est remplacé d'un coup : jamais de journal à moitié écrit."""
    fichier = chemin()
    seuil = (maintenant or datetime.utcnow()) - timedelta(days=jours)
    with _verrou(fichier):
        try:
            brut = fichier.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return 0
        gardees = []
        for texte in brut:
            try:
                quand = lire_date(json.loads(texte).get("quand"))
            except (ValueError, AttributeError):
                quand = None
            if quand is None or quand >= seuil:
                gardees.append(texte)
        retirees = len(brut) - len(gardees)
        if retirees:
            partiel = fichier.with_name(fichier.name + ".part")
            fd = os.open(partiel, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, "".join(t + "\n" for t in gardees).encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(partiel, fichier)
    return retirees
