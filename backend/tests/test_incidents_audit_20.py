"""Audit de décembre, point 20 : le plan d'incident (docs/INCIDENTS.md) et ses deux outils.

- `scripts/acces_croises.py` : qui a ouvert les données d'une autre entreprise, d'après le journal du serveur. Les lignes
  relues ici sont celles que l'API écrit vraiment (`services/journaux.FormatAcces`, format de `log_config.json`).
- `scripts/deconnecter.py` : fermer toutes les sessions. Faux Clerk, aucun appel réel.
- Les commandes du document sont lues dans le document, et lancées quand le poste le permet."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import String, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import models  # noqa: F401 — toutes les tables enregistrées
from config import Settings
from database import Base
from models.avis_veille import AvisVeille
from models.compliance_item import ComplianceItem
from models.document import Document
from models.notification import Notification
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.reference import Reference
from models.team_member import TeamMember
from models.user import User
from scripts import acces_croises, deconnecter
from services import journal_effacements as je
from services import journaux

BACKEND = Path(__file__).resolve().parents[1]
DOCS = BACKEND.parent / "docs"
PLAN = (DOCS / "INCIDENTS.md").read_text(encoding="utf-8")


def _id(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-000000000000"


ORG_A, ORG_B, ANNE, BASILE = _id(0xA), _id(0xB), _id(0xA1), _id(0xB1)
FICHIER = _id(0xF)                                   # l'identifiant qui ouvre le nom d'un fichier : aucune ligne ne le porte
AVIS = _id(0xC)
AO, PIECE, EXIGENCE, COFFRE, REFERENCE, PERSONNE, AVERTISSEMENT = (_id(0xA0 + n) for n in range(2, 9))
OBJETS_DE_A = {
    "ao": f"/api/projects/{AO}",
    "liste-d-un-ao": f"/api/projects/{AO}/compliance?lot_id=lot3",
    "piece": f"/api/projects/{AO}/documents/{PIECE}/preview",
    "exigence-seule": f"/api/sources/{EXIGENCE}",
    "coffre": f"/api/documents/{COFFRE}",
    "reference": f"/api/references/{REFERENCE}",
    "personne": f"/api/users/team/{PERSONNE}",
    "avertissement": f"/api/notifications/{AVERTISSEMENT}/read",
    "fichier-d-un-ao": f"/api/files/view/projects/{AO}/{FICHIER}-URSSAF%20Jean%20Dupont.pdf?org={ORG_B}&exp=1&sig=x",
    "fichier-du-coffre": f"/api/files/view/organizations/{ORG_A}/vault/{FICHIER}-Kbis.pdf?org={ORG_B}&exp=1&sig=x",
    "lien-de-fichier": f"/api/files/sign?path=%2Fuploads%2Fprojects%2F{AO}%2F{FICHIER}-Kbis.pdf",
}


def _deux_entreprises(db_session):
    db_session.add_all([Organization(id=ORG_A, name="Maçonnerie Dupont"), Organization(id=ORG_B, name="Peinture Benali")])
    db_session.flush()
    db_session.add_all([
        User(id=ANNE, email="anne@a.invalid", name="Anne Dupont", organization_id=ORG_A),
        User(id=BASILE, email="basile@b.invalid", name="Basile Benali", organization_id=ORG_B),
        Project(id=AO, organization_id=ORG_A, name="Groupe scolaire"),
        Document(id=COFFRE, organization_id=ORG_A, type="kbis", file_url="/uploads/x.pdf", file_name="x.pdf"),
        Reference(id=REFERENCE, organization_id=ORG_A, intitule="Mairie"),
        TeamMember(id=PERSONNE, organization_id=ORG_A, name="Karim Benali", role="Conducteur"),
        Notification(id=AVERTISSEMENT, organization_id=ORG_A, type="analyse", titre="Fini"),
        AvisVeille(id=AVIS, id_boamp="26-1", objet="Réfection d'une toiture", url_avis="https://boamp.invalid/26-1",
                   date_parution=date(2026, 12, 1)),
    ])
    db_session.flush()
    db_session.add_all([
        ProjectDocument(id=PIECE, project_id=AO, type="rc", file_url="/uploads/y.pdf", file_name="y.pdf"),
        ComplianceItem(id=EXIGENCE, project_id=AO, exigence_text="Attestation d'assurance"),
    ])
    db_session.commit()


@pytest.fixture
def deux_entreprises(db_session):
    _deux_entreprises(db_session)


def ligne(chemin: str, org: str = "", user: str = "", statut: int = 200, methode: str = "GET", jour: int = 20) -> str:
    """Une ligne d'accès, écrite par le vrai format et rendue comme `journalctl -o short-iso`."""
    config = json.loads((BACKEND / "log_config.json").read_text(encoding="utf-8"))["formatters"]["access"]
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("203.0.113.9:0", methode, chemin, "1.1", statut), None)
    jeton = journaux._fiche.set({"debut": 0.0, "org": org, "user": user})
    try:
        texte = journaux.FormatAcces(fmt=config["fmt"], use_colors=config["use_colors"]).format(record)
    finally:
        journaux._fiche.reset(jeton)
    return f"2026-12-{jour:02d}T10:00:00+0000 synorix uvicorn[812]: {texte}\n"


# ── Qui a ouvert les données de qui ───────────────────────────────────────────────────────────────────────────────

def test_chacun_chez_soi_aucun_acces_croise(deux_entreprises, capsys):
    lignes = [ligne(chemin, ORG_A, ANNE) for chemin in OBJETS_DE_A.values()]
    lignes += [
        *(ligne(chemin, ORG_B, BASILE, statut) for chemin in OBJETS_DE_A.values() for statut in (401, 403, 404, 422, 500)),
        *(ligne(chemin, methode="OPTIONS") for chemin in OBJETS_DE_A.values()),
        ligne(f"/api/veille/avis/{AVIS}/creer-ao", ORG_B, BASILE, 201, "POST"),      # un avis de marché est public
        ligne(f"/api/projects?apres={AO}", ORG_B, BASILE), ligne("/api/health"), "2026-12-20T10:00:00+0000 autre ligne\n",
    ]
    assert acces_croises.main(lignes) == 0
    sortie = capsys.readouterr().out
    assert f"Requêtes lues : {len(lignes) - 1}." in sortie and "accès croisé : 0." in sortie
    assert ORG_A not in sortie and "effacés depuis" not in sortie      # le nom d'un fichier n'est pas un objet effacé


@pytest.mark.parametrize("statut", [200, 304])
@pytest.mark.parametrize("lecteur", [(ORG_B, BASILE), ("", "")], ids=["autre-entreprise", "sans-compte"])
@pytest.mark.parametrize("objet", OBJETS_DE_A)
def test_un_acces_croise_se_retrouve(deux_entreprises, capsys, objet, lecteur, statut):
    chemin = OBJETS_DE_A[objet]
    lignes = [ligne(chemin, ORG_A, ANNE, jour=18), ligne(chemin, *lecteur, statut, jour=19),
              ligne(chemin, *lecteur, statut, jour=21)]
    assert acces_croises.main(lignes) == 1
    touchee, detail, bilan = capsys.readouterr().out.splitlines()
    org, user = (valeur or "-" for valeur in lecteur)
    assert touchee.startswith(f"entreprise {ORG_A} : GET /api/")
    assert detail.strip() == ("2 fois, du 2026-12-19T10:00:00+0000 au 2026-12-21T10:00:00+0000, "
                              f"par le compte {user} de l'entreprise {org}")
    assert bilan == "Requêtes lues : 3. Objets ouverts : %d. Entreprises touchées par un accès croisé : 1." % (
        2 if objet == "piece" else 1)
    assert not any(mot in touchee for mot in ("Dupont", "URSSAF", "Kbis", "lot3", "sig="))


def test_un_objet_efface_depuis_se_retrouve_au_journal_des_effacements(deux_entreprises, db_session, capsys):
    je.inscrire(je.OBJET_SUPPRIME, ORG_A, type_objet="projet", objet=AO, quand=datetime(2026, 12, 21))
    db_session.query(ProjectDocument).delete()
    db_session.query(ComplianceItem).delete()
    db_session.query(Project).delete()
    db_session.commit()
    croise = ligne(f"/api/projects/{AO}", ORG_B, BASILE)
    assert acces_croises.main([croise]) == 1
    capsys.readouterr()

    je.chemin().unlink()                             # ni la base ni le journal ne le connaissent : ça se dit
    assert acces_croises.main([croise]) == 0
    assert "effacés depuis n'a pas pu être vérifié. Leur nombre : 1." in capsys.readouterr().out


def test_sans_une_seule_requete_lue_rien_n_est_prouve(capsys):
    for lignes in ([], ["-- No entries --\n"]):
        assert acces_croises.main(lignes) == 2
        sortie = capsys.readouterr()
        assert not sortie.out and "Aucune requête lue" in sortie.err


def test_plus_d_objets_qu_une_requete_n_en_porte(deux_entreprises, capsys, monkeypatch):
    monkeypatch.setattr(acces_croises, "_LOT", 2)
    assert acces_croises.main([ligne(chemin, ORG_B, BASILE) for chemin in OBJETS_DE_A.values()]) == 1
    sortie = capsys.readouterr().out
    assert sortie.count(f"entreprise {ORG_A} : ") == len(OBJETS_DE_A)


def test_chaque_table_dit_a_quelle_entreprise_elle_appartient():
    """Une table ajoutée demain sans lien vers une entreprise ferait passer ses accès croisés pour des lectures
    publiques : la nommer ici, avec sa raison, ou lui donner ce lien."""
    publiques = {"avis_veille",                      # avis de marché du BOAMP, communs à tous
                 "depenses_ia_anonymes",             # dépense du jour des comptes supprimés : à personne, exprès
                 "essais_consommes",                 # empreintes de SIREN, sans identifiant
                 "versions_ia"}                      # versions de modèles d'IA adoptées par la veille, communes à tous
    tables = Base.metadata.sorted_tables
    assert {t.name for t in tables if acces_croises.organisation_de(t) is None} == publiques
    assert all(isinstance(t.c.id.type, String) for t in tables if "id" in t.c)     # comparé à un texte par PostgreSQL


# ── Déconnecter tout le monde ─────────────────────────────────────────────────────────────────────────────────────

class FauxClerk:
    """Clerk vu de l'API : des comptes, leurs sessions ouvertes, et ce qu'on lui a demandé."""

    def __init__(self, sessions: dict[str, list[str]], enveloppe: bool = False):
        self.sessions, self.enveloppe = {compte: list(ouvertes) for compte, ouvertes in sessions.items()}, enveloppe
        self.appels: list[str] = []
        self.pannes: list[httpx.Response] = []       # rendues d'abord, dans l'ordre
        self.collantes: set[str] = set()             # sessions que Clerk refuse de fermer

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        assert requete.headers["Authorization"] == "Bearer test-clerk-secret" and requete.url.host == "api.clerk.com"
        self.appels.append(f"{requete.method} {requete.url.path}")
        if self.pannes:
            return self.pannes.pop(0)
        voulu = dict(requete.url.params)
        if requete.url.path == "/v1/users":
            debut = int(voulu["offset"])
            return self._liste([{"id": c} for c in list(self.sessions)[debut:debut + int(voulu["limit"])]])
        if requete.url.path == "/v1/sessions":
            assert voulu["status"] == "active"
            return self._liste([{"id": s, "status": "active"} for s in self.sessions[voulu["user_id"]]])
        _, _, _, session, geste = requete.url.path.split("/")
        assert (requete.method, geste) == ("POST", "revoke")
        if session in self.collantes:
            return httpx.Response(400, json={"errors": []})
        for ouvertes in self.sessions.values():
            if session in ouvertes:
                ouvertes.remove(session)
        return httpx.Response(200, json={"id": session, "status": "revoked"})

    def _liste(self, lignes: list) -> httpx.Response:
        return httpx.Response(200, json={"data": lignes, "total_count": len(lignes)} if self.enveloppe else lignes)

    def lancer(self, *options: str) -> int:
        return deconnecter.main(list(options), transport=httpx.MockTransport(self))


@pytest.fixture
def sans_attente(monkeypatch):
    attentes: list[float] = []
    monkeypatch.setattr(deconnecter.time, "sleep", attentes.append)
    return attentes


COMPTES = {"user_1": ["sess_1a", "sess_1b"], "user_2": [], "user_3": ["sess_3"]}


@pytest.mark.parametrize("enveloppe", [False, True], ids=["liste", "page"])
def test_deconnecter_simule_puis_ferme_chaque_session(capsys, monkeypatch, enveloppe):
    monkeypatch.setattr(deconnecter, "PAGE", 2)      # trois comptes : deux pages
    clerk = FauxClerk(COMPTES, enveloppe)
    assert clerk.lancer() == 0
    assert "Comptes : 3. Sessions ouvertes : 3. Simulation" in capsys.readouterr().out
    assert clerk.sessions == COMPTES and not any(appel.startswith("POST") for appel in clerk.appels)

    assert clerk.lancer("--appliquer") == 0
    assert "Comptes : 3. Sessions fermées : 3. Encore ouvertes : 0." in capsys.readouterr().out
    assert not any(clerk.sessions.values())


def test_une_session_qui_reste_ouverte_se_voit(capsys):
    clerk = FauxClerk(COMPTES)
    clerk.collantes = {"sess_1b"}
    assert clerk.lancer("--appliquer") == 2
    sortie = capsys.readouterr()
    assert "Sessions fermées : 2. Encore ouvertes : 1." in sortie.out and "tableau de bord de Clerk" in sortie.err
    assert clerk.sessions == {"user_1": ["sess_1b"], "user_2": [], "user_3": []}


def test_clerk_demande_d_attendre_la_demande_est_refaite(sans_attente):
    clerk = FauxClerk(COMPTES)
    clerk.pannes = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(429),
                    httpx.Response(429, headers={"Retry-After": "3600"})]
    assert clerk.lancer("--appliquer") == 0
    assert sans_attente == [7, 5, 60] and not any(clerk.sessions.values())


@pytest.mark.parametrize("panne, dit", [
    (lambda: httpx.Response(401), "la clé CLERK_SECRET_KEY est refusée"),
    (lambda: httpx.Response(500), "(500)"),
])
def test_une_panne_de_clerk_n_est_jamais_une_reussite(capsys, sans_attente, panne, dit):
    clerk = FauxClerk(COMPTES)
    clerk.pannes = [panne()]
    assert clerk.lancer("--appliquer") == 2
    sortie = capsys.readouterr()
    assert dit in sortie.err and not sortie.out and "https://" not in sortie.err


def test_clerk_injoignable(capsys):
    def coupe(requete):
        raise httpx.ConnectError("pas de réseau vers user_1", request=requete)

    assert deconnecter.main(["--appliquer"], transport=httpx.MockTransport(coupe)) == 2
    assert "ConnectError" in (erreur := capsys.readouterr().err) and "user_1" not in erreur


# ── Le document ───────────────────────────────────────────────────────────────────────────────────────────────────

def _bloc(repere: str) -> str:
    """Le bloc de commandes du plan qui contient ce repère."""
    [bloc] = [b for b in re.findall(r"^```bash\n(.*?)^```", PLAN, re.M | re.S) if repere in b]
    return bloc


def _bash(script: str, dossier: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", script], cwd=dossier, env={**os.environ, **env}, capture_output=True, text=True,
                          timeout=120)


def test_les_renvois_menent_quelque_part():
    """« § 4.1 » du plan, « `DEPLOYMENT.md` § 12.2 » depuis le plan, « `INCIDENTS.md` § 2.1 » depuis les autres."""
    def titres(nom: str) -> set[str]:
        return set(re.findall(r"^#{2,3} (\d+(?:\.\d+)?)\.? ", (DOCS / nom).read_text(encoding="utf-8"), re.M))

    renvois = {("INCIDENTS.md", n) for n in re.findall(r"(?<!\.md` )(?<!CEPD )§ (\d+(?:\.\d+)?)", PLAN)}
    renvois |= set(re.findall(r"`(DEPLOYMENT\.md|BACKUP_RECOVERY\.md)` § (\d+(?:\.\d+)?)", PLAN))
    for nom in ("DEPLOYMENT.md", "BACKUP_RECOVERY.md", "ARCHITECTURE_V2.md"):
        renvois |= {("INCIDENTS.md", n) for n in
                    re.findall(r"INCIDENTS\.md` § (\d+(?:\.\d+)?)", (DOCS / nom).read_text(encoding="utf-8"))}
    assert len(renvois) > 20
    assert not {(nom, n) for nom, n in renvois if n not in titres(nom)}


def test_les_commandes_du_serveur_se_lancent_comme_pour_une_restauration():
    """`V` et `S` : les mêmes que dans BACKUP_RECOVERY.md § 3.0, essayées avec elle."""
    def terminal(texte: str) -> str:
        return re.search(r"^V=\S+\nS\(\) \{.*?\}$", texte, re.M | re.S).group()

    assert terminal(PLAN) == terminal((DOCS / "BACKUP_RECOVERY.md").read_text(encoding="utf-8"))


def test_chaque_secret_dit_comment_le_changer():
    secrets = {nom for nom in Settings.model_fields
               if nom in ("DATABASE_URL", "REDIS_URL") or nom.endswith(("_KEY", "_SECRET", "_PASSWORD", "_TOKEN", "_DSN", "_CLE"))}
    secrets -= {"AWS_SECRET_ACCESS_KEY"}             # jamais posée en V1 (DEPLOYMENT.md § 6)
    tableau = PLAN.split("## 7. ")[1].split("## 8. ")[0]
    assert len(secrets) >= 11 and not {nom for nom in secrets if f"`{nom}`" not in tableau}


def test_le_message_aux_clients_suit_les_regles_de_redaction_du_produit():
    message = "\n".join(re.findall(r"^>(.*)$", PLAN, re.M)).lower()
    assert "votre interlocuteur" in message
    assert not [mot for mot in ("!", "manquant", "incomplet", "absent", "autres entreprises", "—", "'") if mot in message]


def test_les_deux_outils_par_les_commandes_du_plan(deux_entreprises, tmp_path):
    """Lancés comme écrit, dans un autre processus. Ici, `S` garde l'utilisateur et les variables du test, et `journalctl`
    rend un fichier."""
    (tmp_path / "journal").write_text(ligne(f"/api/projects/{AO}", ORG_B, BASILE) + ligne("/api/health"), encoding="utf-8")
    banc = (f"V={Path(sys.executable).parent}; S() {{ (cd {BACKEND} && \"$@\"); }}\n"
            f"journalctl() {{ [ \"$1 $2\" = '-u synorix-api' ] && cat {tmp_path}/journal; }}\n")
    fait = _bash(banc + _bloc("acces_croises.py"), tmp_path, SYNORIX_JOURNAL_EFFACEMENTS=str(tmp_path / "effacements"))
    assert fait.returncode == 1, fait.stderr
    assert f"entreprise {ORG_A} : GET /api/projects/{AO}" in fait.stdout and "Requêtes lues : 2." in fait.stdout

    commandes = _bloc("deconnecter.py")
    assert re.findall(r"^S \$V/python scripts/deconnecter\.py *(--appliquer)? *#", commandes, re.M) == ["", "--appliquer"]
    aide = _bash(banc + "S $V/python scripts/deconnecter.py --help", tmp_path)     # sans argument, elle appellerait Clerk
    assert aide.returncode == 0 and "simulation" in aide.stdout


def test_les_preuves_prises_avant_l_arret(tmp_path):
    """Le bloc du § 3.1, dossier de `deploy` mis à part. Un programme effacé du disque après son lancement est retrouvé."""
    programme = tmp_path / "intrus"
    shutil.copy(shutil.which("sleep"), programme)
    empreinte = hashlib.sha256(programme.read_bytes()).hexdigest()
    intrus = subprocess.Popen([str(programme), "60"])
    programme.unlink()
    try:
        fait = _bash("chown() { :; }\n" + _bloc("ps auxwwf").replace("/home/deploy", str(tmp_path)), tmp_path)
    finally:
        intrus.kill()
        intrus.wait()
    affichee, archive = fait.stdout.split()
    assert hashlib.sha256(Path(archive).read_bytes()).hexdigest() == affichee
    assert Path(archive).stat().st_mode & 0o077 == 0
    with tarfile.open(archive) as contenu:
        noms = {Path(nom).name for nom in contenu.getnames()}
        assert {"processus.txt", "connexions.txt", "entrees.txt", "programmes.txt", "temporaires.txt", "journal.txt",
                "shm"} <= noms
        [pris] = [m for m in contenu.getmembers() if m.name.endswith(f"/programme-{intrus.pid}")]
        assert hashlib.sha256(contenu.extractfile(pris).read()).hexdigest() == empreinte
        [processus] = [m for m in contenu.getmembers() if m.name.endswith("/processus.txt")]
        assert str(programme) in contenu.extractfile(processus).read().decode()


def test_la_copie_du_disque_prend_tout_sauf_les_pieces_des_clients(tmp_path):
    disque = tmp_path / "disque"
    gardes = ("etc/synorix/synorix.env", "var/log/journal/m/system.journal", "tmp/outil", "srv/synorix/backend/main.py")
    ecartes = ("srv/synorix/backend/uploads/projects/p/piece.pdf", "srv/synorix/backend/venv/bin/python",
               "srv/synorix/backend/cache/apercus/1.png")
    for nom in gardes + ecartes:
        (disque / nom).parent.mkdir(parents=True, exist_ok=True)
        (disque / nom).write_text(nom)
    commande = _bloc("/mnt/sda1").replace("/mnt/sda1", str(disque))
    fait = _bash(f'ssh() {{ [ "$3" = root@ADRESSE_IP ] && bash -c "$4"; }}\n{commande}', tmp_path)     # `ssh -o … root@… "…"`
    assert fait.returncode == 0, fait.stderr
    with tarfile.open(tmp_path / "serveur-pris.tgz") as contenu:
        fichiers = {m.name.removeprefix("./") for m in contenu.getmembers() if m.isfile()}
    assert fichiers == set(gardes)


PG_URL = os.environ.get("SYNORIX_TEST_PG_URL", "")


@pytest.mark.skipif(not (PG_URL and shutil.which("psql")), reason="SYNORIX_TEST_PG_URL non définie, ou psql absent")
def test_les_requetes_du_plan_sur_postgresql(tmp_path):
    """Les tables naissent des modèles, dans un schéma à part de la base jetable ; `psql` y passe les requêtes écrites."""
    schema, u = "essai_incidents", make_url(PG_URL)
    options = f"-c search_path={schema},public"
    admin = create_engine(PG_URL, isolation_level="AUTOCOMMIT")
    moteur = create_engine(PG_URL, connect_args={"options": options})
    env = {"PGHOST": u.host or u.query.get("host"), "PGPORT": u.port or u.query.get("port"), "PGUSER": u.username,
           "PGPASSWORD": u.password, "PGOPTIONS": options, "PSQL_PAGER": "cat"}
    env = {nom: str(valeur) for nom, valeur in env.items() if valeur}
    banc = f'set -o pipefail; sudo() {{ shift 3; shift; psql -v ON_ERROR_STOP=1 -At -F "|" {u.database} "$@"; }}\n'

    def lancer(repere: str, *remplacements: tuple[str, str]) -> list[str]:
        commande = _bloc(repere)
        assert commande.startswith("sudo -u postgres psql synorix ")
        for avant, apres in remplacements:
            assert avant in commande
            commande = commande.replace(avant, apres)
        fait = _bash(banc + commande, tmp_path, **env)
        assert fait.returncode == 0, fait.stderr
        return fait.stdout.splitlines()

    with admin.connect() as c:
        c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        c.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        Base.metadata.create_all(moteur)
        with Session(moteur) as db:
            _deux_entreprises(db)
            db.get(Document, COFFRE).file_url = f"/uploads/organizations/{ORG_A}/vault/{FICHIER}-Kbis.pdf"
            db.get(ProjectDocument, PIECE).file_url = f"/uploads/projects/{AO}/completed/{AVIS}_dc1.pdf"
            db.add(User(id=_id(1), email="alain@a.invalid", name="Alain", organization_id=ORG_A))
            db.commit()

        fichier = "-v fichier=IDENTIFIANT"
        assert lancer("AS fichier", (fichier, f"-v fichier={FICHIER}")) == [f"{ORG_A}|x.pdf"]
        assert lancer("AS fichier", (fichier, f"-v fichier={AVIS}")) == [f"{ORG_A}|y.pdf"]
        assert lancer("AS fichier", (fichier, f"-v fichier={_id(2)}")) == []

        [a, b] = lancer("AS adresses", ("'IDENTIFIANT', 'IDENTIFIANT'", f"'{ORG_A}', '{ORG_B}'"))
        assert a.startswith(f"{ORG_A}|Maçonnerie Dupont|2|1|1|1|") and {"anne@a.invalid", "alain@a.invalid"} == set(
            a.rsplit("|", 1)[1].split(", "))
        assert b == f"{ORG_B}|Peinture Benali|1|0|0|0|basile@b.invalid"
        toutes = lancer("AS adresses", (" WHERE o.id IN ('IDENTIFIANT', 'IDENTIFIANT')\n", ""))     # serveur pris
        assert toutes == [a, b]

        monde = Session(moteur)
        try:                                         # les propriétaires, lus par le vrai moteur
            assert acces_croises.proprietaires(monde, {AO, EXIGENCE, AVIS, ORG_B, _id(9)}) == {
                AO: ORG_A, EXIGENCE: ORG_A, AVIS: acces_croises.PUBLIC, ORG_B: ORG_B}
        finally:
            monde.close()
    finally:
        moteur.dispose()
        with admin.connect() as c:
            c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin.dispose()
