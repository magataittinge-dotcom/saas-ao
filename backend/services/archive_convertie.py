"""Un .7z ou un .rar, rouvert comme un ZIP : la suite du dépôt (noms, lots, plafonds, archives dans l'archive) ne connaît que lui.

Des acheteurs publient leur dossier ainsi, parfois un seul .7z dans le ZIP de la plateforme. ``archive_enfant.py`` en recopie chaque
fichier sans le recompresser, avec libarchive (licence BSD, paquet Ubuntu ``libarchive13t64``, docs/DEPLOYMENT.md § 2) : 160 Mo en
neuf secondes. Un fichier qui ne se relit pas fait refuser l'archive entière : un dossier amputé ne se verrait pas.

L'archive est hostile : elle se lit dans un processus à part, sans réseau ni ``.env`` ni ``uploads/``, comme les pages numérisées
(``services/ocr_local.py``), sous des plafonds de mémoire, de temps et de taille écrite."""
import ctypes.util
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import IO, Optional

from services import isolement, landlock
from services.archive_enfant import DEMESUREE, PROTEGEE

logger = logging.getLogger(__name__)

__all__ = ["ArchiveNonOuverte", "EXTENSIONS", "disponible", "en_zip"]

EXTENSIONS = frozenset({".7z", ".rar"})
_ATTENTE_S, _DELAI_S = 200, 300     # la réponse au navigateur tombe à dix minutes (deploy/nginx/synorix-proxy.conf)
_MEMOIRE_MO = 1024                  # le dictionnaire d'un .7z « ultra » : 64 Mo

_SERVICES = Path(__file__).resolve().parent
_VERROU = threading.Lock()


class ArchiveNonOuverte(RuntimeError):
    """``raison`` : ``attente`` (une autre archive tient la place), ``demesuree`` (plus que ``octets_max``), ``protegee`` (par un mot
    de passe), ``echec`` (abîmée, ou trop longue à ouvrir), ``indisponible``."""

    def __init__(self, raison: str) -> None:
        super().__init__(raison)
        self.raison = raison


@lru_cache(maxsize=1)
def _bibliotheque() -> Optional[str]:
    return ctypes.util.find_library("archive")


def disponible() -> bool:
    return _bibliotheque() is not None


def _dossier() -> Path:
    return Path(os.environ.get("SYNORIX_ARCHIVES_DIR") or _SERVICES.parent / "cache" / "archives")


@contextmanager
def en_zip(source: IO[bytes], octets_max: int, *, pendant: Optional[Callable[[int], None]] = None) -> Iterator[IO[bytes]]:
    """Le ZIP, sans compression, des fichiers de cette archive ; il quitte le disque à la sortie. Bloquant. ``pendant(octets)`` : ce
    qui est déjà recopié. Lève ``ArchiveNonOuverte``."""
    if not disponible():
        raise ArchiveNonOuverte("indisponible")
    racine = _dossier()
    with isolement.UneALaFois(_VERROU, racine / "archives.lock", _ATTENTE_S, lambda: ArchiveNonOuverte("attente")):
        isolement.balayer_anciens(racine, "archive-")
        base = racine / f"archive-{uuid.uuid4().hex}"
        try:
            base.mkdir(parents=True)
            with _sur_disque(source) as entree:
                _convertir(base, entree, octets_max, pendant)
            fd = isolement.ouvrir_regulier(base / "sortie.zip")
            if fd is None:
                raise ArchiveNonOuverte("echec")
        finally:
            shutil.rmtree(base, ignore_errors=True)     # le fichier ouvert reste lisible, puis disparaît avec son descripteur
    with os.fdopen(fd, "rb") as zip_:
        yield zip_


@contextmanager
def _sur_disque(source: IO[bytes]) -> Iterator[IO[bytes]]:
    """Le fichier que le programme lit par son entrée standard. Déjà sur le disque, il est rouvert à part (même un fichier temporaire
    sans nom), sans copie ; sinon, il y est copié."""
    if isinstance(source, tempfile.SpooledTemporaryFile):
        source.rollover()
    source.flush()
    try:
        entree = open(f"/proc/self/fd/{source.fileno()}", "rb", buffering=0)
    except (AttributeError, OSError):
        entree = tempfile.TemporaryFile(buffering=0)
        source.seek(0)
        shutil.copyfileobj(source, entree)
        entree.seek(0)
    with entree:
        yield entree


def _convertir(base: Path, entree: IO[bytes], octets_max: int, pendant: Optional[Callable[[int], None]]) -> None:
    sortie = base / "sortie.zip"
    cfg = {"cmd": [sys.executable, "-I", "-S", "-B", str(_SERVICES / "archive_enfant.py"), _bibliotheque()],
           "as_octets": _MEMOIRE_MO * 1024 * 1024, "fichier_octets": octets_max,
           "reseau": "auto", "fichier_etat": str(base / "reseau.txt"), "landlock": {"regles": _regles_landlock(base)}}

    def ecrits() -> int:
        try:
            return sortie.lstat().st_size
        except OSError:
            return 0

    debut = time.monotonic()
    try:
        code = isolement.executer([sys.executable, "-I", "-S", str(_SERVICES / "libreoffice_lanceur.py"), json.dumps(cfg)],
                                  _environnement(base), base, _DELAI_S, entree=entree,
                                  chaque_s=0.5, pendant=(lambda: pendant(ecrits())) if pendant is not None else None)
    except subprocess.TimeoutExpired:
        raise ArchiveNonOuverte("echec") from None
    except OSError as exc:
        logger.error("Ouverture d'une archive non lançable : %s", type(exc).__name__)
        raise ArchiveNonOuverte("indisponible") from exc
    duree, isolation = time.monotonic() - debut, isolement.etat_reseau(base)
    if code != 0:
        logger.warning("Archive non ouverte (code %s, %.0f s, isolation : %s)", code, duree, isolation)
        raise ArchiveNonOuverte({PROTEGEE: "protegee", DEMESUREE: "demesuree"}.get(code, "echec"))
    logger.info("Archive rouverte en ZIP : %d Mo en %.0f s (isolation : %s)", ecrits() // 1048576, duree, isolation)


def _environnement(base: Path) -> dict:
    """Liste blanche : rien d'autre n'est hérité de l'API. Sans langue UTF-8, libarchive perd les noms accentués."""
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(base), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TMPDIR": str(base)}


def _regles_landlock(base: Path) -> list:
    programmes = sorted({sys.prefix, sys.base_prefix, sys.exec_prefix, "/usr", "/lib", "/lib64"})
    return [*([chemin, landlock.LECTURE_EXEC] for chemin in programmes),
            *([chemin, landlock.LECTURE] for chemin in (str(_SERVICES), "/etc/ld.so.cache", "/dev/urandom")),
            [str(base), landlock.LECTURE | landlock.ECRITURE], ["/dev/null", landlock.READ_FILE | landlock.WRITE_FILE]]
