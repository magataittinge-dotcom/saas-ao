"""Les pièces que le règlement annonce et que le dépôt n'a pas (services/pieces_annoncees.py). Textes INVENTÉS, sans IA."""
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from models.organization import Organization
from models.project import Project, ProjectDocument
from services import pieces_annoncees as pa
from services.titre_de_piece import PAGE

PID = "proj-annonces"
SOMMAIRE = "Règlement de la consultation (texte inventé)\n2.3. Contenu du dossier de consultation .................... 6\n3. Remise des offres .................... 7\n"
# Une pièce par ligne, un nom coupé en deux, une colonne « Texte d'accompagnement »
TABLEAU = SOMMAIRE + PAGE + """2.3. Contenu du dossier de consultation
Désignation Texte d'accompagnement
Règlement de la consultation
Le Cahier des Clauses Administratives
Particulières (CCAP)
L'annexe au CCAP Les modalités de coopération avec
le coordonnateur
Le Cahier de Clauses Techniques Particulières (CCTP)
La décomposition du prix global et forfaitaire (DPGF)
Le Plan Général de Coordination (PGC)
Les plans
Le diagnostic amiante
Le Rapport Initial de Contrôle Technique
L'attestation candidature simplifiée
Un exemplaire du DC2, à remettre par l'attributaire pressenti
2.4. Modification du dossier de consultation
Le planning prévisionnel pourra être modifié.
3.1. Contenu de l'enveloppe à remettre par le candidat
L'acte d'engagement
"""
PHRASE = ("ARTICLE 4 - DOSSIER\nLe dossier de consultation des entreprises (DCE) contient les pièces suivantes : le règlement, l'acte d'engagement, "
          "le CCAP, le CCTP,\nle bordereau des prix unitaires, les plans et l'étude géotechnique ; le planning sera remis ultérieurement.\n"
          "Il est remis gratuitement à chaque candidat.\nLe diagnostic plomb se demande au maître d'ouvrage.\n")


def piece(type_, nom, texte="", jour=1):
    return SimpleNamespace(type=type_, file_name=nom, extracted_text=texte, uploaded_at=datetime(2027, 1, jour))


def absentes(*pieces):
    lues = pa.absentes(pieces)
    return [p.code for p in lues.pieces] if lues else []


CLES = (piece("ccap", "CCAP.pdf"), piece("cctp", "CCTP.pdf"), piece("dpgf_template", "DPGF.xlsx"), piece("plan", "Plan masse.pdf"))


def test_ce_que_le_tableau_du_reglement_annonce_et_que_le_depot_n_a_pas():
    reglement = piece("rc", "RC.pdf", TABLEAU)
    lues = pa.absentes((reglement, *CLES))
    assert [p.code for p in lues.pieces] == ["pgc", "amiante", "rict", "declaration"]       # ni le planning ni l'acte : après la liste
    assert (lues.document, lues.page) == ("RC.pdf", 2)
    assert lues.pieces[0].extrait == "Le Plan Général de Coordination (PGC)"
    assert pa.absentes((piece("rc", "RC.docx", TABLEAU), *CLES)).page is None


def test_une_liste_ecrite_en_une_phrase_sans_ce_qui_viendra_plus_tard():
    assert absentes(piece("rc", "RC.pdf", PHRASE), *CLES) == ["ae"]
    assert absentes(piece("rc", "RC.pdf", PHRASE.replace(" ; le planning sera remis ultérieurement", "")), *CLES) == ["ae", "sol"]


def test_ce_que_l_acheteur_ajoutera_au_dossier_n_est_pas_dit_absent():
    """La phrase qui le dit se finit souvent à la ligne d'après ; celle de la pièce suivante ne compte pas."""
    liste = ("Le dossier de consultation comprend :\n• Le CCAP ;\n• Le CCTP ;\n• La DPGF ;\n"
             "• Le plan général de coordination (PGC), ajouté au\ndossier de consultation dès son établissement ;\n"
             "• L'étude géotechnique\n• Le diagnostic plomb, ajouté au dossier dès réception.\n")
    assert absentes(piece("rc", "RC.pdf", liste), *CLES) == ["sol"]


@pytest.mark.parametrize("depose", [
    piece("diagnostic", "Repérage amiante avant travaux.pdf"),                                                  # à son nom
    piece("autre", "Annexe 3.pdf", "Page de garde\n" + PAGE + "RAPPORT DE MISSION\nRepérage des matériaux contenant de l'amiante\n"),   # en tête d'une page
    piece("cctp", "CCTP commun.pdf", "Clauses\n" + PAGE + "Annexe 2 - Diagnostic amiante\nBureau de contrôle\n"),
])
def test_une_piece_reunie_a_d_autres_ou_mal_nommee_n_est_pas_dite_absente(depose):
    assert absentes(piece("rc", "RC.pdf", TABLEAU), *CLES, depose) == ["pgc", "rict", "declaration"]


def test_des_clauses_qui_citent_la_piece_ne_la_donnent_pas():
    cctp = piece("cctp", "CCTP lot 1.pdf", "Lot 1\n" + PAGE + "L'entreprise prend connaissance du diagnostic amiante joint au dossier.\n")
    assert "amiante" in absentes(piece("rc", "RC.pdf", TABLEAU), *CLES, cctp)


def test_le_cadre_du_memoire_n_est_pas_dans_une_page_qui_parle_d_un_cadre():
    regle = piece("rc", "RC.pdf", "5 - Contenu du dossier de consultation\n- Le CCAP\n- Le CCTP\n- Les plans\n- Le cadre du mémoire justificatif des dispositions\n6 - Offres\n")
    assert absentes(regle, *CLES, piece("bpu_template", "BPU.pdf", "Prix établis dans le cadre du marché. Mémoire des quantités")) == ["cadre"]
    for porteuse in (piece("autre", "Trame.docx"), piece("autre", "a.pdf", "Cadre de réponse technique"), piece("autre", "a.pdf", "MÉMOIRE JUSTIFICATIF")):
        assert absentes(regle, *CLES, porteuse) == []


def test_rien_a_dire():
    reglement = piece("rc", "RC.pdf", TABLEAU)
    assert absentes(reglement, *CLES, piece("autre", "Scan.pdf", None)) == []                                   # un fichier reste à lire
    assert absentes(*CLES) == []
    assert absentes(piece("rc", "RC.pdf", "Le dossier de consultation comprend les plans et le PGC.\n"), piece("ccap", "CCAP.pdf")) == []   # pas une liste
    assert absentes(piece("rc", "RC.pdf", SOMMAIRE), *CLES) == []


def test_le_reglement_modifie_fait_foi():
    ancien, recent = piece("rc", "RC.pdf", TABLEAU), piece("rc", "RC modifié.pdf", TABLEAU.replace("Le diagnostic amiante\n", ""), jour=9)
    lues = pa.absentes((ancien, recent, *CLES))
    assert lues.document == "RC modifié.pdf" and "amiante" not in [p.code for p in lues.pieces]


def test_la_question_nomme_les_pieces_et_leur_source():
    a = pa.Absentes("RC.pdf", 2, [pa.Annonce("pgc", "le PGC", "Le PGC"), pa.Annonce("plans", "les plans", "Les plans")])
    dite = pa.question(a)
    assert "le PGC et les plans, que nous ne trouvons pas" in dite["question"] and "nous les transmettre" in dite["question"]
    assert (dite["source_document"], dite["source_page"], dite["extrait"]) == ("RC.pdf", 2, "Le PGC")
    assert "nous le transmettre, ou nous indiquer où le télécharger" in pa.question(a._replace(pieces=a.pieces[:1]))["question"]
    assert "nous les transmettre" in pa.question(a._replace(pieces=a.pieces[1:]))["question"]
    assert "nous la transmettre" in pa.question(a._replace(pieces=[pa.Annonce("sol", "l’étude de sol", "Étude de sol")]))["question"]


@pytest.mark.parametrize("question, restent", [
    ("Pourriez-vous mettre à disposition le calendrier prévisionnel et le cadre du mémoire justificatif annoncés ?", []),
    ("Le calendrier et le cadre du mémoire seront-ils mis à disposition des candidats ?", []),
    ("Pourriez-vous nous transmettre le calendrier prévisionnel ?", ["cadre"]),
    ("Pourriez-vous préciser si le mémoire décrit le phasage ?", ["planning", "cadre"]), ("", ["planning", "cadre"])])
def test_ce_que_l_analyse_demande_deja_ne_se_redemande_pas(question, restent):
    a = pa.Absentes("RC.pdf", 2, [pa.Annonce("planning", "le planning prévisionnel", "x"), pa.Annonce("cadre", "le cadre", "y")])
    reste = pa.a_demander(a, [question])
    assert ([p.code for p in reste.pieces] if reste else []) == restent and pa.a_demander(a, []) == a


def test_les_annexes_du_cahier_et_un_lot_de_revetements_de_sols():
    """Laboratoire : ni l'étude de sol ni le rapport du contrôleur n'étaient au dépôt ; « CCTP08-SOLS.pdf » passait pour la première."""
    liste = piece("rc", "RC.pdf", "5 - Contenu du dossier de consultation\n- Le CCAP\n- Le CCTP et ses annexes notamment :\n   - Etude géotechnique et pluviale\n"
                                  "   - Contrôle technique : RICT\n   - Plans\n6 - Offres\n")
    sols = (piece("cctp", "CCTP08-SOLS.pdf"), piece("dpgf_template", "DPGF08-SOLS.xlsx"))
    assert absentes(liste, *CLES, *sols) == ["sol", "rict"]
    assert absentes(liste, *CLES, *sols, piece("autre", "Étude de sol.pdf")) == ["rict"]
    assert absentes(liste, *CLES, piece("cctp", "CCTP VRD - annexe rapport G2 PRO.pdf")) == ["rict"]


@pytest.mark.parametrize("motif", ["dossier de consultation des entreprises ", "le plan de ", "diagnostic de reperage ", "contenu du dossier de consultation\n", "piece n° 1 "])
def test_un_reglement_demesure_se_lit_vite(motif):
    texte = TABLEAU + motif * (400_000 // len(motif))
    t0 = time.perf_counter()
    pa.absentes((piece("rc", "RC.pdf", texte), piece("autre", "x.pdf", texte)))
    assert time.perf_counter() - t0 < 5


# ── La route ─────────────────────────────────────────────────────────────────

def _projet(db, org_id, pid=PID):
    db.add(Project(id=pid, organization_id=org_id, name="AO inventé"))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="RC.pdf", extracted_text=TABLEAU))
    db.add(ProjectDocument(project_id=pid, type="plan", file_url="x", file_name="Plans.pdf", extracted_text=""))
    db.commit()


def test_la_route_dit_les_pieces_puis_se_tait_quand_elles_arrivent(client, db_session, test_org):
    _projet(db_session, test_org.id)
    corps = client.get(f"/api/projects/{PID}/pieces-annoncees").json()
    assert (corps["document"], corps["page"], len(corps["pieces"])) == ("RC.pdf", 2, 7)
    assert "le plan général de coordination (PGC)" in corps["pieces"] and corps["question"]["source_page"] == 2
    for i, type_ in enumerate(("ccap", "cctp", "dpgf_template", "pgc_sps", "autre", "autre", "autre")):
        nom = ("a", "b", "c", "d", "Diagnostic amiante", "RICT", "Attestation de candidature")[i]
        db_session.add(ProjectDocument(project_id=PID, type=type_, file_url="x", file_name=f"{nom}.pdf", extracted_text=""))
    db_session.commit()
    assert client.get(f"/api/projects/{PID}/pieces-annoncees").json() == {"document": None, "page": None, "pieces": [], "question": None}


def test_la_route_ne_repose_pas_la_question_de_l_analyse(client, db_session, test_org):
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO inventé", infos_marche={"points_a_eclaircir": [
        {"question": "Pourriez-vous transmettre les plans et le diagnostic amiante annoncés au règlement ?", "pourquoi": "", "extrait": "Les plans"}]}))
    db_session.add(ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="RC.pdf", extracted_text=(
        "2.3. Contenu du dossier de consultation\nLe CCAP\nLes plans\nLe diagnostic amiante\n3. Offres\n")))
    db_session.add(ProjectDocument(project_id=PID, type="ccap", file_url="x", file_name="CCAP.pdf", extracted_text=""))
    db_session.commit()
    corps = client.get(f"/api/projects/{PID}/pieces-annoncees").json()
    assert corps["pieces"] == ["les plans", "le diagnostic amiante"] and corps["question"] is None


def test_le_dossier_d_une_autre_organisation_reste_introuvable(client, db_session, test_org):
    db_session.add(Organization(id="org-autre", name="Autre entreprise (inventée)"))
    db_session.commit()
    _projet(db_session, "org-autre", "proj-autre")
    assert client.get("/api/projects/proj-autre/pieces-annoncees").status_code == 404
