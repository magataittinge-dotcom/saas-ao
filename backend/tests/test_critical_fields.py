"""
Tests C5 — bandeau critique : extraction structurée avec sources.

Chaque champ = {"value": ..., "source": {document, page, excerpt} | None}.
Valeur prioritaire : données déjà extraites par l'analyse (infos_marche,
criteres_jugement) ; sinon extraction regex ciblée sur le RC/CCAP.
Champ absent du DCE → value null EXPLICITE, jamais inventé.
"""
from datetime import date

import pytest

from models.project import Project, ProjectDocument


# Fixture réaliste type Gueux (extraits RC + CCAP)
RC_TEXT = """
REGLEMENT DE LA CONSULTATION
Commune de Gueux — Restructuration du groupe scolaire

Article 2.3 — Visite de site
La visite du site est obligatoire. Elle aura lieu le 12/09/2026 à 10h00.
Une attestation de visite sera remise.

Article 4.1 — Remise des offres
Les offres devront parvenir avant le 30/09/2026 à 12h00.

Article 4.4 — Questions des candidats
Les demandes de renseignements complémentaires devront être adressées
au plus tard le 20/09/2026 via le profil acheteur.

Article 5 — Jugement des offres
Prix : 40 % — Valeur technique : 60 %
"""

CCAP_TEXT = """
CCAP — Article 4.3 Pénalités de retard
En cas de retard, il sera appliqué une pénalité de 500 € HT par jour
calendaire de retard, plafonnée à 10 % du montant du marché.

Article 3.2 — Délai d'exécution
Le délai d'exécution des travaux est de 14 mois, période de préparation comprise.
"""

INFOS_MARCHE = {
    "date_limite_reponse": "2026-09-30",
    "duree_marche": "14 mois",
    "penalites_retard": "500 € HT/jour",
    "visite_site": {"obligatoire": True, "details": "Visite le 12/09/2026 à 10h00"},
    "type_procedure": "MAPA",
}

CRITERES = [
    {"nom": "Prix", "poids": 40, "sous_criteres": []},
    {"nom": "Valeur technique", "poids": 60, "sous_criteres": [{"nom": "Mémoire", "poids": 40}]},
]


class _Doc:
    def __init__(self, file_name, doc_type, text):
        self.file_name = file_name
        self.type = doc_type
        self.extracted_text = text


DOCS = [
    _Doc("RC_Gueux.pdf", "rc", RC_TEXT),
    _Doc("CCAP_Gueux.pdf", "ccap", CCAP_TEXT),
]


@pytest.fixture
def fields():
    from services.critical_fields import build_critical_fields
    return build_critical_fields(INFOS_MARCHE, CRITERES, DOCS)


# ─── Deadline de remise (avec heure) ─────────────────────────────────────────

def test_deadline_with_time_and_source(fields):
    f = fields["date_limite_remise"]
    assert f["value"]["date"] == "2026-09-30"
    assert f["value"]["heure"] == "12h00"
    assert f["source"]["document"] == "RC_Gueux.pdf"
    assert "30/09/2026" in f["source"]["excerpt"]


@pytest.mark.parametrize("ecrite,lue", [
    (" à 12h00", "12h00"), (" à 12:00 (heure de Paris)", "12h00"), (" 9:30", "9h30"), (" à 12 heures", "12h00"),
    (", avant 16 heures 30, délai de rigueur", "16h30"), (" - 17 H", "17h00"), (" à 16h30min", "16h30"), (" avant midi", "12h00"),
    (" au plus tard, délai fixé à 12 h 30", "12h30"),            # au bord de la portée : les minutes ne se perdent pas
    (" après-midi", None), (" en 12 hommes-jours", None), (" à 24h00", None), (" à 12:75", None), (", 2 exemplaires", None),
    (" sur la plateforme de l'acheteur, qui ouvre à 8h00", None),
])
def test_l_heure_limite_se_lit_comme_les_reglements_l_ecrivent(ecrite, lue):
    from services.critical_fields import build_critical_fields
    rc = _Doc("RC.pdf", "rc", f"Article 4. Date limite de remise des offres : vendredi 12 mars 2027{ecrite}. Article 5.")
    for infos in ({"date_limite_reponse": "2027-03-12"}, {}):
        assert build_critical_fields(infos, [], [rc])["date_limite_remise"]["value"] == {"date": "2027-03-12", "heure": lue}


# ─── La pièce qui fixe le fait d'abord ───────────────────────────────────────

RC_BAVARD = _Doc("RC.pdf", "rc", "Critères d'attribution : prix 60 %. Pénalité de 100 € par jour pour un sous-traitant non déclaré. Avance de 5 %.")
CCAP_BAVARD = _Doc("CCAP.pdf", "ccap", "Jugement des offres : voir le règlement. Pénalités de retard : 500 € par jour. Avance de 20 %.")


@pytest.mark.parametrize("docs", [[RC_BAVARD, CCAP_BAVARD], [CCAP_BAVARD, RC_BAVARD]])
def test_l_ordre_de_depot_ne_change_pas_la_source(docs):
    """Une archive range souvent « CCAP.pdf » avant « RC.pdf » : la première pièce déposée l'emportait."""
    from services.critical_fields import build_critical_fields
    from services.tresorerie import build_tresorerie
    lu = build_critical_fields({}, CRITERES, docs)
    assert (lu["criteres"]["source"]["document"], lu["penalites"]["source"]["document"]) == ("RC.pdf", "CCAP.pdf")
    assert lu["penalites"]["value"]["retard"].startswith("500 €")
    assert {ligne["id"]: ligne["valeur"] for ligne in build_tresorerie({}, docs)}["avance"].startswith("20 %")


# Textes inventés, aux formes de quatre règlements réels.
_NOTES = [{"nom": "Prix", "poids": 40}, {"nom": "Valeur technique", "poids": 60, "sous_criteres": [
    {"nom": "Lot 1 uniquement : atelier", "poids": 35}, {"nom": "Méthodologie", "poids": 35}, {"nom": "Moyens humains", "poids": 25}]}]
_TABLEAU = "\nPrix 40\nValeur technique 60\nMéthodologie 35\nMoyens humains 25\n"


@pytest.mark.parametrize("texte, passage", [
    ("ARTICLE 5 - JUGEMENT DES OFFRES sscrnssensresesscsrnnn\nARTICLE 6 - RECOURS sscnn\n" + "Texte du règlement. " * 90
     + "ARTICLE 5 - JUGEMENT DES OFFRES\nCritères d’attribution : Pondération" + _TABLEAU, "Critères d’attribution : Pondération"),
    ("L'offre finale est classée selon les critères de jugement des offres exposés plus loin.\n" + "Négociation. " * 130
     + "6.2 Critères de jugement des offres" + _TABLEAU, "6.2 Critères de jugement"),
    ("6.2 Critères de jugement des offres des lots 2, 3 et 4 :" + _TABLEAU + "Méthode. " * 180
     + "6.3 Critères de jugement des offres lot n°1 :" + _TABLEAU + "Atelier 35\n", "6.2 Critères de jugement"),
    ("5 - Jugement des offres\n" + "Classement et régularisation. " * 20 + "\nCritères d’attribution : Pondération" + _TABLEAU
     + "Négociation. " * 130 + "Les critères de jugement des offres restent le prix, la valeur technique, la méthodologie, les moyens humains.",
     "Critères d’attribution : Pondération"),
    ("4.2 Jugement des offres\nNégociation possible.\n4.3 Critères d'analyse des offres : libre", "4.2 Jugement des offres")],
    ids=["sommaire numérisé", "négociation", "un lot à part", "titre le plus proche", "aucun poids retrouvé"])
def test_la_source_des_criteres_est_leur_tableau(texte, passage):
    from services.critical_fields import build_critical_fields
    assert passage in build_critical_fields({}, _NOTES, [_Doc("RC.pdf", "rc", texte)])["criteres"]["source"]["excerpt"]


@pytest.mark.parametrize("types,cherchees,document", [
    (("pieces_reunies", "ccap", "rc"), ("rc", "ccap"), "rc"), (("ccap", "ccp", "pieces_reunies"), ("rc", "ccap"), "pieces_reunies"),
    (("rc", "pieces_reunies", "ccp"), ("ccap", "rc"), "ccp"), (("rc", "pieces_reunies"), ("ccap", "rc"), "pieces_reunies"),
    (("cctp", "autre", None), ("rc", "ccap"), None)])
def test_une_piece_seule_passe_avant_celle_qui_en_reunit_plusieurs(types, cherchees, document):
    import re
    from services.critical_fields import _find_in_docs
    _, source = _find_in_docs([_Doc(t, t, "Délai : 30 jours.") for t in types], re.compile("delai"), cherchees)
    assert (source and source["document"]) == document


# ─── Date limite des questions (regex ciblée — absente de l'analyse) ─────────

def test_questions_deadline_extracted_from_rc(fields):
    f = fields["date_limite_questions"]
    assert f["value"] == "2026-09-20"
    assert f["source"]["document"] == "RC_Gueux.pdf"


# ─── Visite de site ──────────────────────────────────────────────────────────

def test_visite_obligatoire_with_date(fields):
    f = fields["visite_site"]
    assert f["value"]["statut"] == "obligatoire"
    assert f["value"]["date"] == "2026-09-12"


def test_visite_non_mentionnee_when_absent():
    from services.critical_fields import build_critical_fields

    out = build_critical_fields({"date_limite_reponse": None}, [], [
        _Doc("RC.pdf", "rc", "Article 1 — Objet du marché : travaux de couverture."),
    ])
    assert out["visite_site"]["value"]["statut"] == "non_mentionnee"
    assert out["visite_site"]["value"]["date"] is None


# ─── Critères de notation ────────────────────────────────────────────────────

def test_criteres_passthrough_with_weights(fields):
    f = fields["criteres"]
    assert f["value"] == CRITERES
    assert f["value"][0]["poids"] == 40


# ─── Pénalités : montant/jour + plafond ──────────────────────────────────────

def test_penalites_amount_and_plafond(fields):
    f = fields["penalites"]
    assert f["value"]["retard"] == "500 € HT/jour"
    assert "10" in f["value"]["plafond"]          # « plafonnée à 10 % »
    assert f["source"]["document"] == "CCAP_Gueux.pdf"


# ─── Délai d'exécution ───────────────────────────────────────────────────────

def test_delai_execution(fields):
    assert fields["delai_execution"]["value"] == "14 mois"


# ─── Validité des offres, dans l'unité du règlement ──────────────────────────

@pytest.mark.parametrize("rc, jours, valeur, sourcee", [
    ("Les offres ont une durée de validité de 6 mois à compter de la date limite de remise des offres.", 180, "6 mois", True),
    ("ARTICLE 6 – DELAI DE VALIDITE DES OFFRES :\nLe délai de validité des offres est fixé à 120 (cent vingt) jours.", 120, "120 jours", True),
    ("Validité des offres : 90 jours.", 90, "90 jours", True),
    ("Le candidat reste engagé jusqu'à la notification. Extrait Kbis de moins de 6 mois.", 180, "180 jours", False),
    ("Une attestation en cours de validité, datant de moins de 6 mois.", 180, "180 jours", False),
    ("Validité des offres : 120 jours.", None, None, False),
])
def test_la_validite_se_dit_comme_le_reglement_l_ecrit(rc, jours, valeur, sourcee):
    from services.critical_fields import build_critical_fields
    champ = build_critical_fields({"validite_offres_jours": jours}, [], [_Doc("RC.pdf", "rc", rc)])["validite_offres"]
    assert champ["value"] == valeur and (champ["source"] is not None) is sourcee
    assert not sourcee or valeur.split()[0] in champ["source"]["excerpt"]


# ─── Null explicite — jamais inventé ─────────────────────────────────────────

def test_absent_fields_are_explicit_null():
    from services.critical_fields import build_critical_fields

    out = build_critical_fields({}, [], [_Doc("RC.pdf", "rc", "Objet : peinture.")])
    assert out["date_limite_remise"]["value"] is None
    assert out["date_limite_questions"]["value"] is None
    assert out["penalites"]["value"] is None
    assert out["delai_execution"]["value"] is None
    assert out["criteres"]["value"] is None
    # Une source ne peut pas exister sans valeur.
    assert out["date_limite_remise"]["source"] is None


# ─── Parsing dates FR (unit) ─────────────────────────────────────────────────

def test_french_date_parsing():
    from services.critical_fields import parse_french_date

    assert parse_french_date("30/09/2026") == date(2026, 9, 30)
    assert parse_french_date("2026-09-30") == date(2026, 9, 30)
    assert parse_french_date("15 avril 2026") == date(2026, 4, 15)
    assert parse_french_date("1er février 2027") == date(2027, 2, 1)
    assert parse_french_date("n'importe quoi") is None


# ─── Endpoint : calcul paresseux + persistance PAR LOT ───────────────────────

def _setup_project(db, org_id, pid="proj-c5", lot="lot2"):
    p = Project(
        id=pid, organization_id=org_id, name="Gueux",
        selected_lot=lot, infos_marche=INFOS_MARCHE, criteres_jugement=CRITERES,
    )
    db.add(p)
    db.add(ProjectDocument(
        project_id=pid, type="rc", file_url=f"/uploads/projects/{pid}/rc.pdf",
        file_name="RC_Gueux.pdf", extracted_text=RC_TEXT,
    ))
    db.add(ProjectDocument(
        project_id=pid, type="ccap", file_url=f"/uploads/projects/{pid}/ccap.pdf",
        file_name="CCAP_Gueux.pdf", extracted_text=CCAP_TEXT,
    ))
    db.commit()
    return p


def test_endpoint_returns_fields_without_writing(client, db_session, test_org):
    project = _setup_project(db_session, test_org.id)

    resp = client.get(f"/api/projects/{project.id}/critical-fields")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["lot"] == "lot2"
    assert body["fields"]["date_limite_remise"]["value"]["date"] == "2026-09-30"

    assert body["fields"]["criteres"]["value"] == CRITERES
    # D-05 : un GET n'écrit plus ; les champs sont rangés par lot à la fin de l'analyse (_finalize_analysis).
    db_session.expire_all()
    refreshed = db_session.query(Project).filter(Project.id == project.id).first()
    assert refreshed.critical_fields is None


def test_endpoint_cross_org_404(client, db_session, test_org):
    from models.organization import Organization

    db_session.add(Organization(id="org-c5-other", name="Autre"))
    db_session.flush()
    _setup_project(db_session, "org-c5-other", pid="proj-c5-other")

    resp = client.get("/api/projects/proj-c5-other/critical-fields")
    assert resp.status_code == 404


# ─── Date limite des questions relative à la remise (lecture sans IA) ────────

def test_questions_deadline_relative_calculated_from_remise():
    from services.critical_fields import build_critical_fields
    rc = _Doc("RC-demo.pdf", "rc", "Les questions parviennent à l'acheteur au plus tard 10 jours avant la date limite de dépôt des plis.")
    f = build_critical_fields({"date_limite_reponse": "2027-03-22"}, [], [rc])["date_limite_questions"]
    assert f["value"] == "2027-03-12"
    assert f["source"]["document"] == "RC-demo.pdf" and "10 jours avant" in f["source"]["excerpt"]


def test_questions_deadline_unreadable_analysis_value_is_not_replaced_by_a_guess():
    from services.critical_fields import build_critical_fields
    rc = _Doc("RC-demo.pdf", "rc", "Les offres sont remises sur la plateforme.")
    f = build_critical_fields({"date_limite_reponse": "2027-03-22", "date_limite_questions": "dix jours avant"}, [], [rc])["date_limite_questions"]
    assert f["value"] == "dix jours avant"   # comportement d'avant conservé : la valeur brute de l'analyse, jamais une date inventée


@pytest.mark.parametrize("jour,retenu", [("2027-03-12", "2027-03-12"), ("2027-03-11", None)])
def test_un_jour_rendu_par_l_analyse_ne_vaut_que_si_le_dossier_l_ecrit(jour, retenu):
    from services.critical_fields import build_critical_fields
    rc = _Doc("RC-demo.pdf", "rc", "Le module d'échange avec l'acheteur ferme le vendredi 12 mars 2027 à 17h00.")
    f = build_critical_fields({"date_limite_reponse": "2027-03-22", "date_limite_questions": jour}, [], [rc])["date_limite_questions"]
    assert f["value"] == retenu and (f["source"] or {}).get("excerpt") == (retenu and rc.extracted_text)


def test_la_reponse_de_l_acheteur_n_est_pas_la_date_limite_des_questions():
    from services.critical_fields import build_critical_fields
    rc = _Doc("RC-demo.pdf", "rc", "Une réponse sera adressée aux candidats six jours au plus tard avant la date limite de dépôt des plis.")
    f = build_critical_fields({"date_limite_reponse": "2027-03-22"}, [], [rc])["date_limite_questions"]
    assert f["value"] is None and f["source"] is None
