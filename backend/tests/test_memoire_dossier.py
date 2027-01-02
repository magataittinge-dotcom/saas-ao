"""Ce que la rédaction lit du dossier de l'acheteur (services/ai/memoire_dossier.py). Textes inventés."""
import re
from time import perf_counter
from types import SimpleNamespace

import pytest

from services import corps_metier
from services.ai import memoire_dossier as md
from services.ai.memoire_dossier import texte_du_dossier
from services.document_tagger import assign_document_lots, get_documents_for_lot

LOTS = [{"id": "lot1", "nom": "Lot 01 — Terrassements VRD"}, {"id": "lot2", "nom": "Lot 02 — Gros œuvre"},
        {"id": "lot3", "nom": "Lot 03 — Façades"}, {"id": "lot4", "nom": "Lot 04 — Électricité"}]
IDS = [lot["id"] for lot in LOTS]


def _piece(nom, type_, texte, lots=None, **plus):
    return SimpleNamespace(id=nom, file_name=nom, type=type_, extracted_text=texte, uploaded_at=None, is_user_completed=False,
                           related_lots=assign_document_lots(nom, type_) if lots is None else lots, **plus)


def _exigence(texte, document, categorie="technique"):
    return SimpleNamespace(source_excerpt=texte, source_document=document, category=categorie)


def _lire(pieces, lot="lot2", exigences=(), ouvrages=None):
    nom = next(l["nom"] for l in LOTS if l["id"] == lot)
    return texte_du_dossier(get_documents_for_lot(pieces, lot, IDS, avec_info=True), ouvrages, lot=lot, nom_du_lot=nom, lots_detectes=LOTS,
                            exigences=exigences)


def _titres(texte):
    return re.findall(r"^=== (.*) ===$", texte, re.MULTILINE)


ETUDE = _piece("Etude G2 AVP.pdf", "diagnostic", "Semelles ancrées de 30 cm dans les argiles sableuses, contrainte de 0,2 MPa.")
CONTROLE = _piece("RICT.pdf", "diagnostic", "Le contrôleur technique demande la note de calcul des liaisons avec l'existant.")
PLANNING = _piece("Planning.pdf", "planning", "Lot 02 Gros œuvre 9 semaines du lundi 02/09/2030 au vendredi 01/11/2030. " * 4)
STRUCTURE = "Fondations : semelle filante 50 x 30 h, gros béton X0, soubassement 20 x 50 h. Ne pas affouiller les fondations existantes. " * 3


def test_chaque_piece_vient_a_sa_place_le_cctp_du_lot_d_abord_et_en_entier():
    pieces = [
        _piece("CCAP.pdf", "ccap", "Période de préparation de quatre semaines."), _piece("Plan structure.pdf", "plan", STRUCTURE), PLANNING, CONTROLE, ETUDE,
        _piece("RC.pdf", "rc", "r" * 30_000), _piece("CCTP commun.pdf", "cctp", "Prescriptions communes à tous les lots."),
        _piece("CCTP lot 02.pdf", "cctp", "c" * 120_000), _piece("CCTP lot 03.pdf", "cctp", "Enduit de façade."),
        _piece("Cadre de mémoire.docx", "cadre_reponse", "1. Moyens humains"), _piece("AE.pdf", "acte_engagement_template", "Délai : 9 mois."),
        _piece("Charte chantier propre.pdf", "autre", "Bennes de tri."), _piece("Visuels du projet.pdf", "information", "Bardage bois."), _piece("Additif n°1.pdf", "additif", "Le béton est bas carbone."),
    ]
    texte = _lire(pieces, ouvrages="Ouvrages du tableau de prix")
    assert _titres(texte)[1:] == [
        "CADRE DE MÉMOIRE DE L'ACHETEUR — Cadre de mémoire.docx", "CCTP — CCTP lot 02.pdf", "CCTP — CCTP commun.pdf",
        "RÈGLEMENT DE LA CONSULTATION — RC.pdf", "PLANNING DE L'ACHETEUR — Planning.pdf", "ÉTUDE DE SOL — Etude G2 AVP.pdf", "RAPPORT — RICT.pdf",
        "ACTE D'ENGAGEMENT — AE.pdf", "CCAP — CCAP.pdf", "DOCUMENT — Charte chantier propre.pdf", "DOCUMENT — Visuels du projet.pdf",
        "TEXTE RELEVÉ SUR UN PLAN, SANS LE DESSIN — Plan structure.pdf"]
    assert _titres(texte)[0].startswith("ADDITIF DE L'ACHETEUR — Additif n°1.pdf")
    assert "c" * 120_000 in texte and "r" * 30_000 in texte and "Enduit de façade" not in texte and "N'AS PAS" not in texte
    assert texte.index("r" * 30_000) < texte.index("Ouvrages du tableau de prix") < texte.index("Lot 02 Gros œuvre 9 semaines")


@pytest.mark.parametrize("nom,oui", [
    ("Lot 01 — Terrassements VRD", True), ("Maçonnerie", True), ("Fondations spéciales", True), ("Démolition", True), (None, True),
    ("Réhabilitation de l'école", True), ("Charpente et gros œuvre", True), ("Électricité", False), ("Façades - ITE", False),
    ("Plâtrerie, faux plafonds, peinture", False), ("Chapes / Carrelage", False), ("Menuiseries intérieures bois", False), ("Serrurerie", False)])
def test_l_etude_de_sol_va_a_ceux_qui_creusent_ou_qui_fondent(nom, oui):
    assert corps_metier.touche_au_sol(nom) is oui


def test_une_piece_que_la_redaction_n_a_pas_est_nommee():
    dessine = _piece("Planning dessiné.pdf", "planning", "Fondations\nDalles et élévation\nAcrotères")
    scan = _piece("Notice acoustique.pdf", "notice", None)
    plan = _piece("Façades Est et Sud.pdf", "plan", "Coupe AA")
    texte = _lire([ETUDE, CONTROLE, dessine, scan, plan, _piece("Planning.xlsx", "planning", "Tâche\tDurée " * 40)], "lot4")
    assert "contrainte de 0,2 MPa" not in texte and "note de calcul des liaisons" in texte
    fin = texte[texte.index("=== PIÈCES DU DOSSIER QUE TU N'AS PAS ==="):]
    assert fin.splitlines()[1:-1] == ["- Etude G2 AVP.pdf", "- Planning dessiné.pdf", "- Notice acoustique.pdf", "- Façades Est et Sud.pdf", "- Planning.xlsx"]
    assert "Dalles et élévation" not in texte and "Tâche" not in texte
    beaucoup = _lire([_piece(f"Plan {i}.pdf", "plan", None) for i in range(100)]).splitlines()
    assert beaucoup[40:42] == ["- Plan 39.pdf", "- et 60 autres"] and len(beaucoup) == 43


@pytest.mark.parametrize("nom,type_", [
    ("Liste des lots + Estimation.pdf", "autre"), ("Liste des lots + Estimation.pdf", "information"), ("AAPC.pdf", "avis"), ("DC4.pdf", "dc4_template"),
    ("CCAG travaux 2021.pdf", "information"), ("Budget prévisionnel.pdf", "autre"), ("DC1.docx", "dc1_template"), ("DPGF.pdf", "dpgf_template"),
    ("BPU.pdf", "bpu_template"), ("Attestation de visite.docx", "attestation_visite_template")])
def test_ni_prix_ni_formulaire_et_rien_n_en_est_dit(nom, type_):
    assert _lire([_piece(nom, type_, "Lot 02 Gros œuvre 73 000,00 € " * 20)]) == ""


def test_un_memoire_ne_lit_ni_ses_propres_pieces_ni_le_meme_plan_deux_fois():
    remplie = _piece("Notice remplie.pdf", "notice", "Notre entreprise s'engage.")
    remplie.is_user_completed = True
    texte = _lire([remplie, _piece("Plan guide.pdf", "plan", STRUCTURE), _piece("Plan structure.pdf", "plan", STRUCTURE + "\n")])
    assert _titres(texte) == ["TEXTE RELEVÉ SUR UN PLAN, SANS LE DESSIN — Plan guide.pdf"]


def test_un_plan_au_nom_d_un_autre_lot_ne_vient_pas():
    pieces = [_piece("Plan lots 03 et 04 réseaux.pdf", "plan", STRUCTURE), _piece("Plan masse.pdf", "plan", STRUCTURE), CONTROLE]
    assert [p.file_name for p in get_documents_for_lot(pieces, "lot2", IDS, avec_info=True)] == ["Plan masse.pdf", "RICT.pdf"]
    assert [p.file_name for p in get_documents_for_lot(pieces, "lot4", IDS, avec_info=True)] == [p.file_name for p in pieces]
    assert get_documents_for_lot(pieces, None, avec_info=True) == pieces
    assert get_documents_for_lot(pieces, "lot2", IDS) == get_documents_for_lot(pieces, None) == [], "l'analyse s'en passe toujours"


# ─── Une pièce commune, un catalogue de tous les corps d'état ────────────────

CATALOGUE = "\n".join((
    "ARTICLE 1 – GÉNÉRALITÉS", "Les lots du marché :", "Lot 01 Terrassements", "Lot 04 Électricité", "L'entreprise protège ses ouvrages.",
    "ARTICLE 2 – GROS ŒUVRE", "Le béton est vibré.", "ARTICLE 3 – FAÇADES", "L'enduit est taloché.", "Le support est humidifié.",
    "ARTICLE 4 – ÉLECTRICITÉ", "Les chemins de câbles sont capotés.", "Le gros œuvre réserve les passages de câbles.", "ARTICLE 5 – NETTOYAGE", "Chacun nettoie."))
COMMUN = "CCTP commun.pdf"


def test_les_articles_d_un_autre_lot_n_encombrent_pas_la_redaction():
    texte = _lire([_piece(COMMUN, "cctp", CATALOGUE)], exigences=[_exigence("Le béton est vibré.", COMMUN)])
    assert "Le béton est vibré" in texte and "L'entreprise protège ses ouvrages" in texte and "Chacun nettoie" in texte
    assert "taloché" not in texte and "capotés" not in texte and texte.count("[…]") == 1


def test_un_article_ou_l_analyse_a_trouve_quelque_chose_pour_le_lot_reste():
    exigences = [_exigence("Le béton est vibré.", COMMUN), _exigence("Le gros œuvre réserve les passages de câbles.", COMMUN)]
    texte = _lire([_piece(COMMUN, "cctp", CATALOGUE)], exigences=exigences)
    assert "Les chemins de câbles sont capotés" in texte and "taloché" not in texte


def test_sans_rien_pour_le_verifier_la_piece_reste_entiere():
    for exigences in ((), [_exigence("Une phrase qui n'y est pas.", COMMUN)], [_exigence("Le béton est vibré.", "Une autre pièce.pdf")]):
        assert CATALOGUE in _lire([_piece(COMMUN, "cctp", CATALOGUE)], exigences=exigences)
    propre = _piece("CCTP lot 02.pdf", "cctp", CATALOGUE)
    assert CATALOGUE in _lire([propre], exigences=[_exigence("Le béton est vibré.", propre.file_name)]), "le CCTP du lot n'est jamais trié"


# ─── Une pièce trop longue pour sa place ─────────────────────────────────────

def test_deux_mille_articles_et_quarante_lots_se_trient_vite():
    lots = [{"id": f"lot{i}", "nom": f"Lot {i:02} — Corps d'état {i}"} for i in range(1, 41)]
    texte = "".join(f"ARTICLE {i} – CORPS D'ÉTAT {i % 40}\nPhrase numéro {i:05} utile.\n" for i in range(2_000))
    citees = [_exigence(f"Phrase numéro {i:05} utile.", COMMUN) for i in range(0, 2_000, 2)]
    debut = perf_counter()
    texte_du_dossier([_piece(COMMUN, "cctp", texte)], lot="lot2", nom_du_lot=lots[1]["nom"], lots_detectes=lots, exigences=citees)
    assert perf_counter() - debut < 5


def _remplissage(n):
    return "".join(f"Phrase numéro {i:05} sans intérêt pour ce lot.\n" for i in range(n))


def test_une_piece_trop_longue_garde_ce_que_l_analyse_en_a_cite():
    longue = _remplissage(3_000) + "Les semelles sont coulées à sec.\n" + _remplissage(2_000) + "Le dallage est désolidarisé.\n" + _remplissage(3_000)
    piece = _piece("CCTP lot 02.pdf", "cctp", longue)
    citations = [_exigence(c, piece.file_name) for c in ("Le dallage est désolidarisé.", "Les semelles sont coulées à sec.")]
    texte = _lire([piece], exigences=citations)
    corps = texte.partition("\n")[2]
    assert corps.index("Les semelles sont coulées à sec") < corps.index("Le dallage est désolidarisé")
    assert "Phrase numéro 02999 sans intérêt pour ce lot.\nLes semelles" in corps, "ce qui la précède aussi : son titre"
    assert 139_000 < len(corps) <= 140_000 + len(md._COUPE) and all(m in longue for m in corps.split(md._COUPE))
    assert _lire([piece]).partition("\n")[2] == longue[:140_000], "rien de cité : son début"
    citations = [_exigence(f"Phrase numéro {i:05} sans intérêt pour ce lot.", piece.file_name) for i in range(2_000, 2_900, 7)]
    lignes = _lire([_piece("CCTP lot 02.pdf", "cctp", _remplissage(8_000))], exigences=citations).splitlines()
    assert len(lignes) == len(set(lignes)) > 2_900, "des passages voisins n'en font qu'un, sans rien répéter"


def test_une_notice_trop_longue_garde_son_debut_et_le_chapitre_du_lot():
    """Vu sur une salle de sport : la rédaction du lot ventilation recevait la notice acoustique coupée avant son chapitre ventilation."""
    chapitre = "4.2 LOT N°05 – GROS ŒUVRE\n4.2.1 DOCUMENTS À FOURNIR\nVoile de 18 cm, Rw 57 dB.\n" + _remplissage(60) + "Joint sous le voile.\n"
    notice = ("Notice acoustique, objectifs.\n4.2 LOT N°05 – GROS ŒUVRE ........ 12\n" + _remplissage(500) + "4.1 LOT N°01 – TERRASSEMENTS\nRemblai.\n" + _remplissage(40)
              + chapitre + "5 LEXIQUE\nRw : indice.\n" + _remplissage(500))
    corps = _lire([_piece("Notice acoustique.pdf", "notice", notice)]).partition("\n")[2]
    debut, du_lot = corps.split(md._COUPE)
    assert du_lot == chapitre and notice.startswith(debut) and debut.startswith("Notice acoustique, objectifs.")
    assert len(debut) + len(du_lot) == 20_000
    assert _lire([_piece("Notice.pdf", "notice", notice.replace("GROS ŒUVRE", "PEINTURE"))]).partition("\n")[2] == notice.replace("GROS ŒUVRE", "PEINTURE")[:20_000]


def test_du_ccap_seule_l_execution_guide_le_choix():
    ccap = _remplissage(500) + "Le programme d'exécution est remis sous quinze jours.\n" + _remplissage(500) + "L'attestation d'assurance est fournie.\n" + _remplissage(500)
    piece = _piece("CCAP.pdf", "ccap", ccap)
    texte = _lire([piece], exigences=[_exigence("L'attestation d'assurance est fournie.", "CCAP.pdf", "candidature"),
                                      _exigence("Le programme d'exécution est remis sous quinze jours.", "CCAP.pdf", "planning")])
    assert "Le programme d'exécution" in texte and "L'attestation d'assurance" not in texte and len(texte) < 12_100
    texte = _lire([piece], exigences=[_exigence("L'attestation d'assurance est fournie.", "CCAP.pdf", "candidature")])
    assert "L'attestation d'assurance" in texte, "mieux que son sommaire"


def test_le_cadre_de_l_acheteur_arrive_jusqu_a_sa_derniere_case():
    """Vu : quatorze mille signes de cases et de résultats attendus ; coupé à huit mille, les derniers chapitres n'étaient plus dans l'appel."""
    cases = "".join(f"Case {i:03} : - Résultat attendu de la case, tel que le jury le note.\n" for i in range(220))
    assert len(cases) > 14_000 and "Case 219 :" in _lire([_piece("Cadre.docx", "cadre_reponse", cases)])


def test_le_reglement_arrive_sans_l_article_d_un_autre_lot():
    rc = _piece("RC.pdf", "rc", "7.2 Mémoire\nDécrire les moyens.\n7.3 Mémoire du lot 01\nDécrire la base de vie.\n7.4 Validité\nCent vingt jours.")
    lu = _lire([rc])
    assert "Décrire les moyens." in lu and "Cent vingt jours." in lu and "base de vie" not in lu
    assert "base de vie" in _lire([rc], lot="lot1")


def test_les_rapports_courts_passent_avant_les_longs():
    pieces = [_piece(f"Notice {i}.pdf", "notice", _remplissage(1_000 + i)) for i in range(3)] + [CONTROLE, _piece("PGC.pdf", "pgc_sps", _remplissage(100))]
    texte = _lire(pieces)
    assert _titres(texte)[:3] == ["RAPPORT — RICT.pdf", "PLAN GÉNÉRAL DE COORDINATION (SÉCURITÉ) — PGC.pdf", "NOTICE — Notice 0.pdf"]
    assert "- Notice 2.pdf" not in texte and len(texte) < 60_500


def test_un_enorme_dossier_reste_borne_et_personne_n_y_perd_sa_place():
    enorme = _remplissage(12_000)
    noms = {"cctp": "CCTP lot 02 {}.pdf", "ccp": "CCP {}.pdf", "rc": "RC {}.pdf", "ccap": "CCAP {}.pdf", "planning": "Planning {}.pdf", "notice": "Notice {}.pdf",
            "diagnostic": "Etude de sol {}.pdf", "pgc_sps": "PGC {}.pdf", "autre": "Annexe {}.pdf", "plan": "Plan {}.pdf", "additif": "Additif n°{}.pdf",
            "cadre_reponse": "Cadre {}.docx", "acte_engagement_template": "AE {}.pdf", "dt": "DT {}.pdf"}
    pieces = [_piece(nom.format(i), type_, f"{type_} {i}\n{enorme}") for type_, nom in noms.items() for i in range(4)]
    texte = _lire(pieces, ouvrages=enorme)
    assert 400_000 < len(texte) < 485_000
    familles = {titre.split(" — ")[0] for titre in _titres(texte)}
    assert familles >= {"ADDITIF DE L'ACHETEUR", "CADRE DE MÉMOIRE DE L'ACHETEUR", "CCTP", "RÈGLEMENT DE LA CONSULTATION", "PLANNING DE L'ACHETEUR",
                        "ÉTUDE DE SOL", "NOTICE", "ACTE D'ENGAGEMENT", "CCAP", "DOCUMENT", "TEXTE RELEVÉ SUR UN PLAN, SANS LE DESSIN"}
    assert {f"- {noms['cctp'].format(3)}", f"- {noms['rc'].format(1)}"} <= set(texte.splitlines()), "ce qui n'a pas trouvé de place est nommé"
