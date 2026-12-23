"""Audit de décembre, point 23 : la sauvegarde de nuit emporte aussi les journaux du serveur (qui entre dessus peut
effacer les siens, pas ceux des nuits passées), sans jamais mettre en danger celle de la base et des pièces.

`deploy/sauvegarde/synorix-sauvegarde.sh` tourne ici pour de vrai. Une nuit entière avec un vrai restic et un dépôt
local ; les pannes, avec un faux restic qui note ce qu'on lui demande. `pg_dump` et `pg_restore` sont simulés."""
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parents[2]
SCRIPT = DEPOT / "deploy" / "sauvegarde" / "synorix-sauvegarde.sh"
RESTIC = shutil.which("restic")


class Banc:
    def __init__(self, racine: Path):
        self.racine = racine
        (racine / "bin").mkdir()
        self.commande("pg_dump", 'echo "DUMP de $2"')
        self.commande("pg_restore", 'grep -q DUMP "$2"')
        self.commande("logger", "exit 0")
        self.commande("journalctl", "exit 0")
        (racine / "mdp").write_text("mot de passe du banc")
        (racine / "sauvegarde.env").write_text(f"RESTIC_REPOSITORY={racine}/depot\nRESTIC_PASSWORD_FILE={racine}/mdp\n")
        self.uploads, self.journal, self.nginx = racine / "uploads", racine / "log" / "journal", racine / "log" / "nginx"
        for dossier, fichier in ((self.uploads, "piece.pdf"), (self.journal, "system.journal"), (self.nginx, "synorix.access.log")):
            dossier.mkdir(parents=True)
            (dossier / fichier).write_text(f"contenu de {fichier}")
        self.dump = racine / "travail" / "synorix.dump"
        self.env = {
            "PATH": f"{racine / 'bin'}:{os.environ['PATH']}", "HOME": str(racine), "XDG_CACHE_HOME": str(racine / "cache"),
            "SYNORIX_SAUVEGARDE_ENV": str(racine / "sauvegarde.env"), "SYNORIX_PG_DUMP": "pg_dump",
            "SYNORIX_PG_RESTORE": "pg_restore", "SYNORIX_UPLOADS": str(self.uploads),
            "SYNORIX_SAUVEGARDE_DIR": str(self.dump.parent), "SYNORIX_JOURNAUX": f"{self.journal} {self.nginx}",
        }

    def commande(self, nom: str, corps: str) -> None:
        (self.racine / "bin" / nom).write_text(f"#!/usr/bin/env bash\n{corps}\n")
        (self.racine / "bin" / nom).chmod(0o755)

    def faux_restic(self, code_des_journaux: int = 0) -> None:
        self.commande("restic", f'echo "$*" >> {self.racine}/demandes\n'
                                f'case "$*" in backup*synorix-journaux*) exit {code_des_journaux};; esac')

    def demandes(self) -> list:
        """Ce que le script a demandé au faux restic : le verbe et l'étiquette, dans l'ordre."""
        lignes = (self.racine / "demandes").read_text().splitlines()
        return [" ".join([ligne.split()[0], *re.findall(r"--tag (\S+)", ligne)]) for ligne in lignes]

    def restic(self, *arguments: str) -> str:
        env = {**self.env, "RESTIC_REPOSITORY": f"{self.racine}/depot", "RESTIC_PASSWORD_FILE": f"{self.racine}/mdp"}
        return subprocess.run([RESTIC, *arguments], env=env, capture_output=True, text=True, timeout=60, check=True).stdout

    def nuit(self) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SCRIPT)], env=self.env, capture_output=True, text=True, timeout=120)


@pytest.fixture
def banc(tmp_path):
    return Banc(tmp_path)


@pytest.mark.skipif(RESTIC is None, reason="restic absent (paquet « restic »)")
def test_une_nuit_entiere_avec_le_vrai_restic(banc, tmp_path):
    banc.restic("init")
    # Sept mois de sauvegardes, la première d'avant tout dépôt (sans uploads/) : elle doit expirer comme les autres.
    # restic compte à part chaque liste de dossiers ; seule dans la sienne, elle n'aurait plus jamais été effacée.
    banc.dump.parent.mkdir()
    banc.dump.write_text("DUMP d'un ancien mois")
    with ThreadPoolExecutor(4) as fils:
        list(fils.map(lambda mois: banc.restic(
            "backup", "--tag", "synorix", "--host", "synorix", "--time", f"2025-{mois:02d}-01 03:00:00", str(banc.dump),
            *([str(banc.uploads)] if mois > 1 else [])), range(1, 8)))

    fait = banc.nuit()
    assert fait.returncode == 0, fait.stdout + fait.stderr
    assert "7 instantanés, 1 des journaux" in fait.stdout

    *anciens, journaux, donnees = sorted(json.loads(banc.restic("snapshots", "--json")), key=lambda i: i["time"])
    assert [i["time"][:7] for i in anciens] == [f"2025-{mois:02d}" for mois in range(2, 8)]
    assert (journaux["tags"], journaux["paths"]) == (["synorix-journaux"], [str(banc.journal), str(banc.nginx)])
    # La base et les pièces partent en dernier : même sans étiquette, « latest » les rend.
    assert (donnees["tags"], donnees["paths"]) == (["synorix"], sorted([str(banc.dump), str(banc.uploads)]))

    banc.restic("restore", "latest", "--tag", "synorix", "--target", str(tmp_path / "rendu"))
    assert (tmp_path / f"rendu{banc.dump}").read_text() == "DUMP de synorix\n"
    banc.restic("restore", "latest", "--tag", "synorix-journaux", "--target", str(tmp_path / "rendu"))
    assert (tmp_path / f"rendu{banc.journal}/system.journal").read_text() == "contenu de system.journal"


@pytest.mark.parametrize("code, attendu", [(0, 0), (3, 0), (1, 1)],
                         ids=["tout-va-bien", "un-fichier-a-tourne", "journaux-non-copies"])
def test_un_probleme_sur_les_journaux_n_arrete_ni_la_base_ni_la_retention(banc, code, attendu):
    banc.faux_restic(code_des_journaux=code)
    fait = banc.nuit()
    assert fait.returncode == attendu, fait.stdout + fait.stderr
    assert banc.demandes()[:4] == ["backup synorix-journaux", "backup synorix", "forget synorix synorix-journaux", "check"]
    assert ("journaux NON copiés (restic : code 1)" in fait.stdout) == (code == 1)
    assert ("sauvegarde OK" in fait.stdout) == (code != 1)


def test_sans_dossier_de_journaux_la_sauvegarde_se_fait(banc):
    banc.faux_restic()
    banc.env["SYNORIX_JOURNAUX"] = "/dossier/absent /autre/absent"
    assert banc.nuit().returncode == 0
    assert banc.demandes()[:3] == ["backup synorix", "forget synorix synorix-journaux", "check"]


def test_une_ligne_de_journal_ne_vit_jamais_plus_de_douze_mois():
    """Six mois sur le serveur (182 jours au plus) et, dans les sauvegardes, la dernière nuit des six derniers mois."""
    assert "--keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune" in SCRIPT.read_text(encoding="utf-8")
    plus_vieille = 0
    for n in range(800):
        soir = date(2026, 1, 1) + timedelta(days=n)
        mois = soir.year * 12 + soir.month - 1 - 4                      # le mois qui suit le plus ancien des six gardés
        plus_vieille = max(plus_vieille, (soir - (date(mois // 12, mois % 12 + 1, 1) - timedelta(days=1))).days)
    assert plus_vieille == 153 and 182 + plus_vieille <= 365
    doc = (DEPOT / "docs" / "BACKUP_RECOVERY.md").read_text(encoding="utf-8")
    assert "(153 jours)" in doc and "335 jours au plus" in doc
    politique = (DEPOT / "frontend" / "public" / "legal" / "politique-confidentialite.md").read_text(encoding="utf-8")
    assert "| Logs techniques (sécurité) | 12 mois maximum |" in politique


def test_chaque_restauration_ecrite_dit_ce_qu_elle_restaure():
    """`latest` seul rendrait les journaux si la copie de la base a échoué la dernière nuit."""
    commandes = []
    for nom in ("BACKUP_RECOVERY.md", "DEPLOYMENT.md"):
        commandes += re.findall(r"^restic restore .*$", (DEPOT / "docs" / nom).read_text(encoding="utf-8"), re.M)
    assert len(commandes) == 4 and all(" --tag synorix" in c for c in commandes), commandes
