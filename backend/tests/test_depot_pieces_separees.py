"""Un dossier déposé fichier par fichier entre en entier, et ses lots ne se cherchent qu'une fois toutes ses pièces lues.

Vu dans un vrai navigateur (parcours e2e, scénario E) avec treize pièces séparées : la onzième était refusée, et un marché de
deux lots passait pour un marché unique quand la recherche des lots finissait avant la lecture du règlement ; ce résultat
faux était gardé. Données inventées."""
import asyncio
import concurrent.futures
import logging
import threading
from datetime import datetime, timedelta

import anyio
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

import routers.projects as projects_mod
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import activite_ao, lecture_pieces, pipeline_tracker
from services.document_tagger import get_documents_for_lot
from tests.pdf_fabrique import pdf_texte
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite, puis PostgreSQL si SYNORIX_TEST_PG_URL est posée

PID = "ao-separe"
LOTS = f"/api/projects/{PID}/lots"
REGLEMENT = "Règlement de la consultation. Le marché est divisé en 2 lots.\nLot 1 — Gros œuvre inventé\nLot 2 — Charpente inventée\n"
TROUVES = [{"id": "lot1", "nom": "Lot 1 — Gros œuvre inventé", "confidence": 90, "sources": ["rc_table"]},
           {"id": "lot2", "nom": "Lot 2 — Charpente inventée", "confidence": 90, "sources": ["rc_table"]}]


def _ao(db, org_id, etat=None, **valeurs):
    db.add(Project(id=PID, organization_id=org_id, name="AO", processing_status=etat, **valeurs))
    db.commit()


def _piece(db, piece_id, texte=None, type_="rc", nom="RC.pdf", age=timedelta(minutes=5), **valeurs):
    db.add(ProjectDocument(id=piece_id, project_id=PID, type=type_, file_url=f"/uploads/{PID}/{nom}", file_name=nom,
                           extracted_text=texte, uploaded_at=datetime.utcnow() - age, **valeurs))
    db.commit()


def _etat(db):
    db.expire_all()
    ao = db.get(Project, PID)
    return ao.processing_status, ao.lots_detectes


def _attendre(prefixe="synorix-"):
    for fil in threading.enumerate():
        if fil.name.startswith(prefixe):
            fil.join(20)


@pytest.fixture
def recherches(monkeypatch):
    """Le détecteur simulé : rend deux lots, compte ses passages, et joue `pendant` au milieu de la recherche."""
    class Recherches:
        faites, pendant, panne = 0, None, False

    def detect(*_a, **_k):
        Recherches.faites += 1
        if Recherches.panne:
            raise OSError("panne simulée")
        if Recherches.pendant:
            geste, Recherches.pendant = Recherches.pendant, None
            geste()
        return [dict(lot) for lot in TROUVES]
    monkeypatch.setattr(projects_mod.lot_detector, "detect", detect)
    return Recherches


# ─── Le dépôt ─────────────────────────────────────────────────────────────────

@pytest.fixture
def disque(tmp_path, monkeypatch):
    import services.file_storage as stockage_mod
    monkeypatch.setattr(projects_mod, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(stockage_mod, "UPLOADS_ROOT", tmp_path)
    return tmp_path


def _envoyer(client, nom="RC.pdf", texte=REGLEMENT):
    return client.post(f"/api/projects/{PID}/documents", files={"file": (nom, pdf_texte([texte]), "application/pdf")})


def test_treize_pieces_a_la_suite_entrent_toutes_et_les_deux_lots_sont_trouves(client, db_session, test_org, disque):
    from services.rate_limit import limiter
    _ao(db_session, test_org.id)
    limiter.enabled = True
    limiter.reset()
    codes = [_envoyer(client, f"Annexe {n}.pdf", "Annexe inventée sans rapport avec la division du marché. " * 3).status_code for n in range(12)]
    codes.append(_envoyer(client).status_code)
    limiter.reset()
    assert codes == [200] * 13
    assert client.get(f"/api/projects/{PID}/extraction-status").json()["ready"] is True
    assert client.get(LOTS, params={"sans_ia": 1}).json()["status"] == "detecting_lots"
    _attendre()
    assert [lot["id"] for lot in client.get(LOTS, params={"sans_ia": 1}).json()["lots"]] == ["lot1", "lot2"]


@pytest.mark.parametrize("sans_ia", [0, 1])
def test_les_lots_attendent_le_texte_du_reglement(client, db_session, test_org, recherches, sans_ia):
    _ao(db_session, test_org.id)
    _piece(db_session, "cctp", "Clauses techniques inventées.", "cctp", "CCTP.pdf")
    _piece(db_session, "rc", age=timedelta(0))
    reponse = client.get(LOTS, params={"sans_ia": sans_ia}).json()
    assert reponse == {"status": "extracting_text", "progress": 50, "detail": "Synorix lit les pièces du dossier (1\u00a0sur\u00a02)…"}
    assert (recherches.faites, _etat(db_session)) == (0, (None, None))

    db_session.query(ProjectDocument).filter_by(id="rc").update({"extracted_text": REGLEMENT})
    db_session.commit()
    assert client.get(LOTS, params={"sans_ia": sans_ia}).json()["status"] == "detecting_lots"
    _attendre()
    assert (recherches.faites, client.get(LOTS, params={"sans_ia": sans_ia}).json()["count"]) == (1, 2)


def test_une_piece_arrivee_pendant_l_ouverture_est_attendue_aussi(client, db_session, test_org, recherches, monkeypatch):
    _ao(db_session, test_org.id)
    _piece(db_session, "rc", age=timedelta(0))
    monkeypatch.setattr(lecture_pieces, "a_lire", lambda *_: (0, 0))        # comptées juste avant son arrivée
    assert client.get(LOTS).json() == {"status": "extracting_text", "progress": 0, "detail": "Synorix lit les pièces du dossier…"}
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (0, (None, None))


# ─── Une seule activité à la fois ─────────────────────────────────────────────

PLUS_TARD = "Synorix cherchera les lots dès que le travail en cours sur cet appel d’offres sera fini."


@pytest.mark.parametrize("etat", ["analyzing", "generating"])
def test_ouvrir_les_lots_ne_touche_pas_a_l_activite_en_cours(client, db_session, test_org, recherches, etat):
    """L'écran des lots remettait l'AO à « ready » au milieu d'une analyse : une seconde pouvait partir, et être décomptée."""
    _ao(db_session, test_org.id, etat)
    _piece(db_session, "rc", REGLEMENT)
    assert client.get(LOTS).json() == {"status": etat, "progress": 0, "detail": PLUS_TARD}
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (0, (etat, None))


@pytest.mark.parametrize("etat", activite_ao.DEPOT)
@pytest.mark.parametrize("avant", [{"lots_detectes": TROUVES}, {"lots_ecartes": {"echec": True}}, {"lots_ecartes": {"ia_en_attente": True}}])
def test_une_archive_qui_s_ouvre_fait_oublier_ce_qui_etait_trouve(client, db_session, test_org, recherches, etat, avant):
    """Ses pièces peuvent changer les lots : la liste d'avant n'est plus proposée, ni l'échec d'avant redit."""
    _ao(db_session, test_org.id, etat, **avant)
    _piece(db_session, "rc", REGLEMENT)
    for sans_ia in (0, 1):
        assert client.get(LOTS, params={"sans_ia": sans_ia}).json() == {
            "status": "extracting_text", "progress": 0, "detail": "Synorix lit les pièces du dossier…"}
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (0, (etat, avant.get("lots_detectes")))


def test_les_lots_deja_trouves_sont_servis_pendant_une_analyse(client, db_session, test_org, recherches):
    _ao(db_session, test_org.id, "analyzing", lots_detectes=TROUVES, lots_ecartes={"ia_plafond": "jour"})
    _piece(db_session, "rc", REGLEMENT)
    assert client.get(LOTS).json()["count"] == 2
    assert (recherches.faites, _etat(db_session)) == (0, ("analyzing", TROUVES))


EN_RECHERCHE = {"processing_status": "detecting_lots", "processing_progress": 40, "processing_detail": "Synorix cherche les lots dans le règlement…"}


@pytest.mark.parametrize("ailleurs, attendu", [
    (EN_RECHERCHE, {"status": "detecting_lots", "progress": 40, "detail": EN_RECHERCHE["processing_detail"]}),
    ({"lots_detectes": TROUVES}, {"lots": TROUVES, "count": 2, "cached": True, "ecartes": None}),
])
@pytest.mark.parametrize("quand", ["avant", "pendant"])
def test_la_recherche_d_un_autre_ecran_est_suivie_jamais_doublee(client, db_session, test_org, recherches, monkeypatch, ailleurs, attendu, quand):
    _ao(db_session, test_org.id)
    _piece(db_session, "rc", REGLEMENT)

    def autre_ecran(*_) -> bool:
        db_session.query(Project).update(ailleurs)
        db_session.commit()
        return False
    if quand == "avant":
        autre_ecran()
    else:
        monkeypatch.setattr(projects_mod, "_prendre_recherche_lots", autre_ecran)
    assert client.get(LOTS).json() == attendu
    _attendre()
    assert recherches.faites == 0


def test_une_seule_prise_et_jamais_par_dessus_une_activite(moteur):  # noqa: F811
    Session = sessionmaker(bind=moteur)

    def poser(etat):
        with Session() as db:
            db.query(Project).update({"processing_status": etat})
            db.commit()
    with Session() as db:
        db.add(Organization(id="org-prise", name="Entreprise d'essai"))
        db.commit()
        _ao(db, "org-prise")
    depart, issues = threading.Barrier(4), []

    def ouvrir():
        with Session() as db:
            depart.wait(10)
            issues.append(activite_ao.prendre(db, PID, activite_ao.LOTS))
    fils = [threading.Thread(target=ouvrir) for _ in range(4)]
    [f.start() for f in fils]
    [f.join(20) for f in fils]
    assert sorted(issues) == [False, False, False, True]
    with Session() as db:
        for etat, libre in [*((e, False) for e in activite_ao.EN_COURS), (None, True), ("ready", True), ("error", True)]:
            poser(etat)
            assert activite_ao.prendre(db, PID, "analyzing") is libre, etat
        assert not activite_ao.rendre(db, PID, activite_ao.LOTS) and activite_ao.rendre(db, PID, "analyzing")
        assert _etat(db)[0] == "ready"


@pytest.mark.parametrize("etat, raison", [
    ("extracting_zip", "Synorix ouvre encore les pièces de cet appel d’offres. Vous pourrez {} dès qu’elles seront lues."),
    ("extracting_text", "Synorix ouvre encore les pièces de cet appel d’offres. Vous pourrez {} dès qu’elles seront lues."),
    ("detecting_lots", "Synorix cherche encore les lots de cet appel d’offres. Vous pourrez {} dès qu’ils seront trouvés."),
])
def test_ni_analyse_ni_redaction_d_un_dossier_encore_en_preparation(client, db_session, test_org, etat, raison):
    """Lancée pendant la recherche des lots, l'analyse lisait « Lot 2 » sans son nom et laissait de côté « l'entreprise de gros œuvre »."""
    _ao(db_session, test_org.id, etat)
    ao = db_session.get(Project, PID)
    _piece(db_session, "rc", REGLEMENT)
    for travail, suite in ((activite_ao.ANALYSE, "lancer l’analyse"), (activite_ao.REDACTION, "lancer la rédaction")):
        with pytest.raises(HTTPException) as refus:
            activite_ao.reserver(db_session, ao, travail)
        assert (refus.value.status_code, refus.value.detail) == (409, raison.format(suite))
    for route in ("analyze/estimation", "analyze"):
        reponse = client.post(f"/api/projects/{PID}/{route}", json={"lots": ["lot2"]})
        assert (reponse.status_code, reponse.json()["detail"]) == (409, raison.format("lancer l’analyse"))
    assert db_session.query(QuotaConsumption).count() == 0 and _etat(db_session) == (etat, None)


def test_une_analyse_attend_la_piece_qui_se_lit(client, db_session, test_org):
    _ao(db_session, test_org.id, lots_detectes=TROUVES)
    _piece(db_session, "rc", REGLEMENT)
    _piece(db_session, "cctp", None, "cctp", "CCTP.pdf")
    reponse = client.post(f"/api/projects/{PID}/analyze/estimation", json={"lots": ["lot2"]})
    assert (reponse.status_code, reponse.json()["detail"]) == (
        409, "Synorix ouvre encore les pièces de cet appel d’offres. Vous pourrez lancer l’analyse dès qu’elles seront lues.")
    db_session.query(ProjectDocument).filter_by(id="cctp").update({"extracted_text": ""})          # lue, sans texte : elle ne bloque rien
    db_session.commit()
    assert client.post(f"/api/projects/{PID}/analyze/estimation", json={"lots": ["lot2"]}).status_code == 200


# ─── Le dossier change pendant la recherche ───────────────────────────────────

@pytest.mark.parametrize("geste", ["ajouter", "supprimer", "changer le type"])
def test_une_recherche_finie_sur_un_dossier_qui_a_change_n_est_pas_gardee(client, db_session, test_org, disque, recherches, geste):
    _ao(db_session, test_org.id)
    _piece(db_session, "rc", REGLEMENT)
    _piece(db_session, "annexe", "Annexe inventée.", "autre", "Annexe.pdf")
    annexe = f"/api/projects/{PID}/documents/annexe"
    recherches.pendant = {"ajouter": lambda: _envoyer(client, "CCAP.pdf", "Clauses administratives inventées."),
                          "supprimer": lambda: client.delete(annexe),
                          "changer le type": lambda: client.patch(annexe, json={"type": "ccap"})}[geste]
    client.get(LOTS)
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (1, ("ready", None))
    client.get(LOTS)
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (2, ("ready", TROUVES))


def test_un_depot_au_moment_ou_la_recherche_finit(moteur, monkeypatch):  # noqa: F811
    """La pièce ajoutée entre la relecture des pièces et l'écriture des lots : son vidage du cache passe après cette écriture."""
    if moteur.dialect.name != "postgresql":
        pytest.skip("le verrou de ligne n'existe que sur PostgreSQL")
    Session = sessionmaker(bind=moteur, autoflush=False)
    monkeypatch.setattr("database.SessionLocal", Session)
    with Session() as db:
        db.add(Organization(id="org-verrou", name="Entreprise d'essai"))
        db.commit()
        _ao(db, "org-verrou", activite_ao.LOTS)
        _piece(db, "rc", REGLEMENT)
    relues, rendre = threading.Event(), activite_ao.rendre

    def rendre_lentement(*args, **valeurs):
        relues.set()
        threading.Event().wait(1)
        return rendre(*args, **valeurs)
    monkeypatch.setattr(activite_ao, "rendre", rendre_lentement)
    fin = threading.Thread(target=projects_mod._ranger_lots, args=(PID, [{"id": "rc", "type": "rc"}]), kwargs={"lots_detectes": TROUVES})
    fin.start()
    assert relues.wait(10)
    with Session() as db:
        _piece(db, "ccap", None, "ccap", "CCAP.pdf")
        projects_mod._invalidate_lots_cache(PID, db)
        fin.join(20)
        assert _etat(db) == ("ready", None)


def test_une_recherche_en_echec_n_est_pas_relancee_par_l_ecran_qui_relit(client, db_session, test_org, recherches):
    _ao(db_session, test_org.id)
    _piece(db_session, "rc", REGLEMENT)
    _piece(db_session, "annexe", "Annexe inventée.", "autre", "Annexe.pdf")
    recherches.panne = True
    client.get(LOTS)
    _attendre()
    echec = {"status": "error", "detail": "Les lots du dossier n’ont pas pu être repérés. Réessayez dans un instant."}
    assert [client.get(LOTS, params={"sans_ia": n}).json() for n in (0, 1)] == [echec, echec]
    assert (recherches.faites, _etat(db_session)) == (1, ("error", None))

    recherches.panne = False
    assert client.get(LOTS, params={"reessayer": 1}).json()["status"] == "detecting_lots"
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (2, ("ready", TROUVES))


def test_un_dossier_modifie_efface_l_echec(client, db_session, test_org, recherches):
    _ao(db_session, test_org.id, "error", lots_ecartes={"echec": True})
    _piece(db_session, "rc", REGLEMENT)
    _piece(db_session, "annexe", "Annexe inventée.", "autre", "Annexe.pdf")
    client.delete(f"/api/projects/{PID}/documents/annexe")
    client.get(LOTS)
    _attendre()
    assert (recherches.faites, _etat(db_session)) == (1, ("ready", TROUVES))


# ─── Un lot renommé garde son intitulé ────────────────────────────────────────

RENOMME = "Lot 2 — Charpente et zinguerie"


def _renommer(client, lot="lot2", intitule=RENOMME):
    return client.patch(f"/api/projects/{PID}/lots/{lot}/rename", json={"user_label": intitule})


def _intitules(client):
    _attendre()
    return {lot["id"]: lot.get("user_label") for lot in client.get(LOTS).json()["lots"]}


@pytest.mark.parametrize("geste", ["ajouter", "retirer", "changer le type"])
def test_un_lot_renomme_le_reste_quand_le_dossier_change(client, db_session, test_org, disque, recherches, geste):
    _ao(db_session, test_org.id, lots_detectes=TROUVES)
    _piece(db_session, "rc", REGLEMENT)
    _piece(db_session, "annexe", "Annexe inventée.", "autre", "Annexe.pdf")
    assert _renommer(client).status_code == 200
    annexe = f"/api/projects/{PID}/documents/annexe"
    {"ajouter": lambda: _envoyer(client, "CCAP.pdf", "Clauses administratives inventées."), "retirer": lambda: client.delete(annexe),
     "changer le type": lambda: client.patch(annexe, json={"type": "ccap"})}[geste]()
    assert _etat(db_session)[1] is None
    client.get(LOTS)
    assert (_intitules(client), recherches.faites) == ({"lot1": None, "lot2": RENOMME}, 1)
    assert db_session.get(Project, PID).lots_ecartes == {"hors_liste": 0, "sans_intitule": 0}


def test_un_intitule_attend_que_son_lot_soit_retrouve(client, db_session, test_org, disque, recherches, monkeypatch):
    """Le règlement retiré puis redéposé, une recherche en échec entre les deux : l'intitulé saisi n'est pas perdu."""
    _ao(db_session, test_org.id, lots_detectes=TROUVES)
    _piece(db_session, "rc", REGLEMENT)
    _piece(db_session, "annexe", "Annexe inventée.", "autre", "Annexe.pdf")
    _renommer(client)
    client.delete(f"/api/projects/{PID}/documents/rc")
    recherches.panne = True
    client.get(LOTS)
    _attendre()
    assert client.get(LOTS).json()["status"] == "error"
    assert db_session.get(Project, PID).lots_ecartes == {
        "echec": True, "renommes": {"lot2": {"nom": TROUVES[1]["nom"], "user_label": RENOMME}}}
    recherches.panne = False
    monkeypatch.setattr(projects_mod.lot_detector, "detect", lambda *_a, **_k: [])
    client.get(LOTS, params={"reessayer": 1})
    assert _intitules(client) == {}
    monkeypatch.setattr(projects_mod.lot_detector, "detect", lambda *_a, **_k: [dict(lot) for lot in TROUVES])
    _envoyer(client)
    client.get(LOTS)
    assert _intitules(client) == {"lot1": None, "lot2": RENOMME}


def test_un_lot_que_l_acheteur_a_change_reprend_le_nom_du_dossier(client, db_session, test_org, recherches, monkeypatch):
    _ao(db_session, test_org.id, lots_ecartes={"renommes": {"lot2": {"nom": "Lot 2", "user_label": RENOMME}}})
    _piece(db_session, "rc", REGLEMENT)
    client.get(LOTS)
    assert _intitules(client) == {"lot1": None, "lot2": None}
    assert db_session.get(Project, PID).lots_ecartes == {"hors_liste": 0, "sans_intitule": 0}


def test_renommer_au_moment_d_un_depot_ne_remet_pas_l_ancienne_liste(client, db_session, test_org, recherches, monkeypatch):
    _ao(db_session, test_org.id, lots_detectes=TROUVES)
    lire = projects_mod._get_project_or_404

    def lire_puis_vider(*args):
        ao = lire(*args)
        with sessionmaker(bind=db_session.get_bind())() as autre:
            projects_mod._invalidate_lots_cache(PID, autre)
        return ao
    monkeypatch.setattr(projects_mod, "_get_project_or_404", lire_puis_vider)
    assert _renommer(client).status_code == 404
    assert _etat(db_session)[1] is None


# ─── Toute lecture finie écrit quelque chose, et toute pièce est lue ──────────

@pytest.mark.parametrize("chemin", ["seule", "archive"])
@pytest.mark.parametrize("cas", ["disparue", "ailleurs", "panne"])
def test_une_piece_illisible_ne_bloque_pas_le_dossier(client, db_session, test_org, disque, monkeypatch, chemin, cas):
    """Un texte NULL veut dire « à lire » : l'écran des lots et le lancement de l'analyse l'attendaient sans fin."""
    _ao(db_session, test_org.id, "extracting_text" if chemin == "archive" else None)
    _piece(db_session, "rc")
    adresse = f"/uploads/{PID}/RC.pdf"
    if cas == "ailleurs":
        adresse = "https://stockage.exemple/RC.pdf"
    if cas == "panne":
        (disque / PID).mkdir()
        (disque / PID / "RC.pdf").write_bytes(b"%PDF-1.4")
        monkeypatch.setattr(projects_mod, "_extraire_piece", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("panne simulée")))
    if chemin == "seule":
        projects_mod._extract_text_from_url_background("rc", adresse, "RC.pdf")
    else:
        projects_mod._extract_all_parallel(PID, [("rc", "RC.pdf", "rc", 10, adresse)])
    etat = client.get(f"/api/projects/{PID}/extraction-status").json()
    assert etat == {"total": 1, "extracted": 1, "ready": True, "numerisees": [], "ecourtees": [], "warnings": [{
        "file_name": "RC.pdf",
        "warning": "La lecture de « RC.pdf » n'a pas abouti — redéposez la pièce ou joignez-en une version lisible.",
        "detail": None, "analysee": True}]}


def test_une_piece_supprimee_en_attendant_son_tour_ne_laisse_aucune_alerte(db_session, disque, caplog):
    with caplog.at_level(logging.WARNING):
        projects_mod._extract_text_from_url_background("supprimee", f"/uploads/{PID}/RC.pdf", "RC.pdf")
    assert caplog.text == ""


@pytest.mark.parametrize("route", ["lots", "extraction-status", "documents"])
@pytest.mark.parametrize("etat, relues", [("analyzing", ["oubliee"]), (None, ["oubliee"]), ("extracting_text", []), ("extracting_zip", [])])
def test_une_piece_que_plus_personne_ne_lit_repart(client, db_session, test_org, monkeypatch, route, etat, relues):
    """L'API redémarrée au milieu d'un dépôt fichier par fichier, ou la base coupée au moment d'écrire : la pièce restait
    « à lire » pour toujours. Celle d'une archive en cours de dépôt est à son fil ; celle déposée à l'instant va partir."""
    _ao(db_session, test_org.id, etat)
    _piece(db_session, "oubliee")
    _piece(db_session, "a-l-instant", nom="CCAP.pdf", age=timedelta(0))
    _piece(db_session, "en-lecture", nom="CCTP.pdf")
    _piece(db_session, "lue", "Texte inventé.", nom="Annexe.pdf")
    lues = []
    monkeypatch.setattr(projects_mod, "_extract_text_from_url_background", lambda *piece: lues.append(piece))
    assert lecture_pieces.prendre(["en-lecture"])
    try:
        client.get(f"/api/projects/{PID}/{route}")
        _attendre()
    finally:
        lecture_pieces.rendre(["en-lecture"])
    assert [piece[0] for piece in lues] == relues
    assert _etat(db_session)[0] == etat and not lecture_pieces._prises


def test_la_fin_d_une_archive_ne_vide_pas_la_piece_d_un_autre_depot(db_session, test_org, disque, monkeypatch):
    """Passé une minute, toutes les pièces « à lire » de l'AO recevaient un texte vide, sans avertissement."""
    _ao(db_session, test_org.id, "extracting_text")
    _piece(db_session, "rc")
    _piece(db_session, "autre-depot", nom="CCTP.pdf", type_="cctp")
    au_fil = concurrent.futures.as_completed

    def une_minute_passee(futurs, timeout=None):
        if timeout is not None:
            raise TimeoutError
        yield from au_fil(futurs)
    monkeypatch.setattr(concurrent.futures, "as_completed", une_minute_passee)
    projects_mod._extract_all_parallel(PID, [("rc", "RC.pdf", "rc", 10, f"/uploads/{PID}/RC.pdf")])
    db_session.expire_all()
    assert db_session.get(ProjectDocument, "autre-depot").extracted_text is None


def test_la_fin_d_une_archive_ne_libere_pas_une_analyse(db_session, test_org, disque):
    _ao(db_session, test_org.id, "analyzing")
    _piece(db_session, "rc")
    pipeline_tracker.start_pipeline(PID, "analysis")
    pipeline_tracker.start_step(PID, "preparation")
    projects_mod._extract_all_parallel(PID, [("rc", "RC.pdf", "rc", 10, f"/uploads/{PID}/RC.pdf")])
    assert _etat(db_session)[0] == "analyzing"
    assert pipeline_tracker.get_status(PID)["status"] == "preparation"


def test_une_lecture_d_archive_qui_tombe_libere_l_ao_et_ses_pieces(db_session, test_org, monkeypatch):
    _ao(db_session, test_org.id, "extracting_text")

    def panne(*_):
        assert lecture_pieces._prises == {"rc"}
        raise RuntimeError("base coupée")
    monkeypatch.setattr(projects_mod, "_extraire_phase_1", panne)
    with pytest.raises(RuntimeError):
        projects_mod._extract_all_parallel(PID, [("rc", "RC.pdf", "rc", 10, "")])
    assert _etat(db_session)[0] == "ready" and not lecture_pieces._prises


# ─── Attendre son tour ────────────────────────────────────────────────────────

@pytest.mark.parametrize("en_fond, a_la_fois", [(lecture_pieces.lire_en_fond, ["a0", "b0"]), (lecture_pieces.convertir_en_fond, ["a0"])])
def test_attendre_son_tour_ne_tient_aucun_fil_commun(en_fond, a_la_fois):
    """Quarante pièces en attente occupaient les quarante fils qui servent aussi toutes les routes synchrones."""
    dedans, fini, finir, c_est_passee = [], [], threading.Event(), threading.Event()

    def travail(piece_id, *_):
        dedans.append(piece_id)
        assert finir.wait(20)
        # une pièce par entreprise à la fois : celle de « c » n'attend pas les quarante-cinq de « a »
        if piece_id == "c0":
            c_est_passee.set()
        assert piece_id != "a4" or c_est_passee.wait(20)
        fini.append(piece_id)

    async def scenario():
        async with anyio.create_task_group() as groupe:
            for entreprise, nombre in (("a", 45), ("b", 2), ("c", 1)):
                for n in range(nombre):
                    groupe.start_soon(en_fond, entreprise, travail, f"{entreprise}{n}", "", "")
                await anyio.sleep(0)
            with anyio.fail_after(10):
                while len(dedans) < len(a_la_fois):
                    await anyio.sleep(0.01)
            await anyio.sleep(0.2)
            assert sorted(dedans) == a_la_fois
            assert anyio.to_thread.current_default_thread_limiter().borrowed_tokens == 0
            finir.set()
    asyncio.run(scenario())
    assert len(fini) == len(set(fini)) == 48
    assert not lecture_pieces._prises and not list(lecture_pieces._tours)


def test_le_depot_passe_par_ces_places(client, db_session, test_org, disque, monkeypatch):
    _ao(db_session, test_org.id)
    vus = []

    async def temoin(org_id, travail, *piece):
        vus.append((org_id, travail.__name__, piece[2]))
    monkeypatch.setattr(lecture_pieces, "lire_en_fond", temoin)
    monkeypatch.setattr(lecture_pieces, "convertir_en_fond", temoin)
    monkeypatch.setattr(projects_mod.upload_validation, "sniff_matches_extension", lambda *_: True)
    client.post(f"/api/projects/{PID}/documents", files={"file": ("CCTP.docx", b"PK\x03\x04", "application/octet-stream")})
    assert vus == [(test_org.id, "_extract_text_from_url_background", "CCTP.docx"), (test_org.id, "_convert_to_pdf_background", "CCTP.docx")]


# ─── Le type corrigé par le client ────────────────────────────────────────────

def test_une_piece_dont_le_client_corrige_le_type_est_analysee_et_ses_lots_recherches(client, db_session, test_org):
    """Nommée « Plans et clauses… », la pièce était « pour information » ; corrigée en cahier des charges, elle le restait."""
    _ao(db_session, test_org.id, lots_detectes=TROUVES)
    _piece(db_session, "clauses", "Clauses techniques inventées.", "plan", "Plans et clauses techniques lot 2.pdf", related_lots=["info"])

    def corriger(type_):
        assert client.patch(f"/api/projects/{PID}/documents/clauses", json={"type": type_}).json()["type"] == type_
        db_session.expire_all()
        return db_session.get(ProjectDocument, "clauses")
    assert get_documents_for_lot([corriger("cctp")], "lot2")
    assert _etat(db_session)[1] == TROUVES                 # ces deux types ne changent rien à la recherche des lots
    assert corriger("rc").related_lots == ["all"]
    assert _etat(db_session)[1] is None                    # la division du marché peut y être écrite : elle est relue
