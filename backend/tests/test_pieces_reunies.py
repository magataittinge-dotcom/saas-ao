"""Le règlement, les clauses administratives et les clauses techniques dans un même fichier.

Beaucoup d'acheteurs publient un cahier unique (« CCP.pdf », « CCAP-CCTP.pdf ») ou leur dossier en un seul PDF (« DCE.pdf »). Aucun type
ne leur allait : rangés « Autre », l'analyse ne les lisait pas ; rangés « CCAP », leurs clauses techniques n'étaient jamais lues."""
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

import main
from models.project import Project, ProjectDocument, types_portant
from routers import analysis
from routers.points_eclaircir import _pieces_du_projet, lire_date_questions
from services.additifs import entete, lire_entete
from services.ai.dtu_autorises import _pieces_sources
from services.ai.memoire_dossier import texte_du_dossier
from services.ancres_projet import trouver_piece
from services.critical_fields import build_critical_fields
from services.document_tagger import assign_document_lots
from services.export_naming import nommage_du_reglement
from services.lieu_chantier import controler_infos_marche
from services.lot_detector import detect_all_lots, extract_announced_from_docs
from services.points_eclaircir import selectionner_extraits
from services.tresorerie import build_tresorerie
from tests.test_dossier_modifie import (  # noqa: F401 — l'appel d'offres à deux lots et l'analyse sans IA
    _IA, AO, CAHIER, _analyser, _changements, _exigences, _piece, _remplacer, ao, ia,
)
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — une vraie base, clés étrangères contrôlées

SERVEUR = Path(__file__).resolve().parents[1]
JOUR = datetime(2027, 2, 1, 9)
REGLEMENT = """RÈGLEMENT DE LA CONSULTATION
Article 1 : Les travaux seront exécutés au 14 rue des Lilas, 51390 Exempleville (école maternelle).
Le marché est divisé en 2 lots :
Lot 1 : Gros œuvre
Lot 2 : Façades
Article 2 : Les questions sont posées au plus tard le 26/02/2027.
Article 5 : Compléter le formulaire DC1.
Article 6 : Remettre l'offre avant la date limite de remise des offres, le 12/03/2027 à 12h00.
Les fichiers seront nommés selon le format : NumLot_Entreprise_NomPiece.
Critères de jugement des offres : prix 60 %, valeur technique 40 %."""
ADMINISTRATIF = """CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIÈRES
Article 3 : Une avance de 5 % est versée. Le délai global de paiement est de 30 jours.
Article 4 : Une pénalité de 500 € HT par jour de retard, plafonnée à 10 % du montant du marché.
Les prix sont révisables par application de la formule P = P0 (0,15 + 0,85 BT01/BT01o).
Les horaires de livraison sont à préciser avec l'école."""
TECHNIQUE = """CAHIER DES CLAUSES TECHNIQUES PARTICULIÈRES
Article 9 : Poser les ouvrages d'enduit selon le NF DTU 26.1."""


def _doc(nom, type_, texte="", lots=("all",), jours=0, **plus):
    return SimpleNamespace(**{"id": nom, "file_name": nom, "type": type_, "uploaded_at": JOUR + timedelta(days=jours), "extracted_text": texte,
                              "file_url": f"/uploads/{nom}", "related_lots": list(lots), "is_user_completed": False} | plus)


SEPAREES = [_doc("RC.pdf", "rc", REGLEMENT), _doc("CCAP.pdf", "ccap", ADMINISTRATIF), _doc("CCTP.pdf", "cctp", TECHNIQUE)]
PRESENTATIONS = {
    "un cahier unique": [_doc("RC.pdf", "rc", REGLEMENT), _doc("Cahier.pdf", "ccp", f"{ADMINISTRATIF}\n\n\n{TECHNIQUE}")],
    "un seul fichier": [_doc("Consultation.pdf", "pieces_reunies", "\n\n\n".join((REGLEMENT, ADMINISTRATIF, TECHNIQUE)))],
}


def _sans_noms(lu):
    """Ce qui est lu, sans dire dans quel fichier."""
    if isinstance(lu, dict):
        return {cle: _sans_noms(valeur) for cle, valeur in lu.items() if cle not in ("document", "excerpt")}
    return [_sans_noms(v) for v in lu] if isinstance(lu, (list, tuple)) else lu


LIEU = {"lieu_execution": {"adresse": "14 rue des Lilas, 51390 Exempleville", "document": "RC", "article": "1",
                           "extrait": "Les travaux seront exécutés au 14 rue des Lilas, 51390 Exempleville"}}
LECTURES = {
    "champs critiques": lambda pieces: _sans_noms(build_critical_fields({}, [{"nom": "Prix", "poids": 60}], pieces)),
    "trésorerie": lambda pieces: _sans_noms(build_tresorerie({}, pieces)),
    "lieu du chantier": lambda pieces: controler_infos_marche(LIEU, pieces),
    "nommage des fichiers": nommage_du_reglement,
    "lots": lambda pieces: [(lot["id"], lot["nom"]) for lot in detect_all_lots(pieces)],
    "nombre de lots": extract_announced_from_docs,
}


@pytest.mark.parametrize("presentation", PRESENTATIONS)
@pytest.mark.parametrize("lecture", LECTURES)
def test_un_dossier_se_lit_pareil_quelle_que_soit_sa_presentation(lecture, presentation):
    lire = LECTURES[lecture]
    attendu = lire(SEPAREES)
    assert attendu and lire(PRESENTATIONS[presentation]) == attendu


def test_ce_que_les_deux_presentations_disent():
    """La comparaison ci-dessus ne vaut que si ces textes disent quelque chose."""
    champs = build_critical_fields({}, [], SEPAREES)
    assert champs["date_limite_remise"]["value"] == {"date": "2027-03-12", "heure": "12h00"}
    assert champs["date_limite_questions"]["value"] == "2027-02-26" and "500" in champs["penalites"]["value"]["retard"]
    lignes = {ligne["id"]: ligne for ligne in build_tresorerie({}, SEPAREES)}
    assert {"avance", "delai_paiement", "penalites", "revision_prix"} <= lignes.keys() and "BT01" in lignes["revision_prix"]["formule"]
    assert controler_infos_marche(LIEU, SEPAREES)["lieu_execution"]["adresse"].startswith("14 rue")
    assert nommage_du_reglement(SEPAREES).convention["template"] == "{lot}_{entreprise}_{piece}"
    assert extract_announced_from_docs(SEPAREES) == 2


# ─── L'analyse ───────────────────────────────────────────────────────────────

def _deposer(db, *pieces):
    db.query(ProjectDocument).delete()
    db.add_all(pieces)
    db.commit()


@pytest.mark.parametrize("presentation", PRESENTATIONS)
def test_l_analyse_lit_les_clauses_de_chaque_passe(client, ao, presentation):  # noqa: F811
    _deposer(ao, *(_piece(p.file_name, p.extracted_text, p.type) for p in PRESENTATIONS[presentation]))
    _analyser(client, "lot1")
    assert _exigences(client).keys() >= {"Article 5", "Article 6", "Article 9"}      # le règlement, puis les clauses techniques


def test_l_ia_sait_ce_que_le_fichier_reunit():
    """Ses consignes nomment le RC, le CCAP et le CCTP : l'en-tête du fichier aussi, répété en tête de chaque tranche."""
    dce, cahier, du_lot2 = _doc("DCE.pdf", "pieces_reunies", "Tout."), _doc("CCP.pdf", "ccp", "Clauses."), _doc("CCP lot 2.pdf", "ccp", "Du lot 2.", ["2"])
    passe_1, _ = analysis._build_pass1_text([dce, cahier, du_lot2])
    assert passe_1 == "=== RC, CCAP ET CCTP RÉUNIS — DCE.pdf ===\nTout.\n\n=== CCAP ET CCTP RÉUNIS — CCP.pdf ===\nClauses."
    lot1, lot2 = (analysis._build_lot_spec([dce, cahier, du_lot2], f"lot{n}", {"lot1": "Lot 1", "lot2": "Lot 2"}) for n in (1, 2))
    assert lot1["pass2_commun"] == lot2["pass2_commun"] == passe_1 and lot1["pass2_text"] is None
    assert lot2["pass2_text"] == "=== CCAP ET CCTP RÉUNIS — CCP lot 2.pdf ===\nDu lot 2."


def test_un_cahier_remplace_l_est_aussi_pour_le_lot_pas_encore_relu(client, ao):  # noqa: F811
    """Lu dans la partie commune pour le lot 1, le nouveau cahier ne l'est pas encore pour le lot 2."""
    _deposer(ao, _piece("RC.pdf", REGLEMENT, "rc"), _piece("CCP.pdf", CAHIER.format(1, 1), "ccp"))
    _analyser(client, "lot1", "lot2")
    assert _changements(client) == {}
    _remplacer(ao, "CCP.pdf", CAHIER.format(1, 2))
    assert _changements(client) == {"lot1": {"CCP.pdf": "version"}, "lot2": {"CCP.pdf": "version"}}
    _analyser(client, "lot1")
    assert _changements(client) == {"lot2": {"CCP.pdf": "version"}}


def test_le_cahier_d_un_lot_ne_se_lit_que_pour_lui(client, ao):  # noqa: F811
    _deposer(ao, _piece("RC.pdf", REGLEMENT, "rc"), *(_piece(f"CCP lot {n}.pdf", CAHIER.format(n, n), "ccp", str(n)) for n in (1, 2)))
    _analyser(client, "lot1", "lot2")
    _remplacer(ao, "CCP lot 2.pdf", CAHIER.format(2, 3))
    assert _changements(client) == {"lot2": {"CCP lot 2.pdf": "version"}}


@pytest.mark.parametrize("nom,type_,lots", [
    ("CCP.pdf", "ccp", ["all"]), ("CCAP-CCTP lot 03 Menuiseries.pdf", "ccp", ["3"]), ("CCP plomberie.pdf", "ccp", ["all"]),
    ("DCE.pdf", "pieces_reunies", ["all"]), ("DCE lot 2 façades.pdf", "pieces_reunies", ["2"])])
def test_le_lot_que_dit_le_nom(nom, type_, lots):
    assert assign_document_lots(nom, type_) == lots


# ─── Ses clauses servent partout où elles servaient ──────────────────────────

def test_les_questions_a_poser_viennent_de_ses_trois_parties(ao):  # noqa: F811
    for pieces in PRESENTATIONS.values():
        lues = _pieces_du_projet([*pieces, _doc("Cahier du lot 2.pdf", "ccp", ADMINISTRATIF, ["2"])], "lot1")
        assert [nom for nom, _type, _texte in lues] == [p.file_name for p in pieces]
        assert "horaires de livraison" in str(selectionner_extraits(lues))
    ordre = [("b", "cctp", ADMINISTRATIF), ("c", "ccp", ADMINISTRATIF), ("d", "pieces_reunies", ADMINISTRATIF)]
    assert [nom for nom, _texte in selectionner_extraits(ordre)] == ["d", "c", "b"]


def test_les_questions_ne_lisent_ni_le_contrat_d_un_autre_lot_ni_ne_perdent_l_annexe_du_lot():
    """« Contrat Lot 4.doc » vaut CCAP pour le lot 4 seul ; « Lot n°06.1 Annexe tableau des portes » est du lot 6, que le règlement ne divise pas."""
    docs = [_doc("Contrat Lot 4.doc", "ccap", ADMINISTRATIF, ["4"]), _doc("Contrat Lot 6.doc", "ccap", ADMINISTRATIF, ["6"]),
            _doc("CCTP Lot n°06.1 Annexe.pdf", "cctp", ADMINISTRATIF, ["6a"])]
    assert [nom for nom, *_ in _pieces_du_projet(docs, "lot6", ["lot4", "lot6"])] == ["Contrat Lot 6.doc", "CCTP Lot n°06.1 Annexe.pdf"]


@pytest.mark.parametrize("presentation", PRESENTATIONS)
def test_la_date_limite_des_questions(ao, presentation):  # noqa: F811
    _deposer(ao, *(_piece(p.file_name, p.extracted_text, p.type) for p in PRESENTATIONS[presentation]))
    lu = lire_date_questions(ao, ao.get(Project, AO))
    assert (lu["date"], lu["document"]) == ("2027-02-26", PRESENTATIONS[presentation][0].file_name)


@pytest.mark.parametrize("presentation", PRESENTATIONS)
def test_le_memoire_recoit_ses_clauses_techniques(presentation):
    pieces = PRESENTATIONS[presentation]
    assert TECHNIQUE in texte_du_dossier(pieces) and pieces[-1] in _pieces_sources(pieces)
    long = _doc("Long.pdf", pieces[-1].type, "Préambule. " * 1_000 + TECHNIQUE)
    assert TECHNIQUE in texte_du_dossier([*(_doc(f"Etude {i}.pdf", "notice", "x" * 5_000) for i in range(20)), long])


def test_le_plan_du_memoire_lit_ce_que_le_reglement_annonce(client, ao):  # noqa: F811
    annonce = f"{REGLEMENT}\nArticle 7 : Le mémoire technique comprendra :\n- l'organisation du chantier ;\n- un zorglub inventé ;\nArticle 8."
    _deposer(ao, _piece("DCE.pdf", annonce, "pieces_reunies"))
    _analyser(client, "lot1")
    assert "zorglub" in str(client.get(f"/api/projects/{AO}/plan-memoire").json()["parties"])


@pytest.mark.parametrize("cite,trouvee", [
    ("RC p. 4", "DCE.pdf"), ("CCAP", "CCP.pdf"), ("CCTP", "CCP.pdf"), ("règlement de consultation", "DCE.pdf"), ("DPGF", None),
    ("CCAP lot 3", None), ("Additif", None)])
def test_la_piece_citee_se_trouve_dans_le_fichier_qui_la_reunit(cite, trouvee):
    pieces = [_doc("Plans.pdf", "plan"), _doc("Additif 1.pdf", "additif"), _doc("Additif 2.pdf", "additif"), _doc("CCP.pdf", "ccp"),
              _doc("DCE.pdf", "pieces_reunies")]
    assert getattr(trouver_piece(cite, pieces), "file_name", None) == trouvee


def test_la_piece_a_elle_seule_passe_avant():
    pieces = [_doc("DCE.pdf", "pieces_reunies"), _doc("Cahier technique.pdf", "cctp"), _doc("CCP lot 2.pdf", "ccp", lots=["2"])]
    assert trouver_piece("CCTP", pieces).file_name == "Cahier technique.pdf"
    assert trouver_piece("CCAP", pieces, lot="lot1").file_name == "DCE.pdf"            # jamais celui d'un autre lot


@pytest.mark.parametrize("type_,plus_recentes", [("ccp", {"ccap"}), ("pieces_reunies", {"rc", "ccap"}), ("cctp", set())])
def test_un_dossier_plus_recent_que_l_additif_ne_se_corrige_pas_par_lui(type_, plus_recentes):
    ligne = entete(_doc("Additif 1.pdf", "additif"), [_doc("Nouveau.pdf", type_, jours=1)])
    assert lire_entete(ligne) == ("Additif 1.pdf", frozenset(plus_recentes))


# ─── Le type, choisi ou reconnu, reste ───────────────────────────────────────

def test_choisi_a_l_ecran_il_se_lit(client, ao):  # noqa: F811
    _deposer(ao, _piece("Cahier lot 2.pdf", CAHIER.format(2, 2), "autre", "2"), _piece("RC.pdf", REGLEMENT, "rc"))
    piece = ao.query(ProjectDocument).filter_by(type="autre").one().id
    assert client.patch(f"/api/projects/{AO}/documents/{piece}", json={"type": "ccp"}).json()["type"] == "ccp"
    ao.expire_all()
    projet = ao.get(Project, AO)
    assert projet.lots_detectes is None and ao.get(ProjectDocument, piece).related_lots == ["2"]      # les lots se cherchent de nouveau


def test_le_demarrage_du_serveur_ne_change_pas_les_types(ao, monkeypatch, tmp_path):  # noqa: F811
    """Après une restauration, un serveur neuf rangeait de nouveau toutes les pièces d'après leur nom : les choix du client étaient perdus."""
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    _deposer(ao, _piece("Document 12.pdf", TECHNIQUE, "cctp"))
    main._run_data_backfills()
    ao.expire_all()
    assert [p.type for p in ao.query(ProjectDocument)] == ["cctp"]


def test_les_types_ou_lire_une_piece():
    assert types_portant("rc") == ("rc", "pieces_reunies") and types_portant("ccap", "rc") == ("ccap", "rc", "ccp", "pieces_reunies")
    assert types_portant("plan") == ("plan",)


def test_la_migration_0049_accepte_les_deux_types(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0049", SERVEUR / "alembic/versions/0049_pieces_reunies.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def deposer(id_, type_):
        with moteur.begin() as c:
            c.execute(sa.text("INSERT INTO project_documents (id, project_id, type, file_url, file_name, is_user_completed) "
                              "VALUES (:i, 'p', :t, 'x', 'x', false)"), {"i": id_, "t": type_})

    def types():
        with moteur.connect() as c:
            return dict(c.execute(sa.text("SELECT id, type FROM project_documents")).all())
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, trial_granted) "
                          "VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status) VALUES ('p', 'o', 'AO', 'en_cours')"))
    for id_, type_ in (("a", "ccp"), ("b", "pieces_reunies"), ("c", "additif")):       # le modèle les accepte
        deposer(id_, type_)
    jouer(m.downgrade), jouer(m.downgrade)                                              # idempotent
    assert types() == {"a": "autre", "b": "autre", "c": "additif"}
    with pytest.raises(sa.exc.IntegrityError):
        deposer("d", "ccp")
    jouer(m.upgrade), jouer(m.upgrade)
    deposer("d", "ccp"), deposer("e", "pieces_reunies"), deposer("f", "additif")
    assert types() == {"a": "autre", "b": "autre", "c": "additif", "d": "ccp", "e": "pieces_reunies", "f": "additif"}
    with pytest.raises(sa.exc.IntegrityError):
        deposer("g", "inconnu")
