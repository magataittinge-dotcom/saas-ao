"""« Exporter mes données » (services/export_donnees.py) : tout ce qui est à l'entreprise, rien de ce qui est à une autre.

L'entreprise A reçoit une ligne dans CHAQUE table qui lui est liée (déduites des modèles, comme dans
test_suppression_compte_s02.py), des fichiers, un mémoire ; l'entreprise B aussi. L'archive de A est relue comme le
ferait un client : chaque ligne et chaque fichier de A s'y trouvent, aucun identifiant de B. Une table ou une colonne de
fichier ajoutée demain sans décision fait échouer ce test. Valeurs inventées, aucun appel extérieur."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tracemalloc
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from database import Base
from main import app
from models.audit_log import AuditLog
from models.document import Document
from models.memoire import MemoireTechnique
from models.notification import Notification
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.team_member import TeamMember
from models.user import User
from routers import users
from services import export_donnees, file_storage
from tests.test_suppression_compte_s02 import _peupler, moteur  # noqa: F401 (fixture : SQLite, et PostgreSQL si posé)

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    racine = tmp_path / "uploads"
    racine.mkdir()
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", racine)
    return racine


def _deposer(uploads, chemin: str, octets: bytes = b"%PDF-1.4 essai") -> str:
    fichier = uploads / chemin
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_bytes(octets)
    return f"/uploads/{chemin}"


def _lire(contenu, sessions=None) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(b"".join(export_donnees.archive(contenu, sessions))))


def _exporter(db, org_id) -> zipfile.ZipFile:
    return _lire(export_donnees.preparer(db, org_id))


def _donnees(archive: zipfile.ZipFile) -> dict[str, list[dict]]:
    return {n.removeprefix("Données/").removesuffix(".json"): json.loads(archive.read(n))
            for n in archive.namelist() if n.startswith("Données/")}


# ── Tout ce qui est à elle, rien d'une autre ─────────────────────────────────

def test_chaque_table_de_l_entreprise_part_et_aucune_ligne_d_une_autre(moteur, uploads):  # noqa: F811
    sessions = sessionmaker(bind=moteur)
    with sessions() as db:
        for lettre in "ab":
            db.add(Organization(id=f"org-export-{lettre}", name=f"Entreprise {lettre.upper()}"))
            db.flush()
            db.add(User(id=f"compte-export-{lettre}", email=f"{lettre}@example.invalid", name=lettre,
                        password_hash=f"HACHAGE-{lettre}", organization_id=f"org-export-{lettre}"))
            db.flush()
        a = _peupler(db, "org-export-a", "compte-export-a")
        b = _peupler(db, "org-export-b", "compte-export-b")
        contenu = export_donnees.preparer(db, "org-export-a")
    archive = _lire(contenu, sessions)
    donnees = _donnees(archive)

    attendues = set(a) - set(export_donnees.TABLES_INTERNES)
    assert len(attendues) >= 20
    for table in attendues:
        sujet = export_donnees.SUJETS[table][0]
        assert [str(ligne["id"]) for ligne in donnees[sujet]] == [str(a[table]["id"])], table
    assert set(donnees) == {export_donnees.SUJETS[t][0] for t in attendues}

    tout = b"".join(archive.read(n) for n in archive.namelist() if not n.endswith(".docx")).decode()
    for table, ligne in b.items():
        assert str(ligne["id"]) not in tout, f"une ligne de {table} d'une autre entreprise est dans l'archive"
    assert "HACHAGE" not in tout and "password_hash" not in tout


def test_toute_table_liee_a_une_entreprise_a_ete_decidee():
    import models  # noqa: F401
    liees = {"organizations"}
    for table in Base.metadata.sorted_tables:
        if "organization_id" in table.c or any(fk.column.table.name in liees for fk in table.foreign_keys):
            liees.add(table.name)
    decidees = set(export_donnees.SUJETS) | set(export_donnees.TABLES_INTERNES)
    assert liees == decidees, "table nouvelle : la décrire dans SUJETS, ou dire dans TABLES_INTERNES pourquoi elle reste"
    noms = [nom for nom, _ in export_donnees.SUJETS.values()]
    assert len(set(noms)) == len(noms)


def test_toute_colonne_de_fichier_ou_de_secret_a_ete_decidee():
    connues = set(export_donnees.COLONNES_FICHIERS) | set(export_donnees.COLONNES_ECARTEES)
    for table in Base.metadata.sorted_tables:
        if table.name not in export_donnees.SUJETS:
            continue
        for colonne in table.c:
            if re.search(r"(_url|_path|_hash)$|password|secret|jeton|token", colonne.name):
                assert (table.name, colonne.name) in connues, f"{table.name}.{colonne.name}"
    for table, colonne in connues:
        assert colonne in Base.metadata.tables[table].c, "colonne disparue : la retirer de la liste"


# ── Les fichiers ─────────────────────────────────────────────────────────────

@pytest.fixture
def entreprise(db_session, test_user, uploads):
    """Une entreprise avec deux AO du même nom, dont un à la corbeille, et un fichier de chaque sorte."""
    org = db_session.get(Organization, test_user.organization_id)
    org.name = "Bâti & Fils"
    org.logo_url = _deposer(uploads, f"organizations/{org.id}/vault/1-ENTETE_2019_def.png", b"LOGO")
    ao = Project(id="ao-1", organization_id=org.id, name="Réfection : école J. Ferry / lot 3")
    jete = Project(id="ao-2", organization_id=org.id, name="Réfection : école J. Ferry / lot 3")
    jete.deleted_at = datetime(2026, 12, 1)
    db_session.add_all([ao, jete])
    db_session.flush()
    db_session.add_all([
        ProjectDocument(id="p-1", project_id="ao-1", type="cctp", file_name="CCTP.pdf",
                        file_url=_deposer(uploads, "projects/ao-1/dce/3-CCTP.pdf", b"CCTP recu"),
                        extracted_text="TEXTE LU DANS LA PIECE", pdf_preview_url="/uploads/projects/ao-1/dce/apercu.pdf"),
        ProjectDocument(id="p-2", project_id="ao-1", type="cctp", file_name="cctp.pdf",
                        file_url=_deposer(uploads, "projects/ao-1/dce/4-cctp.pdf", b"autre CCTP")),
        ProjectDocument(id="p-3", project_id="ao-1", type="autre", file_name="DC1 signé.pdf", is_user_completed=True,
                        file_url=_deposer(uploads, "ao-1/completed/5-DC1.pdf", b"DC1")),
        ProjectDocument(id="p-5", project_id="ao-1", type="dpgf_template", file_name="DPGF école.xlsx", is_user_completed=True,
                        file_url=_deposer(uploads, "projects/ao-1/completed/2-prix.xlsx", b"PRIX")),
        ProjectDocument(id="p-4", project_id="ao-2", type="rc", file_name="RC.pdf",
                        file_url=_deposer(uploads, "projects/ao-2/dce/6-RC.pdf", b"RC jete")),
        Document(id="d-1", organization_id=org.id, type="urssaf", file_name="URSSAF 2026.pdf",
                 file_url=_deposer(uploads, f"organizations/{org.id}/vault/7-URSSAF.pdf", b"URSSAF")),
        Document(id="d-2", organization_id=org.id, type="kbis", file_name="Kbis.pdf", deleted_at=datetime(2026, 12, 1),
                 file_url=_deposer(uploads, f"organizations/{org.id}/vault/8-Kbis.pdf", b"KBIS")),
        MemoireTechnique(id="m-1", project_id="ao-1", content_json={
            "preambule": "Nous connaissons ce site.", "partie_a": {"historique": "Depuis 1998."},
            "_etat_sections": {"partie_a.historique": "a_refaire"},
            "_generation_meta": {"models": {"partie_a": "MODELE-INTERNE"}}}),
    ])
    db_session.commit()
    os.utime(uploads / "projects/ao-1/dce/4-cctp.pdf", (0, 0))      # sans date : un ZIP ne remonte pas avant 1980
    return org


AO, JETE = "Appels d'offres/Réfection école J. Ferry lot 3", "Appels d'offres/Corbeille/Réfection école J. Ferry lot 3"
FICHIERS = {
    f"{AO}/Dossier reçu/CCTP.pdf": b"CCTP recu",
    f"{AO}/Dossier reçu/cctp (2).pdf": b"autre CCTP",
    f"{AO}/Pièces remplies/DC1 signé.pdf": b"DC1",
    f"{AO}/Pièces remplies/DPGF école.xlsx": b"PRIX",
    f"{JETE}/Dossier reçu/RC.pdf": b"RC jete",
    "Coffre-fort/URSSAF 2026.pdf": b"URSSAF",
    "Coffre-fort/Corbeille/Kbis.pdf": b"KBIS",
    "Entreprise/Logo.png": b"LOGO",
}


def test_chaque_fichier_est_joint_sous_un_nom_lisible_et_les_donnees_y_menent(db_session, entreprise):
    archive = _exporter(db_session, entreprise.id)
    assert archive.testzip() is None
    assert {n: archive.read(n) for n in FICHIERS} == FICHIERS
    assert set(archive.namelist()) - set(FICHIERS) == {
        f"{AO}/Mémoire technique.docx", "LISEZMOI.txt",
        *(f"Données/{n}.json" for n in ("entreprise", "comptes", "coffre-fort", "appels-d-offres", "pieces-des-dossiers",
                                        "memoires"))}
    donnees = _donnees(archive)
    pieces = {p["id"]: p for p in donnees["pieces-des-dossiers"]}
    assert archive.read(pieces["p-2"]["file_url"]) == b"autre CCTP"
    assert archive.read(pieces["p-5"]["file_url"]) == b"PRIX"
    assert archive.read(donnees["entreprise"][0]["logo_url"]) == b"LOGO"
    assert "TEXTE LU" not in json.dumps(donnees) and "pdf_preview_url" not in pieces["p-1"]


def test_le_memoire_part_en_word_et_en_donnees_sans_ce_qu_il_a_coute(db_session, entreprise):
    from docx import Document as Word
    archive = _exporter(db_session, entreprise.id)
    word = io.BytesIO(archive.read(f"{AO}/Mémoire technique.docx"))
    texte = "\n".join(p.text for p in Word(word).paragraphs)
    assert b"/compositeSynthetic<" in zipfile.ZipFile(word).read("docProps/custom.xml")       # la marque IA : services/marque_ia.py
    assert "Nous connaissons ce site." in texte and "Depuis 1998." in texte
    contenu = _donnees(archive)["memoires"][0]["content_json"]
    assert contenu == {"preambule": "Nous connaissons ce site.", "partie_a": {"historique": "Depuis 1998."},
                       "_etat_sections": {"partie_a.historique": "a_refaire"}}


def test_rien_de_ce_que_le_client_a_saisi_n_est_retire(db_session, entreprise):
    """Une clé en « _ » n'est pas forcément technique : `_all` porte les valeurs qu'il a corrigées pour tout le dossier."""
    saisies = {"_all": {"date_limite_remise": {"value": "2026-12-24T12:00", "source": "Corrigé à la main"}},
               "lot3": {"montant": {"value": None}}}
    db_session.get(Project, "ao-1").critical_fields = saisies
    db_session.commit()
    assert _donnees(_exporter(db_session, entreprise.id))["appels-d-offres"][0]["critical_fields"] == saisies


def test_les_lignes_partent_dans_l_ordre_et_toutes_au_dela_d_une_lecture(db_session, entreprise, monkeypatch):
    monkeypatch.setattr(export_donnees, "LIGNES_PAR_LECTURE", 3)
    for i in range(10):
        db_session.add(Notification(id=f"n-{9 - i}", organization_id=entreprise.id, type="deadline_j3", titre=f"T{i}",
                                    created_at=datetime(2026, 1, 1 + i)))
    db_session.commit()
    assert [n["titre"] for n in _donnees(_exporter(db_session, entreprise.id))["notifications"]] == [
        f"T{i}" for i in range(10)]


def test_le_word_de_l_archive_n_appelle_pas_le_service_des_cartes(db_session, entreprise, monkeypatch):
    import routers.memoire as rm

    def interdit(*a, **k):
        raise AssertionError("appel au service des cartes")
    monkeypatch.setattr(rm, "generate_location_map", interdit)
    assert f"{AO}/Mémoire technique.docx" in _exporter(db_session, entreprise.id).namelist()


@pytest.mark.parametrize("adresse", [
    "/uploads/projects/ao-voisin/dce/9-secret.pdf",
    "/uploads/organizations/voisine/vault/9-secret.pdf",
    "/uploads/projects/ao-1/../ao-voisin/dce/9-secret.pdf",
    "/uploads/ao-voisin/completed/9-secret.pdf",
    "/uploads/../secret-du-serveur.pdf",
    "/uploads/projects/ao-1/dce/lien.pdf",
    "/uploads/_journal/effacements.jsonl",
    "/etc/hostname",
    "https://ailleurs.example.invalid/x.pdf",
    "/uploads/projects/ao-1",
    "/uploads/\0",
])
def test_une_adresse_qui_sort_des_dossiers_de_l_entreprise_n_est_jamais_suivie(db_session, entreprise, uploads, adresse):
    for chemin in ("projects/ao-voisin/dce/9-secret.pdf", "organizations/voisine/vault/9-secret.pdf",
                   "ao-voisin/completed/9-secret.pdf", "../secret-du-serveur.pdf", "_journal/effacements.jsonl"):
        _deposer(uploads, chemin, b"SECRET D'UN AUTRE")
    (uploads / "projects/ao-1/dce/lien.pdf").symlink_to(uploads / "projects/ao-voisin/dce/9-secret.pdf")
    db_session.add(TeamMember(id="t-1", organization_id=entreprise.id, name="Chef", role="Chef", cv_url="/uploads/x"))
    db_session.commit()
    db_session.get(TeamMember, "t-1").cv_url = adresse
    if "\0" not in adresse:      # PostgreSQL et SQLite n'en stockent pas ; la fonction, elle, doit y résister
        db_session.commit()
        archive = _exporter(db_session, entreprise.id)
        assert not any(b"SECRET" in archive.read(n) for n in archive.namelist())
        assert _donnees(archive)["equipe"][0]["cv_url"] is None
        assert "equipe, t-1" in archive.read("LISEZMOI.txt").decode("utf-8-sig")
    db_session.rollback()
    assert export_donnees._sur_le_disque(adresse, entreprise.id, {"ao-1": ""}) is None


def test_un_fichier_illisible_est_nomme_et_l_archive_reste_entiere(db_session, entreprise, uploads, monkeypatch, caplog):
    contenu = export_donnees.preparer(db_session, entreprise.id)
    (uploads / "projects/ao-1/dce/3-CCTP.pdf").unlink()
    import routers.memoire as rm

    def panne(*a, **k):
        raise RuntimeError("Nom d'un client")
    monkeypatch.setattr(rm, "build_project_memoire_docx", panne)
    archive = _lire(contenu)
    assert archive.testzip() is None
    lisez_moi = archive.read("LISEZMOI.txt").decode("utf-8-sig")
    assert "n’a pas pu joindre (2)" in lisez_moi
    assert f"  - {AO}/Dossier reçu/CCTP.pdf\r\n" in lisez_moi and f"  - {AO}/Mémoire technique.docx\r\n" in lisez_moi
    assert archive.read("Coffre-fort/URSSAF 2026.pdf") == b"URSSAF"
    assert "client" not in caplog.text and "CCTP" not in caplog.text


def test_une_panne_de_la_base_coupe_le_telechargement(db_session, entreprise, monkeypatch):
    """Le navigateur annonce alors un échec, au lieu de garder une archive amputée qui aurait l'air complète."""
    def panne(*a, **k):
        raise RuntimeError("base arrêtée")
        yield
    contenu = export_donnees.preparer(db_session, entreprise.id)
    monkeypatch.setattr(export_donnees, "_lignes_json", panne)
    recu = []
    with pytest.raises(RuntimeError):
        recu.extend(export_donnees.archive(contenu))
    assert b"URSSAF" in b"".join(recu) and b"LISEZMOI" not in b"".join(recu)


@pytest.mark.parametrize("voulu, donne", [
    ("a/b\\c:d*e?f\"g<h>i|j", "a b c d e f g h i j"), ("  ..  ", "Sans titre"), ("", "Sans titre"), (None, "Sans titre"),
    ("CON", "_CON"), ("com1.backup", "_com1.backup"), ("Console", "Console"), ("x" * 200, "x" * 70),
    ("fin de phrase. ", "fin de phrase"), ("e\u0301cole", "\u00e9cole"), ("a\nb\tc", "a b c"),
])
def test_les_noms_conviennent_a_windows(voulu, donne):
    assert export_donnees._Noms().donner("D", voulu, ".pdf") == f"D/{donne}.pdf"


def test_deux_fichiers_ne_portent_jamais_le_meme_nom():
    noms = export_donnees._Noms()
    assert noms.donner("Appels d'offres", "Corbeille") == "Appels d'offres/Corbeille (2)"
    donnes = [noms.donner("D", n, ".pdf") for n in ("Plan", "plan", "Plan (2)", "PLAN", "Plan")]
    assert len({n.lower() for n in donnes}) == 5
    assert donnes[0] == "D/Plan.pdf"
    debut = time.perf_counter()
    for _ in range(20_000):
        noms.donner("D", "Plan", ".pdf")
    assert time.perf_counter() - debut < 2, "20 000 pièces du même nom ne doivent pas prendre des minutes"


def test_un_dossier_de_300_mo_ne_monte_pas_en_memoire(db_session, entreprise, uploads):
    with (uploads / "projects/ao-1/dce/3-CCTP.pdf").open("wb") as gros:
        gros.truncate(300 * 1024 * 1024)      # un fichier creux : rien sur le disque
    contenu = export_donnees.preparer(db_session, entreprise.id)
    contenu.memoires.clear()                  # le Word d'un mémoire a sa propre mémoire, la même à chaque export
    tracemalloc.start()
    total = sum(len(morceau) for morceau in export_donnees.archive(contenu))
    pic = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert total > 300 * 1024 * 1024 and pic < 12 * 1024 * 1024, pic


def test_une_piece_de_plus_de_2_go_est_annoncee_avant_d_etre_ecrite(db_session, entreprise, uploads, monkeypatch):
    """Au-delà de 2 Go, un ZIP change de format dès l'en-tête du fichier. Limite abaissée ici : mêmes règles."""
    _deposer(uploads, "projects/ao-1/dce/3-CCTP.pdf", b"x" * 200_000)
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 100_000)
    assert _exporter(db_session, entreprise.id).read(f"{AO}/Dossier reçu/CCTP.pdf") == b"x" * 200_000


@pytest.mark.skipif(not shutil.which("unzip"), reason="unzip absent")
def test_un_autre_logiciel_ouvre_l_archive(db_session, entreprise, tmp_path):
    (tmp_path / "a.zip").write_bytes(b"".join(export_donnees.archive(export_donnees.preparer(db_session, entreprise.id))))
    essai = subprocess.run(["unzip", "-t", str(tmp_path / "a.zip")], capture_output=True, text=True, timeout=60)
    assert essai.returncode == 0 and "No errors detected" in essai.stdout, essai.stdout + essai.stderr


# ── Demander, puis télécharger ───────────────────────────────────────────────

def _demander(client) -> dict:
    reponse = client.post("/api/users/me/export")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def test_l_administrateur_demande_puis_telecharge_sans_session(client, entreprise, db_session):
    demande = _demander(client)
    assert demande["fichiers"] == len(FICHIERS) + 1 and demande["octets"] == sum(map(len, FICHIERS.values()))
    reponse = TestClient(app).get(demande["url"])      # le navigateur n'y joint pas le jeton de session
    assert reponse.status_code == 200
    assert reponse.headers["content-type"] == "application/zip" and reponse.headers["cache-control"] == "no-store"
    assert re.match(r'attachment; filename="Synorix_Bati_Fils_\d{4}-\d\d-\d\d\.zip"', reponse.headers["content-disposition"])
    archive = zipfile.ZipFile(io.BytesIO(reponse.content))
    assert set(FICHIERS) < set(archive.namelist()) and "pas pu joindre" not in archive.read("LISEZMOI.txt").decode()

    # Le journal des actions dit qui, quand et combien, sans rien de ce qui est parti.
    [trace] = db_session.query(AuditLog).filter(AuditLog.action == "compte.export").all()
    assert (trace.user_id, trace.organization_id) == ("user-test-1", entreprise.id)
    assert trace.extra == {"fichiers": demande["fichiers"], "octets": demande["octets"]}


def test_un_membre_ne_peut_pas_l_exporter(client, entreprise, test_user):
    test_user.role = "member"
    reponse = client.post("/api/users/me/export")
    assert reponse.status_code == 403 and reponse.json()["detail"] == users.RESERVE_EXPORT


@pytest.mark.parametrize("offre, statut", [("free", None), ("pro", "canceled"), ("pro", "past_due")])
def test_un_compte_sans_abonnement_recupere_ses_donnees(client, entreprise, db_session, offre, statut):
    org = db_session.get(Organization, entreprise.id)
    org.plan, org.subscription_status = offre, statut
    db_session.commit()
    assert TestClient(app).get(_demander(client)["url"]).status_code == 200


def _alterer(url: str, **valeurs) -> str:
    parties = urlsplit(url)
    parametres = {cle: v[0] for cle, v in parse_qs(parties.query).items()} | valeurs
    return f"{parties.path}?{urlencode({c: v for c, v in parametres.items() if v is not None})}"


@pytest.mark.parametrize("valeurs", [
    {"org": "org-voisine"}, {"compte": "user-voisin"}, {"compte": "user-collegue"}, {"exp": "9999999999"}, {"sig": "0" * 64}, {"sig": "é" * 10},
    {"sig": None}, {"org": None}, {"exp": "demain"}, {"exp": "²"}, {"exp": None}, {"compte": ""},
], ids=str)
def test_une_adresse_modifiee_est_refusee(client, entreprise, db_session, valeurs):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.flush()
    db_session.add_all([User(id="user-voisin", email="v@example.invalid", name="V", organization_id="org-voisine"),
                        User(id="user-collegue", email="c@example.invalid", name="C", organization_id=entreprise.id)])
    db_session.commit()
    adresse = _alterer(_demander(client)["url"], **valeurs)
    lus = {cle: v[0] for cle, v in parse_qs(urlsplit(adresse).query).items()}
    assert not export_donnees.lien_valide(*(lus.get(cle) for cle in ("org", "compte", "exp", "sig"))), "la signature lie tout"
    reponse = client.get(adresse)
    assert reponse.status_code == 403 and "a expiré" in reponse.json()["detail"]


def test_l_adresse_ne_vaut_que_deux_minutes(client, entreprise, monkeypatch):
    url, vrai = _demander(client)["url"], time.time
    monkeypatch.setattr(export_donnees.time, "time", lambda: vrai() + 118)
    assert client.get(url).status_code == 200
    monkeypatch.setattr(export_donnees.time, "time", lambda: vrai() + 122)
    assert client.get(url).status_code == 403


@pytest.mark.parametrize("change", [{"role": "member"}, {"organization_id": "org-voisine"}, {"id": "parti"}], ids=str)
def test_l_adresse_ne_vaut_plus_rien_si_le_compte_n_est_plus_administrateur(client, entreprise, db_session, change):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.commit()
    url = _demander(client)["url"]
    db_session.query(User).filter(User.id == "user-test-1").update(change)
    db_session.commit()
    assert client.get(url).status_code == 403


def test_l_adresse_d_un_fichier_n_ouvre_pas_l_archive_et_inversement(client, entreprise):
    """Les deux signatures partagent la clé du serveur : l'une ne doit jamais passer pour l'autre."""
    url = _demander(client)["url"]
    q = {c: v[0] for c, v in parse_qs(urlsplit(url).query).items()}
    assert not file_storage.verify_file_signature("export-donnees", q["org"], int(q["exp"]), q["sig"])
    signee = {c: v[0] for c, v in parse_qs(urlsplit(file_storage.sign_file_path("export-donnees", org_id=q["org"])).query).items()}
    assert client.get(_alterer(url, exp=signee["exp"], sig=signee["sig"])).status_code == 403


def test_cinq_demandes_par_heure(client, entreprise):
    from services.rate_limit import limiter
    limiter.enabled = True
    limiter.reset()
    try:
        urls = [_demander(client)["url"] for _ in range(5)]
        assert client.post("/api/users/me/export").status_code == 429
        assert [client.get(u).status_code for u in (*urls, urls[0])] == [200] * 5 + [429]
    finally:
        limiter.enabled = False
        limiter.reset()


def test_l_entreprise_est_prevenue_dans_l_appli_et_par_e_mail(client, entreprise, db_session, monkeypatch):
    """Une session volée peut demander l'archive : chaque compte de l'entreprise l'apprend dans les deux minutes."""
    from services import file_emails, notifications
    envois = []
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notifications, "_send_email", lambda vers, titre, corps: envois.append((sorted(vers), titre, corps)))
    db_session.add_all([User(id="u-2", email="collegue@example.invalid", name="C", organization_id=entreprise.id,
                             role="member"), Organization(id="org-voisine", name="Voisine")])
    db_session.commit()
    client.get(_demander(client)["url"])
    [notification] = db_session.query(Notification).all()
    assert (notification.organization_id, notification.type) == (entreprise.id, "export_donnees")
    assert notification.corps.startswith("Test User a demandé une copie de toutes les données de votre entreprise le ")
    file_emails.passer(db_session)
    assert envois == [(["collegue@example.invalid", "test@example.com"], notification.titre,
                       f"{notification.corps}\nOuvrir : http://localhost:3000/settings")]


def test_le_telechargement_n_attend_pas_le_serveur_d_e_mails(client, entreprise, monkeypatch):
    from services import notifications
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notifications, "_send_email", lambda *_: pytest.fail("envoyé par la file, jamais pendant la demande"))
    assert client.get(_demander(client)["url"]).status_code == 200


# ── Par l'exploitant, pour un client qui n'entre plus dans son compte ────────

def _copier(*arguments) -> int:
    from scripts import exporter_donnees
    return exporter_donnees.main([str(a) for a in arguments])


def test_la_commande_ecrit_la_meme_archive_et_previent_l_entreprise(db_session, entreprise, tmp_path, capsys):
    cible = tmp_path / "donnees.zip"
    assert _copier(entreprise.id, cible) == 0
    assert cible.stat().st_mode & 0o777 == 0o600
    with zipfile.ZipFile(cible) as archive:
        assert {n: archive.read(n) for n in FICHIERS} == FICHIERS
    assert f"Fichiers et mémoires : {len(FICHIERS) + 1}. Introuvables : 0." in (dit := capsys.readouterr().out)
    assert "Bâti" not in dit
    [trace] = db_session.query(AuditLog).filter(AuditLog.action == "compte.export").all()
    assert (trace.user_id, trace.organization_id, trace.extra["par"]) == (None, entreprise.id, "exploitant")
    assert "Le support de Synorix a demandé une copie" in db_session.query(Notification).one().corps

    cible.write_bytes(b"autre fichier")
    assert _copier(entreprise.id, cible) == 2 and cible.read_bytes() == b"autre fichier"


def test_la_commande_dit_ce_qui_ne_va_pas(db_session, entreprise, uploads, tmp_path, capsys, monkeypatch):
    assert _copier("inconnue", tmp_path / "a.zip") == 2 and "aucune entreprise" in capsys.readouterr().err
    (uploads / "projects/ao-1/dce/3-CCTP.pdf").unlink()
    assert _copier(entreprise.id, tmp_path / "b.zip") == 1 and "Introuvables : 1." in capsys.readouterr().out

    def panne(*a, **k):
        raise RuntimeError("Nom d'un client")
        yield
    monkeypatch.setattr(export_donnees, "_lignes_json", panne)
    assert _copier(entreprise.id, tmp_path / "c.zip") == 2 and "client" not in capsys.readouterr().err
    assert sorted(f.name for f in tmp_path.glob("*.zip")) == ["b.zip"], "une archive amputée ne reste pas sur le disque"


def test_la_commande_de_la_doc_mot_pour_mot(db_session, entreprise, tmp_path):
    doc = (BACKEND.parent / "docs" / "BACKUP_RECOVERY.md").read_text(encoding="utf-8")
    [commande] = re.findall(r"^S \$V/python scripts/exporter_donnees\.py .*$", doc, re.M)
    commande = commande.replace("ENTREPRISE", entreprise.id).replace("/var/tmp/copie", str(tmp_path))
    fait = subprocess.run(["bash", "-c", f'V={Path(sys.executable).parent}; S() {{ (cd {BACKEND} && "$@"); }}\n{commande}'],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120)
    # Un autre processus : ses fichiers sont ceux du dépôt, pas ceux du test. L'archive le dit au lieu de se taire.
    assert fait.returncode == 1 and f"Introuvables : {len(FICHIERS)}." in fait.stdout, fait.stdout + fait.stderr
    with zipfile.ZipFile(tmp_path / "donnees.zip") as archive:
        assert _donnees(archive)["entreprise"][0]["name"] == "Bâti & Fils"
        assert "CCTP.pdf" in archive.read("LISEZMOI.txt").decode("utf-8-sig")
