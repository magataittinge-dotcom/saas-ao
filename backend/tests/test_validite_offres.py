"""La durée de validité des offres, pièce par pièce, et la question quand deux pièces ne s'accordent pas (textes inventés)."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from models.project import PROJECT_DOC_TYPES, TYPE_ADDITIF, TYPE_AE, TYPE_REUNIES, Project, ProjectDocument
from schemas.project import ProjectResponse
from services import points_eclaircir as pe
from services.critical_fields import _strip_accents, build_critical_fields
from services.tresorerie import build_tresorerie
from services.validite_offres import durees, desaccord

BACKEND = Path(__file__).resolve().parents[1]
RC = "2-11 Délai de validité des offres\nLe délai de validité des offres est fixé à 180 jours à compter de la date limite de remise des offres."
AE = "Le candidat s'engage à exécuter les prestations. L'offre ainsi présentée me lie pour une durée de 120 jours à compter de la date limite de remise des offres."


def _piece(type_, texte, nom=None):
    return SimpleNamespace(type=type_, file_name=nom or f"{type_}.pdf", extracted_text=texte, uploaded_at=None, id=nom or type_, related_lots=["all"])


def _lues(texte):
    return [(d.jours, d.ecrite) for d in durees(_strip_accents(texte.lower()))]


@pytest.mark.parametrize("texte, attendues", [
    (RC, [(180, "180 jours")]),
    (AE, [(120, "120 jours")]),
    ("Les offres ont une durée de validité de 6 mois.", [(180, "6 mois")]),
    ("Validité des offres : cent vingt (120) jours.", [(120, "120 jours")]),
    ("Les offres sont valables 090 (quatre-vingt-dix) jours.", [(90, "90 jours")]),
    ("L'offre ne me lie toutefois que si son acceptation m'est notifiée dans un délai de 120 jours (cent vingt jours).", [(120, "120 jours")]),
    ("Les candidats restent engagés par leur offre pendant quatre (4) mois.", [(120, "4 mois")]),
    ("Le candidat est tenu de maintenir son offre pendant 90 jours.", [(90, "90 jours")]),
    ("Le délai d’engagement de son offre est de 90 jours.", [(90, "90 jours")]),
    ("Le délai d’engagement des travaux après l'offre retenue est de 30 jours.", []),
    ("L'offre ainsi présentée me lie pour une durée de ........ jours.", []),
    ("Les candidats sont tenus de remettre leur offre sous 30 jours.", []),
    ("À l'appui de son offre, une attestation valide de moins de 6 mois.", []),
    ("Offre reçue. Certificats de validité de 3 mois.", []),
    ("Validité des offres. Le délai de paiement est de 30 jours.", []),
])
def test_la_duree_se_lit_dans_les_mots_de_chaque_piece(texte, attendues):
    assert _lues(texte) == attendues


def test_le_reglement_et_l_acte_d_engagement_ne_s_accordent_pas():
    rc, ae = desaccord([_piece(TYPE_AE, AE), _piece("rc", RC)])
    assert (rc.type, rc.ecrite, ae.type, ae.ecrite) == ("rc", "180 jours", TYPE_AE, "120 jours")
    assert "180 jours" in rc.source["excerpt"] and rc.source["document"] == "rc.pdf"
    [point] = pe.du_texte([_piece(TYPE_AE, AE), _piece("rc", RC)])
    assert point["question"] == ("Le règlement fixe la durée de validité des offres à 180 jours, alors que l'acte d'engagement indique 120 jours : "
                                 "pourriez-vous préciser la durée à retenir ?")
    assert point["source_document"] == "rc.pdf" and "180 jours" in point["extrait"] and point["pourquoi"]


@pytest.mark.parametrize("pieces", [
    [("rc", RC)],
    [(TYPE_AE, AE)],
    [("rc", RC), (TYPE_AE, AE.replace("120 jours", "6 mois"))],                             # la même, dite autrement
    [("rc", RC), (TYPE_AE, AE.replace("120 jours", "182 jours"))],
    [("rc", RC), (TYPE_AE, AE), (TYPE_ADDITIF, "Le délai de validité des offres est porté à 180 jours.")],      # l'acheteur a tranché
    [("rc", RC), ("cctp", AE)],
    [("rc", RC), (TYPE_AE, "Une avance est versée sous 30 jours.")],
])
def test_aucune_question_quand_les_pieces_s_accordent_ou_que_l_acheteur_a_tranche(pieces):
    assert desaccord([_piece(*p) for p in pieces]) is None and pe.du_texte([_piece(*p) for p in pieces]) == []


def test_une_piece_qui_en_reunit_plusieurs_est_nommee():
    [point] = pe.du_texte([_piece(TYPE_REUNIES, RC, "DCE complet.pdf"), _piece(TYPE_AE, AE)])
    assert point["question"].startswith("La pièce « DCE complet » fixe la durée de validité des offres à 180 jours, ")


def test_elle_reste_affichee_alors_que_la_duree_du_reglement_est_connue():
    """« Validité : 180 jours » est un fait déjà lu : une question dessus s'efface, sauf celle qui cite deux durées."""
    faits = {"validite_offres_jours": 180}
    du_modele = {"question": "Pourriez-vous préciser la durée de validité des offres ?"}
    propres = pe.du_texte([_piece("rc", RC), _piece(TYPE_AE, AE)])
    assert pe.normaliser([du_modele], faits=faits) == []
    assert [p["question"] for p in pe.normaliser([du_modele, *propres], faits=faits)] == [propres[0]["question"]]
    autre = {"question": "Pourriez-vous préciser les dates de visite du site ?"}
    assert [p["question"] for p in pe.precedes([du_modele, autre], propres)] == [propres[0]["question"], autre["question"]]


def test_de_l_analyse_a_l_ecran(db_session, test_org):
    """L'acte d'engagement d'un seul lot suffit : l'entreprise le signe."""
    from routers.analysis import _ancrer_points_safe
    projet = Project(id="p-val", organization_id=test_org.id, name="AO", status="en_cours")
    db_session.add(projet)
    db_session.add_all([ProjectDocument(project_id="p-val", type="rc", file_url="x", file_name="RC.pdf", extracted_text=RC, related_lots=["all"]),
                        ProjectDocument(project_id="p-val", type=TYPE_AE, file_url="y", file_name="AE lot 4.pdf", extracted_text=AE, related_lots=["lot4"])])
    db_session.commit()
    infos = {"validite_offres_jours": 180, "points_a_eclaircir": []}
    _ancrer_points_safe(db_session, "p-val", infos)
    projet.infos_marche = infos
    db_session.commit()
    [point] = ProjectResponse.model_validate(projet).infos_marche["points_a_eclaircir"]
    assert "180 jours, alors que l'acte d'engagement indique 120 jours" in point["question"]
    assert point["source_document"] == "RC.pdf" and "est fixé à 180 jours" in point["extrait"]


def test_l_acte_d_engagement_se_lit_pour_de_bon():
    """Cherché sous le type « AE », que rien ne porte, il ne l'était jamais : ni pour la validité, ni pour l'avance."""
    assert build_critical_fields({"validite_offres_jours": 120}, [], [_piece(TYPE_AE, AE)])["validite_offres"]["source"]["document"] == f"{TYPE_AE}.pdf"
    ccap = _piece("ccap", "Une avance de 10 % est versée au titulaire.")
    ae = _piece(TYPE_AE, "Le bénéficiaire de l'avance est informé que l'acheteur demande la constitution d'une garantie à première demande.")
    dites = [next(l for l in build_tresorerie({}, pieces) if l["id"] == "avance")["explication"] for pieces in ([ccap], [ccap, ae])]
    assert ["garantie à première demande" in dite for dite in dites] == [False, True]


def test_aucun_type_de_piece_invente_dans_les_lectures():
    fautes = []
    for chemin in [*BACKEND.glob("services/**/*.py"), *BACKEND.glob("routers/*.py")]:
        for appel in ast.walk(ast.parse(chemin.read_text(encoding="utf-8"))):
            if isinstance(appel, ast.Call) and getattr(appel.func, "id", getattr(appel.func, "attr", "")) in {"types_portant", "textes_normalises", "_find_in_docs", "_phrases"}:
                directs = [e for a in appel.args for e in (a.elts if isinstance(a, ast.Tuple) else [a])]
                fautes += [f"{chemin.name}:{e.lineno} {e.value}" for e in directs
                           if isinstance(e, ast.Constant) and isinstance(e.value, str) and e.value not in PROJECT_DOC_TYPES]
    assert fautes == []
