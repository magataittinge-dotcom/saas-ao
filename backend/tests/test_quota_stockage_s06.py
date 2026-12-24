"""S-06 (audit de sécurité, P1) — quota de stockage par entreprise et garde du disque, vérifiés AVANT d'écrire.

- toute route qui range un fichier du client passe par la garde (liste fermée, lue dans le code des routes) ;
- au-dessus du quota → 413, disque presque plein → 507, aucun fichier écrit, sur les huit dépôts ;
- offre gratuite : quota plus petit (QUOTA_STOCKAGE_GRATUIT_GO) ;
- supprimer rend la place tout de suite, sans qu'on puisse remplir le serveur en recommençant ;
- une archive est mesurée à ce qu'elle va écrire, pas à sa taille compressée ;
- le refus dit vrai : ce qui fait de la place, et ce qu'une offre change.
Valeurs inventées, aucun appel extérieur."""
import inspect
import io
import re
import shutil
import zipfile
from datetime import datetime

import pytest
from PIL import Image

import routers.projects as projects_mod
from models.checklist_item import ChecklistItem
from models.document import Document
from models.organization import Organization
from models.project import Project, ProjectDocument
from services import depot_extraction, stockage
from services.stockage import _espace_disque as espace_reel        # avant que conftest.py ne pose un disque d'essai
from tests.test_depots_plafonnes import _xlsx

GO = 1024 ** 3
PDF = b"%PDF-1.4\n" + b"x" * 2048


@pytest.fixture
def projet(db_session, test_org, tmp_path, monkeypatch):
    import routers.candidature as candidature
    import routers.export as export
    import services.file_storage as fs
    for module in (projects_mod, fs, candidature, export):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(depot_extraction, "lancer", lambda *a: None)        # aucune lecture par le modèle
    db_session.add(Project(id="p-sto", organization_id=test_org.id, name="DCE"))
    db_session.commit()
    return "p-sto"


def _deposer(client, pid="p-sto"):
    return client.post(f"/api/projects/{pid}/documents", files={"file": ("RC.pdf", PDF, "application/pdf")})


def _deja(db, org_id, octets, pid="p-ancien", supprime=False):
    """Un AO déjà déposé, dont les pièces pèsent `octets` (à la corbeille si `supprime`)."""
    db.add(Project(id=pid, organization_id=org_id, name="Ancien", deleted_at=datetime(2026, 12, 1) if supprime else None))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="ancien.pdf", file_size=octets))
    db.commit()


def _fichiers(racine):
    return [p for p in racine.rglob("*") if p.is_file()]


def test_sous_le_quota_le_depot_passe(client, db_session, test_org, projet):
    db_session.get(Organization, test_org.id).plan = "pro"
    _deja(db_session, test_org.id, 19 * GO)
    assert _deposer(client).status_code == 200


def test_au_dessus_du_quota_413_sans_ecriture(client, db_session, test_org, projet, tmp_path):
    db_session.get(Organization, test_org.id).plan = "pro"
    _deja(db_session, test_org.id, 20 * GO)
    r = _deposer(client)
    assert r.status_code == 413 and "vous occupez déjà 20 Go sur 20 Go" in r.json()["detail"]
    assert _fichiers(tmp_path) == []
    assert db_session.query(ProjectDocument).filter(ProjectDocument.project_id == "p-sto").count() == 0


def test_offre_gratuite_quota_plus_petit_et_reglable(client, db_session, test_org, projet, monkeypatch):
    _deja(db_session, test_org.id, 5 * GO)                 # offre gratuite : 5 Go par défaut
    assert _deposer(client).status_code == 413
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", "6")
    assert _deposer(client).status_code == 200
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", "0")    # 0 = pas de quota
    assert _deposer(client).status_code == 200


def test_le_quota_est_celui_de_l_organisation(client, db_session, test_org, projet):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.commit()
    _deja(db_session, "org-voisine", 50 * GO)
    assert _deposer(client).status_code == 200


# ── Tous les dépôts passent par la garde ─────────────────────────────────────

def _coffre_depuis_ao(client, db, racine):
    (racine / "projects/p-sto/dce").mkdir(parents=True)
    (racine / "projects/p-sto/dce/kbis.pdf").write_bytes(PDF)
    db.add(ProjectDocument(id="pd-kbis", project_id="p-sto", type="autre", file_name="kbis.pdf", file_size=len(PDF),
                           file_url="/uploads/projects/p-sto/dce/kbis.pdf"))
    db.commit()
    return client.post("/api/documents/from-project-doc", json={"project_doc_id": "pd-kbis"})


def _image():
    flux = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(flux, "PNG")
    return flux.getvalue()


def _formulaire(client, db, racine):
    db.add(ChecklistItem(id="l-dc1", project_id="p-sto", document_type_required="dc1_template",
                         source_kind="dce_template", status="manquant"))
    db.commit()
    return client.post("/api/projects/p-sto/checklist/l-dc1/upload-completed",
                       files={"file": ("DC1.pdf", PDF, "application/pdf")})


DEPOTS = {
    "dossier d'un AO": lambda client, db, racine: _deposer(client),
    "coffre-fort": lambda client, db, racine: client.post(
        "/api/documents", files={"file": ("kbis.pdf", PDF, "application/pdf")}, data={"type": "kbis"}),
    "pièce d'un AO gardée au coffre": _coffre_depuis_ao,
    "Mon entreprise": lambda client, db, racine: client.post(
        "/api/entreprise/depots/kbis", files={"fichiers": ("extrait.pdf", PDF, "application/pdf")}),
    "formulaire rempli": _formulaire,
    "tableau des prix rempli": lambda client, db, racine: client.post(
        "/api/projects/p-sto/dpgf-upload", files={"file": ("prix.xlsx", _xlsx(), "application/octet-stream")}),
    "logo de l'entreprise": lambda client, db, racine: client.post(
        "/api/organizations/me/logo", files={"file": ("logo.png", _image(), "image/png")}),
    "logo d'une fiche": lambda client, db, racine: client.post(
        "/api/entreprise/fiches/moyens/logo", files={"file": ("logo.png", _image(), "image/png")}),
}


@pytest.mark.parametrize("cause", ["quota", "disque"])
@pytest.mark.parametrize("depot", DEPOTS)
def test_refuse_sans_rien_ecrire(client, db_session, test_org, projet, tmp_path, monkeypatch, depot, cause):
    if cause == "disque":
        monkeypatch.setattr(stockage, "_espace_disque", lambda chemin: (100 * GO, 14 * GO))
    else:
        _deja(db_session, test_org.id, 5 * GO)
    documents = db_session.query(Document).count()

    r = DEPOTS[depot](client, db_session, tmp_path)

    assert r.status_code == {"quota": 413, "disque": 507}[cause], r.text
    if cause == "disque":
        assert r.json()["detail"] == stockage.MSG_DISQUE
    else:
        assert r.json()["detail"].startswith("Ce dépôt ne tient pas dans votre espace de stockage")
    assert [f.name for f in _fichiers(tmp_path) if f.name != "kbis.pdf"] == []       # kbis.pdf : la pièce déjà là
    assert db_session.query(Document).count() == documents
    assert db_session.query(ProjectDocument).filter(ProjectDocument.is_user_completed.is_(True)).count() == 0


@pytest.mark.parametrize("depot", DEPOTS)
def test_accepte_quand_la_place_est_la(client, db_session, test_org, projet, tmp_path, depot):
    """Le même envoi passe sans quota atteint ni disque plein : le refus ci-dessus vient bien de la garde."""
    r = DEPOTS[depot](client, db_session, tmp_path)
    assert r.status_code == 200, r.text
    assert [f for f in _fichiers(tmp_path) if f.name != "kbis.pdf"]


def test_garder_une_piece_au_coffre_compte_sa_copie(client, db_session, test_org, projet, tmp_path, monkeypatch):
    """La requête ne pèse rien, la copie double la place prise : c'est elle qui est mesurée."""
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(3000 / GO))
    assert _coffre_depuis_ao(client, db_session, tmp_path).status_code == 413       # 2 057 déjà là + 2 057 > 3 000


# Ces deux routes lisent le fichier reçu et ne le gardent pas.
SANS_RANGEMENT = {"/api/memoire-config/import", "/api/entreprise/style"}
_ECRITURES = re.compile(r"\.upload_stream\(|\.enregistrer_sous\(|\.upload\(|_handle_zip_upload\(|_from_stream\(|open\([^)]*\"wb\"")


def _routes():
    from main import app
    from fastapi.routing import iter_route_contexts
    for contexte in iter_route_contexts(app.routes):
        if getattr(contexte, "endpoint", None) is not None:
            yield contexte.path, inspect.unwrap(contexte.endpoint)


def _corps(fonction) -> str:
    """La source d'une route ; les deux dépôts d'un formulaire rempli ont le même corps."""
    from routers.candidature import _recevoir_rempli
    source = inspect.getsource(fonction)
    return source + inspect.getsource(_recevoir_rempli) if "_recevoir_rempli(" in source else source


def test_toute_route_qui_range_un_fichier_passe_par_la_garde():
    gardees = set()
    for chemin, fonction in _routes():
        source = _corps(fonction)
        recoit = any("UploadFile" in str(p.annotation) for p in inspect.signature(fonction).parameters.values())
        ecriture = _ECRITURES.search(source)
        if not recoit and not ecriture:
            continue
        if chemin in SANS_RANGEMENT:
            assert not ecriture, f"{chemin} range maintenant un fichier : la garde du stockage y est due"
            continue
        garde = source.find("stockage.verifier_avant_depot(")
        assert ecriture and 0 <= garde < ecriture.start(), f"{chemin} range un fichier sans passer d'abord par la garde"
        gardees.add(chemin)
    assert gardees == {
        "/api/projects/{project_id}/documents", "/api/documents", "/api/documents/from-project-doc",
        "/api/entreprise/depots/{case_id}", "/api/projects/{project_id}/checklist/{item_id}/upload-completed",
        "/api/projects/{project_id}/dpgf-upload", "/api/organizations/me/logo", "/api/entreprise/fiches/{rubrique}/logo"}


# ── Supprimer rend la place ──────────────────────────────────────────────────

def test_supprimer_un_ao_rend_sa_place_tout_de_suite(client, db_session, test_org, projet):
    """Le refus conseille de supprimer d'anciens AO : le dépôt suivant doit passer, pas trente jours plus tard."""
    _deja(db_session, test_org.id, 5 * GO)
    assert _deposer(client).status_code == 413
    assert client.delete("/api/projects/p-ancien").status_code == 204
    assert _deposer(client).status_code == 200


def test_supprimer_un_document_du_coffre_rend_sa_place(client, db_session, test_org, projet, tmp_path, monkeypatch):
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(5000 / GO))
    ident = _coffre(db_session, test_org.id, tmp_path, 4000)
    assert _deposer(client).status_code == 413
    assert client.delete(f"/api/documents/{ident}").status_code == 204
    assert _deposer(client).status_code == 200


def test_deposer_supprimer_recommencer_ne_remplit_pas_le_serveur(client, db_session, test_org, projet):
    """Ce qui est supprimé reste sur le disque jusqu'à la purge : le tout s'arrête à deux fois le quota."""
    _deja(db_session, test_org.id, 7 * GO, pid="p-corbeille", supprime=True)
    _deja(db_session, test_org.id, 2 * GO, pid="p-garde")
    assert _deposer(client).status_code == 200              # 2 gardés + 7 supprimés < 10
    _deja(db_session, test_org.id, 1 * GO, pid="p-corbeille-2", supprime=True)
    r = _deposer(client)
    assert r.status_code == 413 and r.json()["detail"] == stockage.message_corbeille()


def test_la_corbeille_d_une_autre_entreprise_ne_compte_pas(client, db_session, test_org, projet):
    db_session.add(Organization(id="org-voisine-3", name="Voisine"))
    db_session.commit()
    _deja(db_session, "org-voisine-3", 50 * GO, supprime=True)
    assert stockage.occupation(db_session, test_org.id) == (0, 0)
    assert stockage.occupation(db_session, "org-voisine-3") == (0, 50 * GO)


# ── Ce que dit le refus ──────────────────────────────────────────────────────

def test_le_refus_dit_vrai_selon_l_offre(monkeypatch):
    gratuit, abonne = stockage.message_quota("free", int(4.8 * GO)), stockage.message_quota("business", 20 * GO)
    assert "4,8 Go sur 5 Go" in gratuit and "choisissez une offre : votre espace passe à 20 Go" in gratuit
    assert "20 Go sur 20 Go" in abonne and "support@synorix.tech" in abonne
    assert "choisissez une offre" not in abonne             # les trois offres donnent la même place
    monkeypatch.setenv("QUOTA_STOCKAGE_GO", "5")            # une offre n'y changerait rien : elle n'est pas proposée
    assert "choisissez une offre" not in stockage.message_quota("free", 5 * GO)
    monkeypatch.setenv("SYNORIX_PURGE_AO_JOURS", "12")
    assert "12 jours après chaque suppression" in stockage.message_corbeille()


def test_messages_sans_mot_interdit():
    for msg in (stockage.message_quota("free", GO), stockage.message_quota("pro", GO), stockage.message_corbeille(),
                stockage.MSG_DISQUE):
        assert not any(m in msg.lower() for m in ("manquant", "incomplet", "absent", "!"))


def test_tailles_lisibles():
    assert [stockage._lisible(o) for o in (0, 300 * 1024 ** 2, int(1.5 * GO), 20 * GO)] == ["0 Mo", "300 Mo", "1,5 Go", "20 Go"]


# ── Le disque ────────────────────────────────────────────────────────────────

def test_l_envoi_compte_dans_l_espace_libre(db_session, test_org, projet, monkeypatch):
    """16 Go libres sur 100, seuil à 15 % : un envoi de 2 Go passerait dessous, un envoi de 500 Mo non."""
    monkeypatch.setattr(stockage, "_espace_disque", lambda chemin: (100 * GO, 16 * GO))
    stockage.verifier_avant_depot(db_session, test_org.id, octets=GO // 2)
    with pytest.raises(Exception) as refus:
        stockage.verifier_avant_depot(db_session, test_org.id, octets=2 * GO)
    assert refus.value.status_code == 507
    monkeypatch.setenv("DISQUE_LIBRE_MIN_POURCENT", "0")        # garde coupée
    stockage.verifier_avant_depot(db_session, test_org.id, octets=2 * GO)


def test_le_disque_lu_est_celui_des_depots(tmp_path):
    total, libre = espace_reel(tmp_path)
    assert total == shutil.disk_usage(tmp_path).total and 0 < libre <= total


# ── Une archive est mesurée à ce qu'elle écrit ───────────────────────────────

def _zip(**membres):
    flux = io.BytesIO()
    with zipfile.ZipFile(flux, "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in membres.items():
            z.writestr(nom.replace("__", "."), contenu)
    return flux.getvalue()


def _deposer_zip(client, contenu):
    return client.post("/api/projects/p-sto/documents", files={"file": ("dce.zip", contenu, "application/zip")})


GROS_PDF = b"%PDF-1.4\n" + b"a" * 200_000          # se compresse à quelques centaines d'octets


@pytest.mark.parametrize("imbriquee", [False, True])
@pytest.mark.parametrize("cause", ["quota", "disque"])
def test_archive_refusee_sur_sa_taille_ouverte(client, db_session, test_org, projet, tmp_path, monkeypatch, cause, imbriquee):
    if cause == "quota":
        monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(100_000 / GO))
    else:
        monkeypatch.setattr(stockage, "_espace_disque", lambda chemin: (1_000_000, 250_000))     # seuil : 150 000
    dedans = _zip(CCTP__pdf=GROS_PDF)
    contenu = _zip(RC__pdf=PDF, Lot1__zip=dedans) if imbriquee else _zip(RC__pdf=PDF, CCTP__pdf=GROS_PDF)
    assert len(contenu) < 5000                              # la taille annoncée de la requête passerait

    r = _deposer_zip(client, contenu)

    assert r.status_code == {"quota": 413, "disque": 507}[cause], r.text
    assert _fichiers(tmp_path) == []
    db_session.expire_all()
    assert db_session.query(ProjectDocument).count() == 0
    ao = db_session.get(Project, "p-sto")
    assert (ao.processing_status, ao.processing_detail) == ("error", r.json()["detail"])


def test_les_archives_imbriquees_s_additionnent(client, db_session, test_org, projet, tmp_path, monkeypatch):
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(100_000 / GO))
    lot = b"%PDF-1.4\n" + b"a" * 60_000
    r = _deposer_zip(client, _zip(Lot1__zip=_zip(CCTP1__pdf=lot), Lot2__zip=_zip(CCTP2__pdf=lot)))
    assert r.status_code == 413, r.text
    assert _fichiers(tmp_path) == [] and db_session.query(ProjectDocument).count() == 0       # le premier lot non plus


def test_ce_qu_une_archive_n_ecrit_pas_ne_compte_pas(client, db_session, test_org, projet, monkeypatch):
    """Un plan DWG de 200 Ko n'est pas gardé : le dossier passe, dans un espace de 100 Ko."""
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(100_000 / GO))
    r = _deposer_zip(client, _zip(RC__pdf=PDF, Plan__dwg=b"a" * 200_000))
    assert r.status_code == 200, r.text
    assert [d["file_name"] for d in r.json()["documents"]] == ["RC.pdf"]


def test_une_extraction_interrompue_ne_laisse_rien(client, db_session, test_org, projet, tmp_path, monkeypatch):
    """La base refuse les lignes après l'écriture des fichiers : ils ne restent pas orphelins sur le disque."""
    monkeypatch.setattr(projects_mod, "assign_document_lots", lambda *a: 1 / 0)
    r = _deposer_zip(client, _zip(RC__pdf=PDF, CCTP__pdf=PDF))
    assert r.status_code == 500
    assert _fichiers(tmp_path) == []


# ── Restes (CORRECTIFS-SECURITE § 7) : le coffre-fort et les dépôts de Mon entreprise comptent dans le quota ──────
def _coffre(db, org_id, racine, octets, nom="kbis-ancien.pdf"):
    """Un document du coffre (ou d'un dépôt de Mon entreprise, rangé au coffre) déjà sur le disque, sans taille en base."""
    (racine / "coffre").mkdir(exist_ok=True)
    (racine / "coffre" / nom).write_bytes(b"x" * octets)
    doc = Document(organization_id=org_id, type="kbis", file_url=f"/uploads/coffre/{nom}", file_name=nom)
    db.add(doc)
    db.commit()
    return doc.id


def test_le_coffre_fort_compte_dans_le_quota(client, db_session, test_org, projet, tmp_path, monkeypatch):
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(3000 / GO))     # ≈ 3 000 octets
    _coffre(db_session, test_org.id, tmp_path, 1500)
    assert stockage.occupation(db_session, test_org.id) == (1500, 0)
    assert _deposer(client).status_code == 413                           # 1 500 + ~2 300 > 3 000


def test_un_fichier_disparu_ou_hors_des_depots_compte_zero(db_session, test_org, projet, tmp_path, monkeypatch):
    import services.file_storage as fs
    monkeypatch.setattr(fs, "UPLOADS_ROOT", tmp_path / "uploads")
    (tmp_path / "ailleurs.pdf").write_bytes(PDF)
    db_session.add_all([
        Document(organization_id=test_org.id, type="kbis", file_url="/uploads/coffre/parti.pdf", file_name="p.pdf"),
        Document(organization_id=test_org.id, type="kbis", file_url="/uploads/../ailleurs.pdf", file_name="e"),
        Document(organization_id=test_org.id, type="kbis", file_url="https://ailleurs/x.pdf", file_name="x"),
    ])
    db_session.commit()
    assert stockage.occupation(db_session, test_org.id) == (0, 0)


def test_le_coffre_d_une_autre_organisation_ne_compte_pas(db_session, test_org, projet, tmp_path):
    db_session.add(Organization(id="org-voisine-2", name="Voisine"))
    db_session.commit()
    _coffre(db_session, "org-voisine-2", tmp_path, 4000)
    assert stockage.occupation(db_session, test_org.id) == (0, 0)
    assert stockage.occupation(db_session, "org-voisine-2") == (4000, 0)


def test_un_tableau_des_prix_remplace_ne_reste_pas_sur_le_disque(client, db_session, test_org, projet, tmp_path):
    prix = _xlsx()
    chemin = "dpgf-upload"
    for nom in ("prix-v1.xlsx", "prix-v2.xlsx"):
        depot = client.post(f"/api/projects/p-sto/{chemin}", files={"file": (nom, prix, "application/octet-stream")})
        assert depot.status_code == 200, depot.text
        chemin = f"checklist/{depot.json()['id']}/upload-completed"
    assert [f.name.endswith("prix-v2.xlsx") for f in _fichiers(tmp_path)] == [True]
    assert stockage.occupation(db_session, test_org.id) == (len(prix), 0)
