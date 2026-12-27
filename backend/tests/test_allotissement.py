"""Le règlement écrit que le marché n'est pas alloti, le CCAP le découpe en lots : dit avant le choix du lot, et demandé à l'acheteur. Phrases inventées."""
from types import SimpleNamespace

import pytest

from models.project import TYPE_ADDITIF, TYPE_AE, Project
from services import allotissement
from services import points_eclaircir as pe

SANS = "1.3 Allotissement\nLes contraintes techniques ne permettent pas l’allotissement du marché.\nLieu d’exécution : école de Valfleury."
AVEC = "2.3 Allotissement\nLe marché est alloti en 5 lots :\nLot n°01 Gros œuvre\nLot n°02 Peinture"


def _piece(type_, texte, nom=None):
    return SimpleNamespace(id=type_, type=type_, file_name=nom or f"{type_}.odt", extracted_text=texte, related_lots=None, file_url="")


def _dit(*pieces):
    dites = allotissement.desaccord([_piece(*p) for p in pieces])
    return dites and tuple(d.piece for d in dites)


@pytest.mark.parametrize("sans", [
    SANS, "Le marché n'est pas alloti.", "Allotissement : non", "Il n'est pas prévu de décomposition en lots.", "La consultation porte sur un lot unique."])
def test_deux_pieces_qui_ne_s_accordent_pas(sans):
    assert _dit(("rc", sans), ("ccap", AVEC)) == ("le règlement", "le CCAP")
    assert _dit(("rc", AVEC), (TYPE_AE, sans)) == ("l'acte d'engagement", "le règlement")


@pytest.mark.parametrize("pieces", [
    [("rc", AVEC), ("ccap", AVEC)],
    [("rc", SANS), ("ccap", "Le titulaire de chaque lot nettoie sa zone.")],
    [("rc", SANS + "\nLes travaux sont répartis en trois lots."), ("ccap", AVEC)],
    [("rc", AVEC), (TYPE_AE, "Je m'engage : au marché public (en cas de non allotissement) ; au lot n°…")],
    [("rc", AVEC), ("ccap", "31.12 Dans le cas des travaux non allotis, le titulaire tient le compte prorata.")],
    [("rc", SANS), ("ccap", "Le marché est réparti en un lot.")],
    [("rc", SANS), ("ccap", AVEC), (TYPE_ADDITIF, "Le marché est bien alloti en 5 lots.")],
    [("rc", SANS), ("ccap", AVEC), (TYPE_ADDITIF, "Lire : « le marché n’est pas alloti ».")],
])
def test_rien_a_dire(pieces):
    assert _dit(*pieces) is None


def test_la_question_est_prete_et_celle_du_modele_sur_le_meme_sujet_s_efface():
    [question] = pe.normaliser(pe.du_texte([_piece("rc", SANS), _piece("ccap", AVEC)]))
    assert question["question"] == ("Le règlement écrit que le marché n'est pas alloti, alors que le CCAP le découpe en lots : "
                                    "pourriez-vous confirmer qu'une offre peut porter sur un seul lot ?")
    assert question["source_document"] == "rc.odt" and "ne permettent pas l’allotissement" in question["extrait"]
    du_modele = [{"question": "Le marché est-il alloti ?", "pourquoi": "", "extrait": "x"}, {"question": "Quel est le délai de livraison ?", "pourquoi": "", "extrait": "y"}]
    assert [p["question"] for p in pe.precedes(du_modele, [question])] == [question["question"], "Quel est le délai de livraison ?"]


@pytest.mark.parametrize("lots, dit", [(2, {"selon": "le règlement", "lots_selon": "le CCAP"}), (1, None)])
def test_l_ecran_des_lots_le_recoit(client, db_session, test_org, monkeypatch, lots, dit):
    import routers.projects as projects_mod
    from models.project import ProjectDocument
    db_session.add(Project(id="p-allot", organization_id=test_org.id, name="AO"))
    docs = [{"id": t, "file_name": f"{t}.odt", "file_url": f"/uploads/projects/p-allot/{t}.odt", "extracted_text": x, "type": t, "related_lots": None}
            for t, x in (("rc", SANS), ("ccap", AVEC))]
    db_session.add_all([ProjectDocument(project_id="p-allot", **d) for d in docs])
    db_session.commit()
    trouves = [{"id": f"lot{n}", "nom": f"Lot {n} — Ouvrage {n}", "confidence": 100, "sources": ["rc_table"]} for n in range(1, lots + 1)]
    monkeypatch.setattr(projects_mod.lot_detector, "detect", lambda *a, **k: trouves)
    projects_mod._run_lot_detection_background("p-allot", docs, projects_mod.UPLOADS_ROOT, sans_ia=False)
    ecartes = client.get("/api/projects/p-allot/lots").json()["ecartes"]
    assert ecartes.get("non_alloti") == dit
