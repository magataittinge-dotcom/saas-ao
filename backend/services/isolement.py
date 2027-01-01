"""Ce que partagent les programmes extérieurs qui lisent des fichiers déposés : LibreOffice (``libreoffice_isole``) et
Tesseract (``ocr_local``).

Une seule place par programme pour toute la machine, un dossier jetable balayé après un arrêt brutal, un délai qui tue
tout le groupe de processus, et la lecture prudente de ce que le programme laisse derrière lui : il a lu un fichier
hostile, il est supposé compromis. La restriction elle-même (mémoire, réseau, fichiers) est posée par
``libreoffice_lanceur.py``, juste avant l'``exec`` du programme."""
from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Optional

logger = logging.getLogger(__name__)

VIEUX_DOSSIER_S = 3600


class UneALaFois:
    """Verrou à attente bornée, entre les fils ET entre les processus (``flock`` sur ``fichier``). À défaut (plate-forme sans
    ``fcntl``, dossier non inscriptible), le seul verrou de fil du processus. L'attente dépassée lève ``refus()``."""

    def __init__(self, verrou: threading.Lock, fichier: Path, attente: float, refus: Callable[[], Exception]) -> None:
        self.verrou, self.fichier, self.attente, self.refus = verrou, fichier, attente, refus
        self._ouvert = None
        self._tenu = False

    def __enter__(self):
        fin = time.monotonic() + self.attente
        if not self.verrou.acquire(timeout=max(0.0, self.attente)):
            raise self.refus()
        self._tenu = True
        try:
            import fcntl
            self.fichier.parent.mkdir(parents=True, exist_ok=True)
            self._ouvert = open(self.fichier, "a")
            while True:
                try:
                    fcntl.flock(self._ouvert, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except BlockingIOError:
                    if time.monotonic() >= fin:
                        raise self.refus() from None
                    time.sleep(0.2)
        except (ImportError, OSError) as e:
            if self._ouvert is not None:
                self._ouvert.close()
                self._ouvert = None
            logger.warning("Verrou entre processus indisponible (%s) : verrou de ce processus seul", type(e).__name__)
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc):
        try:
            if self._ouvert is not None:
                self._ouvert.close()      # ferme et libère le verrou de fichier
                self._ouvert = None
        finally:
            if self._tenu:
                self._tenu = False
                self.verrou.release()


def balayer_anciens(dossier: Path, prefixe: str) -> None:
    """Restes d'un arrêt brutal : dossiers ``<prefixe>…`` de plus d'une heure (sous le verrou)."""
    try:
        limite = time.time() - VIEUX_DOSSIER_S
        for d in dossier.glob(f"{prefixe}*"):
            if d.is_dir() and d.stat().st_mtime < limite:
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def _tuer_groupe(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def executer(cmd: list, env: dict, base: Path, delai: float, *, chaque_s: Optional[float] = None,
             pendant: Optional[Callable[[], None]] = None, entree: Optional[IO[bytes]] = None) -> int:
    """Lance ``cmd`` dans son propre groupe de processus ; au délai, TOUT le groupe est tué et ``subprocess.TimeoutExpired``
    est levée. Renvoie le code de sortie. ``pendant`` est appelé toutes les ``chaque_s`` secondes, dans le fil de l'appelant.
    ``entree`` : le fichier que le programme lit par son entrée standard."""
    fin = time.monotonic() + delai
    with open(base / "stderr.txt", "wb") as err:
        p = subprocess.Popen(cmd, env=env, cwd=str(base), stdin=subprocess.DEVNULL if entree is None else entree,
                             stdout=subprocess.DEVNULL, stderr=err, start_new_session=True,
                             close_fds=True)
        try:
            while True:
                reste = fin - time.monotonic()
                try:
                    return p.wait(timeout=max(0.0, reste if pendant is None else min(reste, chaque_s or 1.0)))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= fin:
                        raise
                    if pendant is not None:
                        pendant()
        finally:
            _tuer_groupe(p.pid)        # un enfant resté en vie après la fin du programme
            p.wait()


def ouvrir_regulier(chemin: Path) -> Optional[int]:
    """Descripteur d'un fichier ORDINAIRE du dossier jetable, ou None. Tout ce que le programme laisse dans ce dossier est
    hostile (il y écrit, supposé compromis) : un lien symbolique ``entree.pdf -> backend/.env`` ferait lire ce fichier
    par l'API et le rendrait à l'utilisateur comme « PDF » ; un FIFO ferait attendre l'ouverture sans fin. Pas de lien
    suivi (``O_NOFOLLOW``), pas de blocage (``O_NONBLOCK``), type vérifié sur le descripteur (pas de course)."""
    try:
        fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def lire_sobre(chemin: Path, max_octets: int = 300) -> Optional[str]:
    """Début d'un petit fichier texte du dossier jetable (état du lanceur, stderr), sans suivre de lien."""
    fd = ouvrir_regulier(chemin)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read(max_octets).decode("utf-8", errors="replace")


def ranger(fd: int, destination: Path, jeton: str) -> Path:
    """Copie le fichier ouvert vers ``destination``, d'un coup : jamais un fichier à moitié écrit sous son vrai nom."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    partiel = destination.with_name(f"{destination.name}.{jeton}.part")
    with os.fdopen(fd, "rb") as source, open(partiel, "wb") as sortie:
        shutil.copyfileobj(source, sortie)
    os.replace(partiel, destination)
    return destination


_ETAT_VALIDE = re.compile(r"^[a-z+\-]+( \([^\n\r]{0,250}\))?$")


def etat_reseau(base: Path) -> str:
    """Niveau d'isolation écrit par le lanceur, vérifié : le programme peut réécrire ce fichier (il est dans son dossier), le
    journal n'en reçoit donc que le format attendu (jeton d'isolation, refus éventuels), jamais un contenu quelconque."""
    texte = lire_sobre(base / "reseau.txt")
    if texte is not None and _ETAT_VALIDE.match(texte):
        return texte
    return "inconnu"
