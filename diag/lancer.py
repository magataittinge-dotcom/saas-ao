import sys, logging, os, io, subprocess, json, tempfile
sys.path[:0] = ["backend"]
logging.basicConfig(level=20)
from pathlib import Path
from services import archive_convertie as ac, isolement
from services.archive_convertie import _regles_landlock, _environnement, _bibliotheque
base = Path("backend/cache/archives/diag").resolve(); base.mkdir(parents=True, exist_ok=True)
(base / "recue").write_bytes(b"7z\xbc\xaf\x27\x1cABCDEF")
ici = Path("diag/enfant.py").resolve()
for reseau in ("auto", "seccomp", "aucun"):
    for landlock_ in (True, False):
        cfg = {"cmd": [sys.executable, "-I", "-S", "-B", str(ici), _bibliotheque()], "as_octets": 512 * 2**20, "fichier_octets": 10**9, "reseau": reseau, "fichier_etat": str(base / "reseau.txt")}
        if landlock_: cfg["landlock"] = {"regles": [*_regles_landlock(base), [str(ici.parent), 12 | 1 | 4]]}
        with open(base / "recue", "rb", buffering=0) as entree:
            r = subprocess.run([sys.executable, "-I", "-S", "backend/services/libreoffice_lanceur.py", json.dumps(cfg)], stdin=entree, capture_output=True, text=True, env=_environnement(base), cwd=base) if False else subprocess.run([sys.executable, "-I", "-S", str(Path("backend/services/libreoffice_lanceur.py").resolve()), json.dumps(cfg)], stdin=entree, capture_output=True, text=True, env=_environnement(base), cwd=base)
        print("=====", reseau, "landlock" if landlock_ else "", "code", r.returncode, (base / "reseau.txt").read_text()); print(r.stdout, r.stderr[-600:], flush=True)
