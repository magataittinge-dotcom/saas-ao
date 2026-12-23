"""Audit de décembre, point 23 : la sauvegarde de nuit emporte aussi les journaux du serveur (qui entre dessus peut
effacer les siens, pas ceux des nuits passées), sans jamais mettre en danger celle de la base et des pièces ; elle dit
si quelqu'un a effacé d'anciennes sauvegardes, et l'exploitant est prévenu le matin si elle n'est pas allée au bout.

`deploy/sauvegarde/synorix-sauvegarde.sh` tourne ici pour de vrai. Une nuit entière avec un vrai restic et un dépôt
local ; les pannes, avec un faux restic qui note ce qu'on lui demande. `pg_dump` et `pg_restore` sont simulés."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pytest

from services import alertes_exploitant, sauvegardes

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
        self.dump, self.temoins = racine / "travail" / "synorix.dump", racine / "temoins"
        self.env = {
            "PATH": f"{racine / 'bin'}:{os.environ['PATH']}", "HOME": str(racine), "XDG_CACHE_HOME": str(racine / "cache"),
            "SYNORIX_SAUVEGARDE_ENV": str(racine / "sauvegarde.env"), "SYNORIX_PG_DUMP": "pg_dump",
            "SYNORIX_PG_RESTORE": "pg_restore", "SYNORIX_UPLOADS": str(self.uploads),
            "SYNORIX_SAUVEGARDE_DIR": str(self.dump.parent), "SYNORIX_JOURNAUX": f"{self.journal} {self.nginx}",
            "SYNORIX_TEMOINS": str(self.temoins),
        }

    def commande(self, nom: str, corps: str) -> None:
        (self.racine / "bin" / nom).write_text(f"#!/usr/bin/env bash\n{corps}\n")
        (self.racine / "bin" / nom).chmod(0o755)

    def faux_restic(self, code_des_journaux: int = 0, instantanes: int = 1, panne: str = "aucune") -> None:
        liste = json.dumps([{"id": f"{n:064}", "short_id": f"{n:08}"} for n in range(instantanes)])
        self.commande("restic", f'echo "$*" >> {self.racine}/demandes\n'
                                f'case "$*" in backup*synorix-journaux*) exit {code_des_journaux};; {panne}*) exit 1;;\n'
                                f"snapshots*) echo '{liste}';; esac")

    def temoin(self, nom: str) -> str:
        fichier = self.temoins / nom
        return fichier.read_text().strip() if fichier.exists() else ""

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
    # Elle porte aussi une pièce effacée depuis par le client, rangée avec une autre qui sert toujours.
    banc.dump.parent.mkdir()
    banc.dump.write_text("DUMP d'un ancien mois")
    (banc.uploads / "plan.pdf").write_bytes(os.urandom(1_000_000))
    efface = b"une piece que le client a effacee"
    (tmp_path / "efface.pdf").write_bytes(efface)
    ancienne = lambda mois, *cibles: banc.restic("backup", "--tag", "synorix", "--host", "synorix", "--time",  # noqa: E731
                                                 f"2025-{mois:02d}-01 03:00:00", str(banc.dump), *map(str, cibles))
    ancienne(1, banc.uploads / "plan.pdf", tmp_path / "efface.pdf")
    contenu = hashlib.sha256(efface).hexdigest()
    assert banc.restic("cat", "blob", contenu) == efface.decode()
    with ThreadPoolExecutor(4) as fils:
        list(fils.map(lambda mois: ancienne(mois, banc.uploads), range(2, 8)))

    fait = banc.nuit()
    assert fait.returncode == 0, fait.stdout + fait.stderr
    assert "7 instantanés, 1 des journaux" in fait.stdout
    assert (banc.temoin("synorix"), banc.temoin("synorix-journaux")) == ("7", "1")
    assert stat.S_IMODE(banc.temoins.stat().st_mode) == 0o755           # Synorix n'est pas root : il doit pouvoir y lire
    assert contenu not in banc.restic("list", "blobs")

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
    assert banc.demandes()[:5] == ["backup synorix-journaux", "backup synorix", "forget synorix synorix-journaux",
                                   "check", "snapshots synorix"]
    assert ("journaux NON copiés (restic : code 1)" in fait.stdout) == (code == 1)
    assert ("sauvegarde OK" in fait.stdout) == (code != 1)
    assert (banc.temoin("synorix"), banc.temoin("synorix-journaux")) == ("1", "" if code == 1 else "1")


def test_sans_dossier_de_journaux_la_base_part_et_ca_se_dit(banc):
    banc.faux_restic()
    banc.env["SYNORIX_JOURNAUX"] = "/dossier/absent /autre/absent"
    fait = banc.nuit()
    assert fait.returncode == 1 and "journaux NON copiés (aucun dossier)" in fait.stdout
    assert banc.demandes()[0] == "backup synorix"
    assert (banc.temoin("synorix"), banc.temoin("synorix-journaux")) == ("1", "")


@pytest.mark.parametrize("panne", ["backup --quiet --tag synorix ", "forget", "check", "snapshots"])
def test_une_etape_en_echec_ne_laisse_aucun_temoin(banc, panne):
    banc.faux_restic(panne=panne.replace(" ", "\\ "))
    fait = banc.nuit()
    assert fait.returncode != 0 and "sauvegarde OK" not in fait.stdout and "effacées" not in fait.stdout
    assert not list(banc.temoins.iterdir())


def test_une_liste_de_sauvegardes_vide_ne_fait_pas_un_temoin(banc):
    banc.faux_restic(instantanes=0)
    banc.nuit()
    assert not list(banc.temoins.iterdir())


@pytest.mark.parametrize("reste, efface", [(15, False), (12, False), (11, True), (1, True)])
def test_d_anciennes_sauvegardes_effacees_se_voient_des_la_nuit_suivante(banc, reste, efface):
    """La rétention en retire deux de plus qu'elle n'en ajoute, au plus : au-delà, quelqu'un en a effacé."""
    banc.faux_restic(instantanes=reste)
    banc.temoins.mkdir()
    (banc.temoins / "synorix").write_text("14\n")
    (banc.temoins / "synorix-journaux").write_text("1\n")
    fait = banc.nuit()
    assert (fait.returncode == 1) == efface == ("d'anciennes ont été effacées" in fait.stdout) == ("sauvegarde OK" not in fait.stdout)
    assert banc.temoin("synorix") == ("14" if efface else str(reste))
    assert not efface or f"{reste} instantanés « synorix » au lieu de 14" in fait.stdout


def _gardes(nuits: set) -> set:
    """Ce que restic garde (7 jours, 4 semaines, 5 mois) : la dernière nuit de chaque période, et la plus ancienne tant
    que le compte n'y est pas."""
    gardes = set()
    for combien, periode in ((7, date.toordinal), (4, lambda n: n.isocalendar()[:2]), (5, lambda n: (n.year, n.month))):
        vues = {periode(nuit): nuit for nuit in sorted(nuits)}
        gardes |= set(list(vues.values())[-combien:]) | ({min(nuits)} if len(vues) < combien else set())
    return gardes


def test_les_durees_annoncees_aux_clients_tiennent():
    """Sauvegardes : six mois ; lignes de journal : douze. Avec les 30 jours pendant lesquels l'hébergeur garde ce qui a
    été effacé (31, il passe une fois par jour) et, pour les journaux, les six mois déjà vécus sur le serveur."""
    assert "--keep-daily 7 --keep-weekly 4 --keep-monthly 5 --prune --max-unused 0\n" in SCRIPT.read_text(encoding="utf-8")
    nuits, vie = set(), 0
    for n in range(800):
        ce_soir = date(2026, 1, 1) + timedelta(days=n)
        avant, nuits = nuits | {ce_soir}, _gardes(nuits | {ce_soir})
        assert len(nuits) >= len(avant) - 3                            # le seuil du script : trois partent, une arrive
        vie = max([vie, *((ce_soir - partie).days for partie in avant - nuits)])
    donnees, journaux = vie + 31, 182 + vie + 31
    assert (vie, donnees, journaux) == (124, 155, 337)
    doc = " ".join((DEPOT / "docs" / "BACKUP_RECOVERY.md").read_text(encoding="utf-8").split())
    assert "155 jours au plus" in doc and "337 jours au plus" in doc and '"daysFromHidingToDeleting": 30' in doc
    politique = (DEPOT / "frontend" / "public" / "legal" / "politique-confidentialite.md").read_text(encoding="utf-8")
    assert "| Logs techniques (sécurité) | 12 mois maximum |" in politique
    assert "Sauvegardes quotidiennes chiffrées, conservées jusqu'à 6 mois" in politique


def test_chaque_restauration_ecrite_dit_ce_qu_elle_restaure():
    """`latest` seul rendrait les journaux si la copie de la base a échoué la dernière nuit."""
    commandes = []
    for nom in ("BACKUP_RECOVERY.md", "DEPLOYMENT.md"):
        commandes += re.findall(r"^restic restore .*$", (DEPOT / "docs" / nom).read_text(encoding="utf-8"), re.M)
    assert len(commandes) == 4 and all(" --tag synorix" in c for c in commandes), commandes


def test_la_cle_du_serveur_ne_sait_pas_effacer_une_version():
    """Sans `deleteFiles`, un effacement ne fait que cacher (B2 : « required when you delete a specific version »)."""
    doc = (DEPOT / "docs" / "BACKUP_RECOVERY.md").read_text(encoding="utf-8")
    cle = re.search(r"^b2 key create --bucket \S+ serveur-synorix (\S+)$", doc, re.M)
    assert cle and set(cle[1].split(",")) == {"listBuckets", "listAllBucketNames", "readBuckets", "listFiles",
                                              "readFiles", "writeFiles"}


# ── Le matin : l'exploitant est prévenu si la sauvegarde n'est pas allée au bout ───────────────────────────────────

SIX_HEURES_TRENTE = 1_798_093_800.0        # 24/12/2026, 6 h 30 UTC
CETTE_NUIT, HIER = SIX_HEURES_TRENTE - 3.4 * 3600, SIX_HEURES_TRENTE - 27.4 * 3600


@pytest.fixture
def matin(tmp_path, monkeypatch):
    """Les témoins posés à ces heures, le passage de 6 h 30, et les messages partis."""
    messages = []
    monkeypatch.setattr(sauvegardes, "TEMOINS", tmp_path)
    monkeypatch.setattr(sauvegardes.get_settings(), "DEBUG", False)
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: messages.append((sujet, corps)) or True)

    def passer(**heures):
        for temoin, heure in heures.items():
            (tmp_path / temoin.replace("_", "-")).write_text("14")
            os.utime(tmp_path / temoin.replace("_", "-"), (heure, heure))
        return sauvegardes.surveiller(SIX_HEURES_TRENTE), messages
    return passer


def test_une_nuit_reussie_ne_dit_rien(matin):
    assert matin(synorix=CETTE_NUIT, synorix_journaux=CETTE_NUIT) == ([], [])


def test_une_nuit_manquee_previent_l_exploitant_et_dit_quoi_faire(matin, caplog):
    en_retard, [(sujet, corps)] = matin(synorix=HIER, synorix_journaux=CETTE_NUIT)
    assert en_retard == ["la base et les documents : dernière copie le 23/12/2026 à 03 h 06 UTC"]
    assert "n'est pas allée au bout" in sujet and f"- {en_retard[0]}\n" in corps and "journaux du serveur" not in corps
    assert "journalctl -u synorix-sauvegarde -n 50" in corps and "systemctl start synorix-sauvegarde" in corps
    assert [ligne.levelname for ligne in caplog.records if "ALERTE sauvegarde" in ligne.message] == ["ERROR"]


def test_une_sauvegarde_jamais_faite_se_dit_aussi(matin):
    en_retard, messages = matin()
    assert en_retard == ["la base et les documents : aucune copie connue", "les journaux du serveur : aucune copie connue"]
    assert len(messages) == 1


def test_rien_sur_un_poste_de_developpement(matin, monkeypatch):
    monkeypatch.setattr(sauvegardes.get_settings(), "DEBUG", True)
    assert matin() == ([], [])


def test_le_passage_du_matin_lit_ce_que_le_script_ecrit():
    from tasks import app
    entree = app.conf.beat_schedule["sauvegarde-de-nuit-chaque-matin"]
    assert entree["task"] in app.tasks and app.conf.timezone in (None, "UTC")
    assert (entree["schedule"].hour, entree["schedule"].minute) == ({6}, {30})
    assert "OnCalendar=*-*-* 03:00:00" in (DEPOT / "deploy" / "systemd" / "synorix-sauvegarde.timer").read_text(encoding="utf-8")
    script = SCRIPT.read_text(encoding="utf-8")
    assert f"TEMOINS=${{SYNORIX_TEMOINS:-{sauvegardes.TEMOINS}}}\n" in script
    assert re.findall(r"^temoin ([\w-]+);", script, re.M) == list(sauvegardes.COPIES)
