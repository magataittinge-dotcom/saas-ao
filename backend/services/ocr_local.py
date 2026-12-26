"""Le texte des pages numérisées (scans), reconnu sur le serveur par Tesseract : gratuit, et rien ne sort de la machine.

Un règlement imprimé, signé puis numérisé ne porte aucun texte : sans cela, ni critère, ni date de remise, ni pièce à fournir.
``copie_lisible`` en fait une copie où chaque page numérisée garde son image et reçoit son texte, invisible, à sa place : cette
copie se lit, se cite et se surligne ensuite comme n'importe quel PDF. Le fichier déposé n'est jamais modifié. Une photo (JPEG ou
PNG) se lit comme un document d'une page.

Tesseract 5 (Apache-2.0), paquets Ubuntu ``tesseract-ocr`` et ``tesseract-ocr-fra`` (docs/DEPLOYMENT.md § 2). Mesuré sur trois
pièces réelles imprimées puis numérisées à 200 points par pouce : 96 à 99 % des mots, 1 à 2 s par page, 62 Mo.

Le fichier est hostile : ``ocr_enfant.py`` l'ouvre dans un dossier jetable, sous le lanceur de LibreOffice (mémoire plafonnée,
``connect()`` refusé, fichiers en liste blanche), une seule pièce à la fois sur la machine, sous un délai.
``SYNORIX_OCR=0`` l'éteint ; ``SYNORIX_OCR_DIR`` : dossier de travail."""
from __future__ import annotations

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
from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Optional

from services import isolement, landlock

logger = logging.getLogger(__name__)

__all__ = ["OcrEchoue", "PAGES_MAX", "Reconnues", "copie_jetable", "copie_lisible", "disponible"]

PAGES_MAX = 150                 # par pièce : au-delà, plus de cinq minutes de calcul
_ATTENTE_S = 1800               # la place, prise par la pièce d'un autre client
_DELAI_BASE_S, _DELAI_PAR_PAGE_S = 60, 30
_MEMOIRE_MO, _FICHIER_MO = 1024, 512

_SERVICES = Path(__file__).resolve().parent
_VERROU = threading.Lock()


class OcrEchoue(RuntimeError):
    """``raison`` : ``attente`` (une autre pièce tient la place), ``delai``, ``echec`` (fichier abîmé ou trop lourd),
    ``indisponible``."""

    def __init__(self, raison: str) -> None:
        super().__init__(raison)
        self.raison = raison


class Reconnues(NamedTuple):
    """Numéros de pages, 1 = première."""
    lues: tuple[int, ...]
    blanches: tuple[int, ...]


@lru_cache(maxsize=1)
def _programme() -> Optional[str]:
    """Tesseract, s'il est installé avec le français."""
    programme = shutil.which("tesseract", path="/usr/local/bin:/usr/bin:/bin")
    if programme is None:
        return None
    try:
        langues = subprocess.run([programme, "--list-langs"], capture_output=True, timeout=20, env=_environnement(Path("/"))).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    return programme if b"fra" in langues else None


def disponible() -> bool:
    return os.environ.get("SYNORIX_OCR", "1").strip() != "0" and _programme() is not None


def _dossier() -> Path:
    return Path(os.environ.get("SYNORIX_OCR_DIR") or _SERVICES.parent / "cache" / "ocr")


def _environnement(base: Path) -> dict:
    """Liste blanche : rien d'autre n'est hérité de l'API (ni clé, ni URL de base)."""
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(base), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "TMPDIR": str(base), "PYTHONDONTWRITEBYTECODE": "1"}


def _regles_landlock(base: Path) -> list:
    """En lecture seule : le système, Python et ses paquets, le code de ``services`` ; en écriture : le dossier jetable."""
    programmes = {sys.prefix, sys.base_prefix, sys.exec_prefix, "/usr", "/lib", "/lib64", _programme(),
                  *(p for p in sys.path if "site-packages" in p and os.path.isdir(p))}
    lecture = (str(_SERVICES), "/etc/ld.so.cache", "/dev/urandom")
    return [*([chemin, landlock.LECTURE_EXEC] for chemin in sorted(programmes)), *([chemin, landlock.LECTURE] for chemin in lecture),
            [str(base), landlock.LECTURE | landlock.ECRITURE], ["/dev/null", landlock.READ_FILE | landlock.WRITE_FILE]]


def copie_lisible(entree: Path, destination: Path, pages: Sequence[int], *,
                  on_page: Optional[Callable[[int, int], None]] = None, attente_s: float = _ATTENTE_S) -> Reconnues:
    """Écrit dans ``destination`` la copie de ce PDF où le texte de ces pages (1 = première) est reconnu ; rien, si aucune n'a pu
    l'être. Bloquant. ``on_page(faites, à faire)`` : l'avancement. Lève ``OcrEchoue``."""
    if not disponible():
        raise OcrEchoue("indisponible")
    pages = list(pages)[:PAGES_MAX]
    racine = _dossier()
    with isolement.UneALaFois(_VERROU, racine / "ocr.lock", attente_s, lambda: OcrEchoue("attente")):
        isolement.balayer_anciens(racine, "ocr-")
        base = racine / f"ocr-{uuid.uuid4().hex}"
        try:
            base.mkdir(parents=True)
            shutil.copyfile(entree, base / ("entree.pdf" if entree.suffix.lower() == ".pdf" else "entree.image"))
            code, duree = _lancer(base, pages, on_page)
            bilan = _bilan(base, pages) if code == 0 else None
            if bilan is None:
                logger.error("Pages numérisées non lues (code %s, %.0f s, isolation : %s) : %s", code, duree, isolement.etat_reseau(base),
                             _derniere_erreur(base))
                raise OcrEchoue("echec")
            logger.info("%d pages numérisées sur %d reconnues en %.0f s (isolation : %s)", len(bilan.lues), len(pages), duree,
                        isolement.etat_reseau(base))
            if bilan.lues:
                copie = isolement.ouvrir_regulier(base / "copie.pdf")
                if copie is None:
                    raise OcrEchoue("echec")
                isolement.ranger(copie, destination, uuid.uuid4().hex[:8])
            return bilan
        finally:
            shutil.rmtree(base, ignore_errors=True)


def copie_jetable(entree: Path, pages: Sequence[int], *, attente_s: float) -> bytes:
    """Les octets de ``copie_lisible``, dont rien ne reste sur le disque ; b"" si aucune de ces pages n'a pu être reconnue."""
    _dossier().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ocr-", dir=_dossier()) as jetable:
        copie = Path(jetable) / "copie.pdf"
        return copie.read_bytes() if copie_lisible(entree, copie, pages, attente_s=attente_s).lues else b""


def _lancer(base: Path, pages: list[int], on_page: Optional[Callable[[int, int], None]]) -> tuple[int, float]:
    demande = json.dumps({"pages": pages, "tesseract": _programme()})
    cfg = {"cmd": [sys.executable, "-I", "-B", str(_SERVICES / "ocr_enfant.py"), demande],
           "as_octets": _MEMOIRE_MO * 1024 * 1024, "fichier_octets": _FICHIER_MO * 1024 * 1024,
           "reseau": "auto", "fichier_etat": str(base / "reseau.txt"), "landlock": {"regles": _regles_landlock(base)}}
    dites = 0

    def avancer() -> None:
        nonlocal dites
        faites = isolement.lire_sobre(base / "avance.txt", 8) or ""
        if faites.isdecimal() and dites < int(faites) <= len(pages):
            dites = int(faites)
            on_page(dites, len(pages))

    debut = time.monotonic()
    try:
        code = isolement.executer([sys.executable, "-I", "-S", str(_SERVICES / "libreoffice_lanceur.py"), json.dumps(cfg)],
                                  _environnement(base), base, _DELAI_BASE_S + _DELAI_PAR_PAGE_S * len(pages),
                                  chaque_s=0.5, pendant=avancer if on_page is not None else None)
    except subprocess.TimeoutExpired:
        raise OcrEchoue("delai") from None
    except OSError as exc:
        logger.error("Lecture des pages numérisées non lançable : %s", type(exc).__name__)
        raise OcrEchoue("indisponible") from exc
    if on_page is not None:
        avancer()
    return code, time.monotonic() - debut


def _bilan(base: Path, demandees: list[int]) -> Optional[Reconnues]:
    """Ce que l'enfant dit avoir lu, vérifié : il a ouvert un fichier hostile."""
    try:
        dit = json.loads(isolement.lire_sobre(base / "bilan.json", 16 * PAGES_MAX) or "")
        lues, blanches = (tuple(numero for numero in demandees if numero in dit[genre]) for genre in Reconnues._fields)
    except (KeyError, TypeError, ValueError):
        return None
    return Reconnues(lues, blanches)


def _derniere_erreur(base: Path) -> str:
    """Le nom de l'erreur Python de l'enfant, jamais un contenu : sa dernière ligne jusqu'aux deux-points."""
    derniere = (isolement.lire_sobre(base / "stderr.txt", 20_000) or "").rstrip().rsplit("\n", 1)[-1].partition(":")[0]
    return derniere if derniere.replace(".", "").replace("_", "").isalnum() and len(derniere) <= 60 else "sans précision"
