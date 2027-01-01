"""Un dossier redéposé : ce qui n'a pas changé n'entre pas deux fois, ce qui a changé entre toujours, et le client choisit.

Avant, une archive dont une pièce portait un nom déjà pris perdait cette pièce sans un mot : le CCTP modifié par l'acheteur
n'était jamais lu, et le mémoire se rédigeait sur l'ancien. Déposée seule, la même pièce entrait en double.
Noms et contenus inventés, aucun appel extérieur."""
import io
import threading
import zipfile

import pytest

import routers.projects as projets
from database import engine
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.user import User
from services import file_storage, versions_pieces
from services.versions_pieces import Dossier, Piece
from tests.pdf_fabrique import pdf_texte
from tests.test_supprimer_une_piece_citee import (  # noqa: F401 — moteur et monde : fixtures, clés étrangères contrôlées
    AO, _exigence_dc1, _ligne, _piece, monde, moteur)

GO = 1024 ** 3
PID = "ao-redepose"
DOCS = f"/api/projects/{PID}/documents"
RC, CCTP, CCTP_MODIFIE, CCTP_LOT2 = (pdf_texte([t]) for t in (
    "Règlement de la consultation inventé", "CCTP inventé, isolation 120 mm", "CCTP inventé, isolation 160 mm",
    "CCTP du second lot, inventé"))


@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    monkeypatch.setattr(projets, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path)
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO"))
    db_session.commit()
    return tmp_path


def _zip(*membres):
    flux = io.BytesIO()
    with zipfile.ZipFile(flux, "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in membres:
            z.writestr(nom, contenu)
    return flux.getvalue()


def _archive(client, *membres, statut=200, nom="dce.zip"):
    r = client.post(DOCS, files={"file": (nom, _zip(*membres), "application/zip")})
    assert r.status_code == statut, r.text
    return r.json()


def _seule(client, nom, contenu, type_="autre"):
    r = client.post(DOCS, files={"file": (nom, contenu, "application/pdf")}, data={"type": type_})
    assert r.status_code == 200, r.text
    return r.json()


def _pieces(db):
    """Les pièces de l'AO par leur nom, une fois lues."""
    for fil in threading.enumerate():
        if fil.name.startswith("synorix-"):
            fil.join(20)
    db.expire_all()
    return {d.file_name: d for d in db.query(ProjectDocument).filter(ProjectDocument.project_id == PID)}


def _lots_trouves(db):
    db.expire_all()
    db.get(Project, PID).lots_detectes = [{"id": "lot1", "nom": "Lot 1", "confidence": 90, "sources": []}]
    db.commit()


def _contenu(racine, piece):
    return (racine / piece.file_url.removeprefix("/uploads/")).read_bytes()


def _sur_le_disque(racine):
    return sorted(p.name[37:] for p in racine.rglob("*") if p.is_file())


def _couples(db, reponse):
    """Les remplacements proposés, par les noms : (nouvelle, ancienne)."""
    noms = {d.id: nom for nom, d in _pieces(db).items()}
    return sorted((noms[r["nouvelle"]], noms[r["ancienne"]]) for r in reponse["remplacements"])


# ── L'archive ────────────────────────────────────────────────────────────────

def test_la_meme_archive_n_ajoute_rien_et_le_dit(client, db_session, ao):
    membres = [("DCE/RC.pdf", RC), ("DCE/CCTP.pdf", CCTP)]
    premiere = _archive(client, *membres)
    assert (premiere["extracted_count"], premiere["deja_presentes"], premiere["remplacements"]) == (2, [], [])
    avant = {n: d.id for n, d in _pieces(db_session).items()}
    _lots_trouves(db_session)

    seconde = _archive(client, *membres)
    assert seconde["documents"] == [] and seconde["deja_presentes"] == ["RC.pdf", "CCTP.pdf"] and seconde["remplacements"] == []
    assert {n: d.id for n, d in _pieces(db_session).items()} == avant
    assert _sur_le_disque(ao) == ["CCTP.pdf", "RC.pdf"]
    projet = db_session.get(Project, PID)
    assert projet.processing_status == "ready" and projet.lots_detectes     # rien n'a changé : les lots trouvés restent


def test_la_piece_modifiee_entre_et_la_question_est_posee(client, db_session, ao):
    _archive(client, ("RC.pdf", RC), ("CCTP.pdf", CCTP))
    r = _archive(client, ("RC.pdf", RC), ("CCTP.pdf", CCTP_MODIFIE))

    assert r["deja_presentes"] == ["RC.pdf"] and _couples(db_session, r) == [("CCTP (2).pdf", "CCTP.pdf")]
    pieces = _pieces(db_session)
    assert sorted(pieces) == ["CCTP (2).pdf", "CCTP.pdf", "RC.pdf"]
    assert _contenu(ao, pieces["CCTP (2).pdf"]) == CCTP_MODIFIE and _contenu(ao, pieces["CCTP.pdf"]) == CCTP
    assert pieces["CCTP (2).pdf"].type == "cctp" and "160 mm" in pieces["CCTP (2).pdf"].extracted_text


def test_un_numero_ou_une_casse_ne_font_pas_une_autre_piece(client, db_session, ao):
    """« CCTP (1).pdf » : le navigateur numérote un fichier téléchargé deux fois."""
    _archive(client, ("CCTP.pdf", CCTP))
    assert _archive(client, ("cctp (1).PDF", CCTP))["deja_presentes"] == ["cctp (1).PDF"]
    assert _couples(db_session, _archive(client, ("CCTP (1).pdf", CCTP_MODIFIE))) == [("CCTP (1).pdf", "CCTP.pdf")]
    assert _archive(client, ("CCTP.pdf", CCTP_MODIFIE))["deja_presentes"] == ["CCTP.pdf"]
    assert sorted(_pieces(db_session)) == ["CCTP (1).pdf", "CCTP.pdf"]


def test_un_accent_ou_un_tiret_ne_font_pas_une_autre_piece(client, db_session, ao):
    """Salle de sports, janvier 2027 : le même cahier et le même tableau de prix deux fois dans l'archive, à un accent près. Le lot comptait
    quinze pièces au lieu de douze, et deux tableaux de prix à remplir."""
    recu = _archive(client, ("CCTP LOT 06 - MENUISERIES EXTERIEURES.pdf", CCTP), ("CCTP LOT 06 - MENUISERIES EXTÉRIEURES.pdf", CCTP),
                    ("SALLE - RC entreprises.pdf", RC), ("CCTP LOT 07 - MENUISERIES EXTERIEURES.pdf", CCTP))
    assert sorted(_pieces(db_session)) == ["CCTP LOT 06 - MENUISERIES EXTERIEURES.pdf", "CCTP LOT 07 - MENUISERIES EXTERIEURES.pdf",
                                           "SALLE - RC entreprises.pdf"]
    assert recu["deja_presentes"] == ["CCTP LOT 06 - MENUISERIES EXTÉRIEURES.pdf"]
    assert _seule(client, "SALLE RC entreprises.pdf", RC)["deja_presentes"] == ["SALLE RC entreprises.pdf"]
    assert _seule(client, "SALLE RC entreprises.pdf", CCTP_MODIFIE)["deja_presentes"] == []      # un autre contenu entre toujours
    assert len(_pieces(db_session)) == 4


def test_chaque_lot_a_son_cctp(client, db_session, ao):
    """Deux fichiers de même nom dans une archive : deux pièces, sans question ; le même fichier rangé deux fois : une."""
    r = _archive(client, ("LOT 1/CCTP.pdf", CCTP), ("LOT 2/CCTP.pdf", CCTP_LOT2), ("LOT 1/RC.pdf", RC), ("LOT 2/RC.pdf", RC))
    assert sorted(d["file_name"] for d in r["documents"]) == ["CCTP - Lot 1.pdf", "CCTP - Lot 2.pdf", "RC.pdf"]
    assert r["deja_presentes"] == ["RC.pdf"] and r["remplacements"] == []

    # L'acheteur ne corrige que le lot 2 : la question ne porte pas sur le CCTP du lot 1, reçu à l'identique.
    r = _archive(client, ("LOT 1/CCTP.pdf", CCTP), ("LOT 2/CCTP.pdf", CCTP_MODIFIE))
    assert _couples(db_session, r) == [("CCTP - Lot 2 (2).pdf", "CCTP - Lot 2.pdf")]


def test_une_archive_par_lot(client, db_session, ao):
    """Une archive par lot, chacune avec son « CCTP.pdf » : le second était ignoré sans rien dire. Ici, rien ne dit leur lot."""
    _archive(client, ("CCTP.pdf", CCTP))
    assert _couples(db_session, _archive(client, ("CCTP.pdf", CCTP_LOT2))) == [("CCTP (2).pdf", "CCTP.pdf")]
    assert _contenu(ao, _pieces(db_session)["CCTP (2).pdf"]) == CCTP_LOT2


def test_une_archive_dans_l_archive(client, db_session, ao):
    _archive(client, ("CCTP.pdf", CCTP))
    r = _archive(client, ("Lot 1.zip", _zip(("CCTP.pdf", CCTP))), ("Lot 2.zip", _zip(("CCTP.pdf", CCTP_LOT2))))
    assert r["deja_presentes"] == ["CCTP.pdf"] and _couples(db_session, r) == []        # le CCTP du dossier est reçu à l'identique
    assert sorted(_pieces(db_session)) == ["CCTP - Lot 2.pdf", "CCTP.pdf"]


def test_une_piece_illisible_dans_l_archive_n_arrete_pas_le_reste(client, db_session, ao):
    """La comparaison lit le fichier de l'archive : abîmé, il se signale comme avant, les autres entrent."""
    _archive(client, ("CCTP.pdf", CCTP))
    abimee = bytearray(_zip(("CCTP.pdf", CCTP), ("RC.pdf", RC)))
    abimee[60:80] = bytes(20)
    r = client.post(DOCS, files={"file": ("dce.zip", bytes(abimee), "application/zip")}).json()
    assert [d["file_name"] for d in r["documents"]] == ["RC.pdf"] and r["ecartes"] == [{"nom": "CCTP.pdf", "raison": "illisible"}]


# ── La place ─────────────────────────────────────────────────────────────────

def test_un_dossier_redepose_ne_compte_que_ce_qu_il_ajoute(client, db_session, ao, monkeypatch):
    lourd = pdf_texte(["Notice inventée"]) + b"\n%" + b"a" * 200_000
    monkeypatch.setenv("QUOTA_STOCKAGE_GRATUIT_GO", str(300_000 / GO))
    _archive(client, ("Notice.pdf", lourd))
    assert _archive(client, ("Notice.pdf", lourd))["deja_presentes"] == ["Notice.pdf"]
    # Même nom et même taille, un autre contenu : il s'écrit, donc il compte.
    autre = lourd[:-1] + b"b"
    assert "vous occupez déjà" in _archive(client, ("Notice.pdf", autre), statut=413)["detail"]
    assert _sur_le_disque(ao) == ["Notice.pdf"] and list(_pieces(db_session)) == ["Notice.pdf"]


def test_des_fichiers_forges_de_meme_nom_ne_se_comparent_pas_sans_fin(client, db_session, ao, monkeypatch):
    lus = []
    vrai = Dossier._memes_octets
    monkeypatch.setattr(Dossier, "_memes_octets", lambda *a: lus.append(1) or vrai(*a))
    monkeypatch.setattr(versions_pieces, "RELUS_MAX", 10 * versions_pieces._BLOC)
    jumeaux = [(f"{i}/CCTP.pdf", CCTP[:-3] + f"{i:03}".encode()) for i in range(40)]
    assert _archive(client, *jumeaux)["extracted_count"] == 40              # tous différents : aucun ne se perd
    assert len(lus) <= 10


# ── La pièce seule ───────────────────────────────────────────────────────────

def test_seule_et_identique_c_est_la_piece_du_dossier(client, db_session, ao):
    premiere = _seule(client, "RC.pdf", RC, "rc")
    client.patch(f"{DOCS}/{premiere['id']}", json={"type": "ccap"})         # le client a corrigé le type
    _lots_trouves(db_session)

    seconde = _seule(client, "RC.pdf", RC, "rc")
    assert (seconde["id"], seconde["type"], seconde["deja_presentes"]) == (premiere["id"], "ccap", ["RC.pdf"])
    assert _sur_le_disque(ao) == ["RC.pdf"]
    db_session.expire_all()
    assert db_session.get(Project, PID).lots_detectes


def test_seule_et_differente_elle_entre_a_cote(client, db_session, ao):
    premiere = _seule(client, "RC.pdf", RC)
    seconde = _seule(client, "RC.pdf", CCTP)
    assert premiere["deja_presentes"] == premiere["remplacements"] == []
    assert seconde["file_name"] == "RC (2).pdf" and seconde["type"] == "rc" and _couples(db_session, seconde) == [("RC (2).pdf", "RC.pdf")]
    assert {n: _contenu(ao, d) for n, d in _pieces(db_session).items()} == {"RC.pdf": RC, "RC (2).pdf": CCTP}


def test_aucune_connexion_tenue_pendant_la_comparaison(client, db_session, ao, monkeypatch):
    db_session.expire_on_commit = False         # la session du test ne reprend pas de connexion pendant la mesure
    db_session.commit()
    _seule(client, "RC.pdf", RC)
    avant, tenues, vrai = engine.pool.checkedout(), [], Dossier._memes_octets
    monkeypatch.setattr(Dossier, "_memes_octets", lambda *a: tenues.append(engine.pool.checkedout()) or vrai(*a))
    _seule(client, "RC.pdf", RC)
    _archive(client, ("RC.pdf", RC))
    assert tenues == [avant, avant]


def test_le_coffre_fort_ne_se_repropose_pas_apres_un_refus(client, db_session, ao):
    premiere = _seule(client, "Kbis.pdf", RC)
    assert premiere["vault_suggestion"]["type"] == "kbis"
    db_session.get(ProjectDocument, premiere["id"]).vault_prompt_dismissed = True
    db_session.commit()
    assert _seule(client, "Kbis.pdf", RC)["vault_suggestion"] is None


# ── Relire ce qui n'avait pas pu l'être ──────────────────────────────────────

@pytest.mark.parametrize("depot", ["archive", "seule"])
@pytest.mark.parametrize("etat", [
    {"extracted_text": "", "extraction_warning": "La lecture de « RC.pdf » n'a pas abouti — redéposez la pièce."},
    {"extracted_text": "[document volumineux - RC.pdf]"},
    {"extracted_text": None},
])
def test_redeposer_une_piece_non_lue_la_fait_relire(client, db_session, ao, depot, etat):
    ident = _seule(client, "RC.pdf", RC)["id"]
    db_session.query(ProjectDocument).filter_by(id=ident).update({"extracted_text": None, "extraction_warning": None, **etat})
    db_session.commit()

    r = _archive(client, ("RC.pdf", RC)) if depot == "archive" else _seule(client, "RC.pdf", RC)
    assert r["deja_presentes"] == ["RC.pdf"]
    piece = _pieces(db_session)["RC.pdf"]
    assert piece.id == ident and "Règlement de la consultation" in piece.extracted_text and piece.extraction_warning is None


def test_un_fichier_perdu_du_disque_revient_par_un_nouveau_depot(client, db_session, ao):
    ancienne = _seule(client, "RC.pdf", RC)
    next(p for p in ao.rglob("*RC.pdf")).unlink()
    r = _seule(client, "RC.pdf", RC)
    assert r["deja_presentes"] == [] and _couples(db_session, r) == [("RC (2).pdf", "RC.pdf")]
    assert _remplacer(client, (ancienne["id"], r["id"])).status_code == 204
    assert _contenu(ao, _pieces(db_session)["RC.pdf"]) == RC


def test_un_formulaire_rempli_n_est_jamais_l_ancienne(client, db_session, ao):
    """Le DC1 rempli par l'entreprise garde son nom ; la trame redéposée par l'acheteur entre à côté, sans question."""
    ident = _seule(client, "DC1.pdf", RC)["id"]
    db_session.get(ProjectDocument, ident).is_user_completed = True
    db_session.commit()
    r = _seule(client, "DC1.pdf", RC)
    assert (r["file_name"], r["deja_presentes"], r["remplacements"]) == ("DC1 (2).pdf", [], [])


# ── « Remplacer l'ancienne » ─────────────────────────────────────────────────

def _remplacer(client, *couples, pid=PID):
    return client.post(f"/api/projects/{pid}/documents/remplacer",
                       json={"remplacements": [{"ancienne": a, "nouvelle": n} for a, n in couples]})


def test_remplacer_l_ancienne(client, db_session, ao):
    ancienne = _seule(client, "Cahier et plans du lot 3.pdf", CCTP)
    assert ancienne["type"] == "plan"                                       # « pour information » : jamais analysée
    client.patch(f"{DOCS}/{ancienne['id']}", json={"type": "cctp"})         # classée par le client
    nouvelle = _seule(client, "Cahier et plans du lot 3.pdf", CCTP_MODIFIE)
    _lots_trouves(db_session)

    assert _remplacer(client, (ancienne["id"], nouvelle["id"])).status_code == 204
    pieces = _pieces(db_session)
    assert list(pieces) == ["Cahier et plans du lot 3.pdf"]
    piece = pieces["Cahier et plans du lot 3.pdf"]
    assert (piece.id, piece.type, piece.related_lots) == (nouvelle["id"], "cctp", ["3"])
    assert _contenu(ao, piece) == CCTP_MODIFIE and len(_sur_le_disque(ao)) == 1
    assert not db_session.get(Project, PID).lots_detectes                   # le dossier a changé : les lots se cherchent de nouveau

    assert _remplacer(client, (ancienne["id"], nouvelle["id"])).status_code == 204      # rejouée : sans effet
    assert list(_pieces(db_session)) == ["Cahier et plans du lot 3.pdf"]


def test_une_nouvelle_en_remplace_deux(client, db_session, ao):
    a, b = _seule(client, "CCTP.pdf", CCTP)["id"], _seule(client, "CCTP.pdf", CCTP_LOT2)["id"]
    r = _seule(client, "CCTP.pdf", CCTP_MODIFIE)
    assert _couples(db_session, r) == [("CCTP (3).pdf", "CCTP (2).pdf"), ("CCTP (3).pdf", "CCTP.pdf")]
    assert _remplacer(client, (a, r["id"]), (b, r["id"])).status_code == 204
    assert {n: _contenu(ao, d) for n, d in _pieces(db_session).items()} == {"CCTP.pdf": CCTP_MODIFIE}


def test_l_ancienne_reste_si_la_nouvelle_a_disparu(client, db_session, ao):
    ancienne, nouvelle = _seule(client, "RC.pdf", RC)["id"], _seule(client, "RC.pdf", CCTP)["id"]
    client.delete(f"{DOCS}/{nouvelle}")
    assert _remplacer(client, (ancienne, nouvelle)).status_code == 404
    assert _contenu(ao, _pieces(db_session)["RC.pdf"]) == RC


def test_demandes_refusees(client, db_session, ao):
    a, b = _seule(client, "RC.pdf", RC)["id"], _seule(client, "RC.pdf", CCTP)["id"]
    assert _remplacer(client, (a, a)).status_code == 422
    assert _remplacer(client, (a, b), (b, a)).status_code == 422
    assert client.post(f"{DOCS}/remplacer", json={"remplacements": []}).status_code == 422
    db_session.get(ProjectDocument, b).is_user_completed = True
    db_session.commit()
    assert _remplacer(client, (a, b)).status_code == 404                    # un formulaire rempli ne remplace pas une pièce de l'acheteur
    assert _remplacer(client, (b, a)).status_code == 204                    # ni l'inverse : il reste
    assert len(_pieces(db_session)) == 2


def test_jamais_les_pieces_d_un_autre(client, db_session, ao):
    """Ni celles d'une autre entreprise, ni celles d'un autre AO de la même."""
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.commit()
    db_session.add_all([User(id="u-voisin", organization_id="org-voisine", email="voisin@exemple.fr", name="Voisin"),
                        Project(id="ao-voisin", organization_id="org-voisine", name="AO"),
                        Project(id="ao-frere", organization_id="org-test-1", name="AO")])
    db_session.commit()
    for pid in ("ao-voisin", "ao-frere"):
        db_session.add_all([ProjectDocument(id=f"{pid}-{n}", project_id=pid, type="rc", file_url="x", file_name="RC.pdf")
                            for n in ("a", "b")])
    db_session.commit()
    mienne = _seule(client, "RC.pdf", RC)["id"]
    assert _remplacer(client, ("ao-voisin-a", "ao-voisin-b"), pid="ao-voisin").status_code == 404
    for pid in ("ao-voisin", "ao-frere"):
        assert _remplacer(client, (mienne, f"{pid}-b")).status_code == 404
        assert _remplacer(client, (f"{pid}-a", mienne)).status_code == 204  # inconnue de cet AO : ignorée
    assert db_session.query(ProjectDocument).count() == 5


def test_la_liste_des_pieces_suit_la_nouvelle(monde):  # noqa: F811
    """La trame DC1 remplacée : la ligne qui la citait cite la nouvelle (clés étrangères contrôlées, PostgreSQL compris)."""
    db, utilisateur, racine = monde
    _piece(monde, "p-dc1")
    assert _exigence_dc1(monde).template_project_doc_id == "p-dc1"
    _piece(monde, "p-dc1-v2")
    projets.replace_project_documents.__wrapped__(
        None, AO, projets.PiecesARemplacer(remplacements=[{"ancienne": "p-dc1", "nouvelle": "p-dc1-v2"}]), user=utilisateur, db=db)
    assert _ligne(db).template_project_doc_id == "p-dc1-v2"
    assert [d.file_name for d in db.query(ProjectDocument).filter_by(project_id=AO)] == ["p-dc1-v2.docx"]       # son nom dit sa version
    assert sorted(p.name for p in racine.rglob("*") if p.is_file()) == ["p-dc1-v2.docx", "p-dc1-v2.pdf"]


# ── Les noms ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("deja, recu, proposees", [
    (["Plan (1).pdf", "Plan (2).pdf"], "Plan (1).pdf", ["Plan (1).pdf"]),   # pièces numérotées par l'acheteur
    (["Plan (1).pdf", "Plan (2).pdf"], "Plan (3).pdf", []),
    (["CCTP.pdf", "CCTP (2).pdf"], "CCTP.pdf", ["CCTP.pdf", "CCTP (2).pdf"]),
    (["CCTP.pdf"], "CCTP (1).pdf", ["CCTP.pdf"]),
    (["CCTP lot 1.pdf"], "CCTP lot 2.pdf", []),
    (["CCTP.pdf"], "CCTP.docx", []),
])
def test_quelles_anciennes_se_proposent(deja, recu, proposees):
    dossier = Dossier([*(Piece(nom, id=nom) for nom in deja), Piece(recu)])     # la dernière : arrivée par ce même dépôt
    assert [p.nom for p in dossier.anciennes(recu)] == proposees


def test_le_nom_donne_est_libre_et_tient_dans_sa_colonne():
    long = "é" * 251 + ".pdf"
    dossier = Dossier([Piece("CCTP.pdf"), Piece("cctp (2).PDF"), Piece(long)])
    assert dossier.nom_libre("RC.pdf") == "RC.pdf"
    assert dossier.nom_libre("CCTP.pdf") == "CCTP (3).pdf"
    assert dossier.nom_libre(long) == "é" * 247 + " (2).pdf"
