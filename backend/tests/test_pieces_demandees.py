"""La pièce que demande une exigence, telle que l'analyse la lit dans le dossier : laquelle, à quel moment, à quelle condition. La liste
des pièces à remettre en sort. Essayé le 25/12/2026 sur quatre vrais règlements ; les textes d'ici sont inventés, de même forme."""
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from routers import analysis
from routers.export import _a_deposer
from schemas.compliance import RequirementFromAI
from services.ai import dce_analyzer, prompts
from services.ai.checklist_matcher import lire_obligation, lire_phase
from services.ai.dce_analyzer import DCEAnalyzer
from services.cahiers_acheteur import a_signer, types_demandes
from services.checklist_builder import generate_checklist_from_db
from services.checklist_typology import PIECES, classer, plan_checklist
from services.export_naming import nom_court
from services.mots_cles import motif
from services.pieces_demandees import AUCUNE, CODES, CONDITIONS, NOM_MAX, devis_accepte, modele_de_l_acheteur, piece_lue
from services.vault_classifier import detect_vault_type
from tests import test_couts_ia_c03_client_simule as client_du_sdk
from tests.test_dossier_modifie import AO, _analyser, ao, ia  # noqa: F401 — l'appel d'offres à deux lots
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401

RIEN = {"type": AUCUNE}


def _piece(type_: str, nom: "str | None" = None, *, quand: str = "depot", si: "str | None" = None) -> dict:
    return {"type": type_, "nom": nom, "quand": quand, "si": si}


def _demande(texte: str, piece: "dict | None" = None, *, lot: "str | None" = None, extrait: "str | None" = None) -> SimpleNamespace:
    return SimpleNamespace(id=texte, exigence_text=texte, piece=piece, lot=lot, source_excerpt=extrait or texte, source_document="RC.pdf",
                           source_page=2)


def _lignes(*demandes) -> list[tuple]:
    return [(l.canonical_type, l.label, l.quand, l.si) for l in plan_checklist(demandes).lines]


# ── Ce que l'IA écrit ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("rendu, attendu", [
    ({"type": "dc1", "nom": "Lettre de candidature", "quand": "depot", "si": None}, _piece("dc1", "Lettre de candidature")),
    ({"type": " KBIS ", "quand": "Attribution", "si": "Groupement"}, _piece("kbis", quand="attribution", si="groupement")),
    ("urssaf", _piece("urssaf")),
    # une forme imprévue : la pièce reste demandée, au dépôt et à tous
    ({"type": "notice_securite", "nom": "Notice de sécurité"}, _piece("autre", "Notice de sécurité")),
    ({"nom": "Notice de sécurité"}, _piece("autre", "Notice de sécurité")),
    ({"type": "rib", "quand": "plus tard", "si": "selon le cas"}, _piece("rib")),
    ({"type": "rib", "nom": ["RIB", "IBAN"], "quand": ["depot"], "si": 3}, _piece("rib", "RIB ; IBAN")),
    # rien à remettre
    (None, RIEN), ({}, RIEN), ("null", RIEN), ({"type": "aucune"}, RIEN), ({"type": None, "nom": ""}, RIEN), ([], RIEN), (3, RIEN), (False, RIEN),
])
def test_la_piece_se_lit_quelle_que_soit_sa_forme(rendu, attendu):
    assert piece_lue(rendu) == attendu


@pytest.mark.parametrize("nom, type_, lu", [
    ("Compte-rendu de négociation", "autre", "aucune"), ("Nouvelle DPGF après négociation", "dpgf", "aucune"),
    ("Note sur la négociation des prix fournisseurs", "autre", "autre"),
    # une ISO 9001 n'est pas une Qualibat
    ("Certificat d'assurance qualité", "qualification", "autre"), ("Certification ISO 14001", "qualification", "autre"),
    ("Certificats de qualification et/ou de qualité", "qualification", "qualification"), ("Qualibat ou ISO 9001", "qualification", "qualification"),
])
def test_ce_qui_se_remet_plus_tard_ou_sur_sa_propre_ligne(nom, type_, lu):
    assert piece_lue({"type": type_, "nom": nom, "si": "autre"})["type"] == lu


@pytest.mark.parametrize("nom, code", [
    ("Plans d'ensemble et de détail", "autre"),
    ("Des schémas de principe", "autre"),
    ("Les photos du site", "autre"),
    ("Plan d'installation de chantier", "memoire_technique"),         # le mémoire en parle
    ("Plan de circulation", "memoire_technique"),
    ("Note sur les plans de repérage", "memoire_technique"),
    ("Programme d'exécution", "memoire_technique"),
    # ce que le fabricant donne, et le mémoire que le règlement demande à côté du premier
    ("Fiches techniques des matériaux et matériels", "autre"), ("Documentation technique des produits proposés", "autre"),
    ("Les notices techniques des équipements", "autre"), ("Avis techniques des procédés", "autre"),
    ("Mémoire environnemental", "autre"), ("Mémoire sur le développement durable", "autre"), ("Mémoire relatif à la sécurité du chantier", "autre"),
    # les CV de l'équipe sont des fichiers ; ceux d'un organigramme sont dans le mémoire
    ("Note de phasage de la reprise en sous-œuvre, avec ses croquis", "autre"), ("Notice d'installation et plans de circulation", "autre"),
    ("Note sur le phasage des travaux", "memoire_technique"), ("Note sur la vérification des plans", "memoire_technique"), ("CV de chaque intervenant", "autre"), ("Les curriculums vitae des intervenants", "autre"), ("Curriculum vitae du conducteur de travaux", "autre"),
    ("Organigramme et CV de l'encadrement", "memoire_technique"), ("Moyens humains : qualifications et CV", "memoire_technique"),
    ("Notice technique", "memoire_technique"), ("Note sur les fiches techniques retenues", "memoire_technique"),
    ("Mémoire technique et environnemental", "memoire_technique"), ("Mémoire justificatif", "memoire_technique"), ("Mémoire de l'offre", "memoire_technique"),
    ("", "memoire_technique"),
])
def test_un_dessin_a_joindre_au_memoire_est_une_piece_a_fournir(nom, code):
    assert piece_lue({"type": "memoire_technique", "nom": nom})["type"] == code
    assert piece_lue({"type": "planning", "nom": nom})["type"] == "planning"


@pytest.mark.parametrize("extrait,impose", [
    ("L’attestation et déclaration sur l’honneur, modèle de la Région, complété par le candidat", True),
    ("Déclaration sur l'honneur selon le modèle joint au DCE", True), ("Cadre fourni par le lycée", True),
    ("La déclaration (imprimé ci-joint) complétée et datée", True), ("Une déclaration sur l'honneur jointe au présent règlement", True),
    ("Modèle du maître\nd'ouvrage à compléter", True), ("Attestation sur l'honneur, modèle figurant en annexe 2", True),
    ("Une déclaration sur l'honneur pour justifier que le candidat n'entre dans aucun cas d'interdiction", False),
    ("Lettre de candidature (modèle DC1 fourni par le ministère)", False), ("Le DC1, formulaire joint au dossier de consultation, ou un DUME", False),
    ("Une déclaration sur l'honneur jointe au dossier de candidature", False), ("Le modèle de la déclaration est libre", False), ("", False), (None, False),
])
def test_le_modele_que_l_acheteur_impose(extrait, impose):
    assert modele_de_l_acheteur(extrait) is impose


def test_un_nom_trop_long_est_abrege():
    nom = piece_lue({"type": "autre", "nom": "Note " + "sur les ouvrages " * 20})["nom"]
    assert len(nom) <= NOM_MAX and nom.endswith("sur les…")


def test_une_piece_non_dite_n_est_pas_une_piece_refusee():
    """Clé absente : l'IA l'a oubliée, les mots-clés décident. `null` : elle dit que rien n'est à remettre."""
    base = {"exigence": "Fournir le DC1", "category": "candidature"}
    assert RequirementFromAI(**base).piece is None
    assert RequirementFromAI(**base, piece=None).piece == RIEN
    assert [e["piece"] for e in DCEAnalyzer._validate_requirements([base, {**base, "piece": {"type": "dc1"}}], "passe1")] == [None, _piece("dc1")]


def test_la_consigne_et_le_code_ont_les_memes_listes():
    partie = prompts.DCE_PASS1_SYSTEM.partition('━━━ PIÈCE À REMETTRE ("piece") ━━━')[2].partition("━━━")[0]
    codes = re.findall(r"(?:^• [A-Z]\w+ : |· |^• )([a-z][a-z0-9_]+)(?=[ ·(:\n])", partie.partition('"type"')[2].partition("Un renvoi à la loi")[0], re.M)
    assert set(codes) == set(CODES)
    forme = re.search(r'"piece": null \| \{.*"quand": (.*?), "si": null \| (.*?)\}', prompts.DCE_PASS1_SYSTEM)
    assert re.findall(r'"(\w+)"', forme[1]) == ["depot", "attribution"]
    assert re.findall(r'"(\w+)"', forme[2]) == list(CONDITIONS)
    assert all(f'"{condition}"' in partie for condition in CONDITIONS)


def test_la_lecture_des_cctp_ne_releve_que_les_documents_de_l_offre():
    """Un PPSPS ou des plans d'exécution se remettent sur le chantier : le champ n'existe que pour ce qui accompagne l'offre."""
    partie = prompts.DCE_PASS2_SYSTEM.partition("━━━ DOCUMENT À REMETTRE AVEC L'OFFRE (\"piece\") ━━━")[2].partition("━━━")[0]
    codes = re.findall(r"[a-z][a-z0-9_]+", re.sub(r"\(.*?\)", "", re.search(r'^"type" : un seul de ces codes\.(.*)$', partie, re.M)[1]))
    assert set(codes) == {"acte_engagement", "dpgf", "bpu", "dqe", "memoire_technique", "planning", "qualification", "references",
                          "attestation_visite", "autre"} <= set(CODES)
    assert set(re.findall(r'"(\w+)" ?:', partie.partition('"si"')[2])) <= {"au_choix", "autre"} <= set(CONDITIONS)
    assert "Il est absent dans tous les autres cas" in partie and "attribution" not in prompts.DCE_PASS2_SYSTEM
    assert piece_lue({"type": "autre", "nom": "Note de calcul d'éclairement"})["quand"] == "depot"       # sans moment dit : avec l'offre


def test_chaque_code_a_sa_ligne():
    assert set(CODES.values()) - {"autre"} <= set(PIECES)


# ── Un mot-clé ne se trouve pas dans un mot plus long ─────────────────────────

@pytest.mark.parametrize("mots, texte, trouve", [
    (["rge"], "cahier des charges", False), (["rge"], "certificat rge en cours", True), (["caces"], "tensions et puissance efficaces", False), (["caces"], "caces_r482.pdf", True), (["rge"], "certificat_rge2026.pdf", True),
    (["rib"], "l'attributaire remet", False), (["rib"], "joindre un rib.", True),
    (["dce"], "dcestructure", False), (["decennale"], "attestations decennales", True), (["urssaf"], "attestationurssaf.pdf", True),
    (["memoire tech"], "memoire technique", False), (["ae signe"], "ae signe", True), (["(paq)"], "le plan (paq) du lot", True),
])
def test_un_mot_court_se_cherche_entier(mots, texte, trouve):
    assert bool(motif(mots).search(texte)) is trouve


@pytest.mark.parametrize("nom, type_", [
    ("Cahier-des-charges.pdf", "autre"), ("Liste des attributaires.pdf", "autre"), ("RGE 2026.pdf", "rge"), ("RIB_banque.pdf", "rib"),
    ("AttestationURSSAF.pdf", "urssaf")])
def test_un_fichier_du_coffre_fort_se_reconnait_a_son_nom(nom, type_):
    assert detect_vault_type(nom) == type_


# ── D'une exigence à sa ligne ─────────────────────────────────────────────────

def test_l_analyse_l_emporte_sur_les_mots_cles():
    """« après avoir fourni la déclaration du candidat » ne demande pas de DC2 ; une note au nom propre au dossier garde ce nom."""
    engagement = _demande("Après avoir fourni la déclaration du candidat (DC2), je m'engage à exécuter les travaux", RIEN)
    assert classer(engagement).excluded and classer(_demande(engagement.exigence_text)).canonical_type == "dc2"
    notice = classer(_demande("Remettre dans l'offre une notice de sécurité", _piece("autre", "notice de sécurité et de protection de la santé")))
    assert (notice.group, notice.canonical_type, notice.label) == ("synorix", "extrait_memoire", "Notice de sécurité et de protection de la santé")
    sans_nom = classer(_demande("Fournir un échantillon de zinc", _piece("autre")))
    assert sans_nom.label == "Fournir un échantillon de zinc"


@pytest.mark.parametrize("code, type_, groupe", [
    ("references", "attestation_travaux", "fournir"), ("organigramme", "organigramme_doc", "fournir"), ("moyens_materiels", "moyens_materiels", "fournir"),
    ("acte_engagement", "acte_engagement", "completer"), ("dqe", "dqe", "workflow"), ("memoire_technique", "memoire_technique", "synorix")])
def test_un_code_rejoint_la_ligne_de_la_liste(code, type_, groupe):
    rangee = classer(_demande("x", _piece(code, "Un nom du dossier")))
    assert (rangee.canonical_type, rangee.group, rangee.label) == (type_, groupe, PIECES[type_][1])


def test_une_piece_demandee_deux_fois_garde_la_demande_la_plus_forte():
    """URSSAF citée pour l'attributaire, puis demandée dans l'offre : au dépôt, avec le passage qui le dit."""
    plus_tard = _demande("Attestation sociale de l'attributaire", _piece("urssaf", quand="attribution"), extrait="l'attributaire remet ses attestations")
    au_depot = _demande("Joindre l'attestation de vigilance", _piece("urssaf"), extrait="joindre l'attestation de vigilance")
    for ordre in ((plus_tard, au_depot), (au_depot, plus_tard)):
        plan = plan_checklist(ordre)
        [ligne] = plan.lines
        assert (ligne.quand, ligne.si, ligne.source_excerpt, ligne.source_exigence_id, ligne.merged_count) == (
            "depot", None, au_depot.source_excerpt, au_depot.id, 2)
    si_besoin = _demande("Un pouvoir, si nécessaire", _piece("pouvoir", si="autre"))
    assert _lignes(si_besoin, _demande("Le pouvoir du signataire", _piece("pouvoir")))[0][2:] == ("depot", None)
    assert _lignes(si_besoin)[0][2:] == ("depot", "autre")


def test_deux_pieces_inconnues_de_meme_nom_sont_la_meme():
    note = _piece("autre", "Note sur les déchets")
    assert [l[1] for l in _lignes(_demande("a", note), _demande("b", {**note, "nom": "note sur les DÉCHETS"}), _demande("c", _piece("autre", "Note acoustique")))] == [
        "Note sur les déchets", "Note acoustique"]
    assert len(_lignes(_demande("Fournir un agrément spécial"), _demande("Fournir un agrément spécial"))) == 2     # trouvées par les seuls mots-clés


@pytest.mark.parametrize("un, autre, combien", [
    # vu sur un vrai marché : la même annexe, citée par le règlement puis par le CCAP
    ("Désignation d'un interlocuteur unique (annexe 1 du CCAP)", "Annexe 1 : Désignation d'un interlocuteur unique", 1),
    ("Copie du ou des jugements de redressement", "Copie des jugements de redressement", 1),
    ("Désignation d'un interlocuteur (annexe n°2)", "Désignation d’un interlocuteur", 1),
    ("Page REMARQUES SUR LE DOSSIER", "Fiche REMARQUES SUR LE DOSSIER", 1), ("Fiche de sécurité", "Page de garde", 2),
    # Brest : ce que disent les guillemets est le nom de l'annexe
    ("Annexe à l’acte d’engagement « Action d’insertion professionnelle »", "Annexe « Action d’insertion professionnelle »", 1),
    ("Annexe « Action d’insertion professionnelle »", "Annexe « Liste des sous-traitants »", 2),
    ("Annexe 1 « Action d’insertion »", "Annexe 2 « Action d’insertion »", 2),
    ("Annexe 1 : attestation sur l'honneur", "Annexe 2 : attestation sur l'honneur", 2),
    ("Annexe 1", "Annexe 2", 2), ("Annexe A du règlement", "Annexe B du règlement", 2), ("Note 1", "Note 2", 2),
    ("Liste des salariés étrangers", "Liste des salariés", 2)])
def test_une_annexe_citee_par_deux_pieces_est_une_seule_piece(un, autre, combien):
    lignes = _lignes(_demande("a", _piece("autre", un)), _demande("b", _piece("autre", autre)))
    assert len(lignes) == combien and lignes[0][1] == un


@pytest.mark.parametrize("autre, combien", [
    ("Fiches techniques des produits et matériaux", 1), ("Fiches techniques des matériaux mis en œuvre", 1), ("Fiche technique du matériel proposé", 1),
    ("Documentation technique avec photographies détaillant les caractéristiques des matériels présentés", 1),
    ("Documentation détaillée des matériels différents du CCTP", 2), ("Documentation technique et plans de la variante", 2),
    ("Fiches techniques des revêtements de sols", 2), ("Fiches techniques des matériaux et provenance", 2)])
def test_les_fiches_techniques_ne_se_demandent_qu_une_fois(autre, combien):
    """Lormont : le règlement les demande avec l'offre, puis les nomme encore dans son critère."""
    lignes = _lignes(_demande("a", _piece("autre", "Fiches techniques des produits et prestations proposés")), _demande("b", _piece("autre", autre)))
    assert len(lignes) == combien


@pytest.mark.parametrize("autre, combien", [
    ("CV de l'ensemble des personnels affectés au chantier", 1), ("Curriculum vitae des principaux intervenants", 1), ("C.V.", 1),
    ("CV du conducteur de travaux", 2), ("CV des sous-traitants proposés", 2)])
def test_les_cv_de_l_equipe_ne_se_demandent_qu_une_fois(autre, combien):
    lignes = _lignes(_demande("a", _piece("autre", "Curriculums vitae des intervenants")), _demande("b", _piece("autre", autre)))
    assert len(lignes) == combien and lignes[0][1] == "Curriculums vitae des intervenants"


def test_la_decomposition_des_prix_et_la_copie_du_jugement_ne_se_disent_qu_une_fois():
    """Vu sur un vrai dossier : « les bordereaux DPGF », « la décomposition détaillée ou devis », puis, au CCAP, celle « par ouvrage »."""
    prix = [_demande(nom, _piece(type_, nom)) for type_, nom in (
        ("dpgf", "Décomposition du Prix Global et Forfaitaire (DPGF)"), ("autre", "Décomposition détaillée du prix global et forfaitaire ou devis"),
        ("autre", "Décomposition du prix global et forfaitaire par ouvrage"))]
    assert [type_ for type_, *_ in _lignes(*prix)] == ["dpgf"]
    for a_part in ("Décomposition en tantièmes du prix global et forfaitaire", "Devis détaillé"):
        assert _lignes(*prix, _demande(a_part, _piece("autre", a_part)))[1][1] == a_part
    jugements = [_demande(nom, _piece("autre", nom, quand=quand, si="autre")) for nom, quand in (
        ("Copie des jugements de redressement judiciaire", "attribution"), ("Copie du jugement de redressement judiciaire", "depot"))]
    assert [(nom, quand) for _, nom, quand, _ in _lignes(*jugements)] == [("Copie des jugements de redressement judiciaire", "depot")]


@pytest.mark.parametrize("dit, accepte", [
    ("La décomposition détaillée du prix global et forfaitaire ou devis", True), ("La DPGF (cadre joint) ou un devis détaillé", True), ("DPGF ou son devis", True),
    ("Compléter le cadre de DPGF", False), ("Un devis descriptif ou un plan", False), ("Le bon de commande vaut devis", False), (None, False)])
def test_un_devis_remplace_le_tableau_que_l_acheteur_ne_donne_pas(dit, accepte):
    """Vu sur un vrai dossier de treize lots, qui ne donne un tableau de prix qu'à deux d'entre eux : « à demander à l'acheteur », disait l'écran."""
    assert devis_accepte(dit) is accepte
    cadre = _demande("Compléter la DPGF", _piece("dpgf", "DPGF"), extrait="Compléter les bordereaux DPGF joints au DCE")
    assert [l.devis_accepte for l in plan_checklist([cadre, _demande("Prix", _piece("dpgf", "DPGF"), extrait=dit or "DPGF")]).lines] == [accepte]


@pytest.mark.parametrize("lot_du_tableau, nom, a_demander", [
    ("2", "Décomposition du prix global et forfaitaire (DPGF) ou devis", False), ("1", "Décomposition du prix global et forfaitaire (DPGF)", True)])
def test_le_devis_ne_se_propose_que_sans_tableau_pour_ce_lot(client, db_session, test_org, lot_du_tableau, nom, a_demander):
    db_session.add(Project(id="p-devis", organization_id=test_org.id, name="AO", status="analyzed", selected_lot="lot1",
                           lots_detectes=[{"id": "lot1", "nom": "Bois"}, {"id": "lot2", "nom": "Plomberie"}]))
    db_session.add(ProjectDocument(id="devis-t", project_id="p-devis", type="dpgf_template", file_name=f"DPGF lot {lot_du_tableau}.xlsx", file_url="/uploads/x.xlsx",
                                   related_lots=[lot_du_tableau]))
    for n, extrait in enumerate(("Compléter les bordereaux DPGF joints au DCE", "La décomposition détaillée du prix global et forfaitaire ou devis")):
        db_session.add(ComplianceItem(id=f"devis-{n}", project_id="p-devis", exigence_text=extrait, category="offre", priority="obligatoire", status="non_couvert",
                                      lot="_commun", source_excerpt=extrait, source_document="RC.pdf", piece=_piece("dpgf", "DPGF")))
    db_session.commit()
    [ligne] = [l for l in client.get("/api/projects/p-devis/checklist").json() if l["document_type_required"] == "dpgf_template"]
    assert (ligne["details"], ligne["modele_acheteur"], bool(ligne["template_project_doc_id"])) == (nom, a_demander, a_demander)


@pytest.mark.parametrize("lot_du_tableau, nom", [("2", "Devis détaillé par bâtiment"), ("1", "Décomposition du prix global et forfaitaire (DPGF)")])
def test_le_devis_porte_son_nom_tant_que_l_acheteur_ne_donne_pas_de_tableau(client, db_session, test_org, lot_du_tableau, nom):
    db_session.add(Project(id="p-dv", organization_id=test_org.id, name="AO", status="analyzed", selected_lot="lot1",
                           lots_detectes=[{"id": "lot1", "nom": "Électricité"}, {"id": "lot2", "nom": "Plomberie"}]))
    db_session.add(ProjectDocument(id="dv-t", project_id="p-dv", type="dpgf_template", file_name=f"DPGF lot {lot_du_tableau}.xlsx", file_url="/uploads/x.xlsx",
                                   related_lots=[lot_du_tableau]))
    db_session.add(ComplianceItem(id="dv-1", project_id="p-dv", exigence_text="Fournir un devis détaillé", category="offre", priority="obligatoire", status="non_couvert",
                                  lot="_commun", source_excerpt="Un devis détaillé, obligatoire", source_document="RC.pdf", piece=_piece("autre", "Devis détaillé par bâtiment")))
    db_session.commit()
    [ligne] = [l for l in client.get("/api/projects/p-dv/checklist").json() if l["document_group"] == "workflow"]
    assert (ligne["details"], ligne["document_type_required"]) == (nom, "dpgf_template")
    assert _a_deposer(db_session.query(ChecklistItem).filter_by(project_id="p-dv").all(), {}, "lot1") == [
        "Devis : à déposer" if nom.startswith("Devis") else "DPGF remplie : à déposer"]
    assert nom_court(ligne["document_type_required"], nom) == ("Devis" if nom.startswith("Devis") else "DPGF")


def test_les_attestations_d_assurance_sont_la_rc_et_la_decennale():
    """Le règlement les demande en bloc, le CCAP une à une : trois lignes pour deux fichiers."""
    rc, decennale = (_demande(t, _piece(t, quand="attribution"), extrait=t) for t in ("rc_civile", "decennale"))
    for nom in ("Attestations d'assurance", "Les attestations d’assurances en cours de validité", "attestation des assurances professionnelles",
                "Attestations d'assurances avec mise à jour des cotisations", "Attestations d’assurances nécessaires à l’exécution du marché"):
        generale = _demande("Produire les attestations d'assurance", _piece("autre", nom), extrait="Les attestations d'assurance")
        plan = plan_checklist([rc, generale, decennale])
        # demandées au dépôt par le règlement : les deux y passent, avec son passage
        assert [(l.canonical_type, l.quand, l.source_excerpt) for l in plan.lines] == [
            ("rc_civile", "depot", "Les attestations d'assurance"), ("decennale", "depot", "Les attestations d'assurance")], nom
        assert sum(l.merged_count for l in plan.lines) == 3
        assert [l.canonical_type for l in plan_checklist([rc, generale]).lines] == ["rc_civile", "autre"]        # la décennale n'est dite nulle part ailleurs
    for autre in ("Attestation d'assurance de garantie biennale de bon fonctionnement", "Plan d'assurance qualité", "Attestation d'assurance tous risques chantier"):
        assert len(plan_checklist([rc, decennale, _demande(autre, _piece("autre", autre))]).lines) == 3, autre
    par_lot = [_demande(t, _piece(t), lot=lot) for t, lot in (("rc_civile", "lot1"), ("decennale", "lot2"))]
    assert len(plan_checklist([*par_lot, _demande("assurances", _piece("autre", "Attestations d'assurance"))]).lines) == 3        # celles d'un autre lot


@pytest.mark.parametrize("nom", ["Attestations d'assurances RC et décennale", "Attestations d’assurance (RC professionnelle et décennale)",
                                 "Attestation d'assurance décennale et responsabilité civile"])
def test_les_deux_assurances_nommees_d_un_coup_sont_deux_pieces(nom):
    """Un cahier des charges : « ses attestations d'assurances (RC et décennale) », à côté des deux lignes du règlement."""
    les_deux = _demande("Remettre ses attestations", _piece("autre", nom), extrait="Ses attestations d'assurances", lot="lot15")
    assert [(l.canonical_type, l.label, l.quand) for l in plan_checklist([les_deux]).lines] == [
        ("rc_civile", "Attestation d'assurance RC professionnelle", "depot"), ("decennale", "Attestation d'assurance décennale", "depot")]
    a_l_attribution = [_demande(t, _piece(t, quand="attribution"), extrait=t) for t in ("rc_civile", "decennale")]
    plan = plan_checklist([*a_l_attribution, les_deux])
    assert [(l.canonical_type, l.quand) for l in plan.lines] == [("rc_civile", "depot"), ("decennale", "depot")]
    assert sum(l.merged_count for l in plan.lines) == 3


def test_le_devis_demande_trois_fois_est_le_tableau_de_prix_du_lot():
    """« Pour les lots 14 et 15, aucune DPGF n'est fournie : un devis détaillé, obligatoire » : trois lignes, dont une DPGF à demander à l'acheteur."""
    demandes = [_demande("RC", _piece("autre", "Devis détaillé distinguant les deux bâtiments"), extrait="au règlement", lot="lot15"),
                _demande("AE", _piece("autre", "Devis détaillé (lots 14 et 15)"), extrait="à l'acte", lot="lot15"),
                _demande("CCTP", _piece("dpgf", "Devis détaillé par poste"), extrait="au cahier", lot="lot15")]
    for ordre in (demandes, demandes[::-1]):
        [ligne] = plan_checklist(ordre).lines
        assert (ligne.canonical_type, ligne.group, ligne.devis, ligne.merged_count) == ("dpgf", "workflow", "Devis détaillé distinguant les deux bâtiments", 3)
    assert plan_checklist(demandes).lines[0].source_excerpt == "au règlement"
    [seul] = plan_checklist(demandes[1:2]).lines
    assert (seul.canonical_type, seul.devis) == ("dpgf", "Devis détaillé")
    # celui d'un autre lot garde sa ligne
    assert len(plan_checklist([demandes[0], _demande("CCTP", _piece("dpgf", "Devis détaillé"), lot="lot3")]).lines) == 2


@pytest.mark.parametrize("prix", [_piece("dpgf", "DPGF"), _piece("bpu", "Bordereau des prix"), _piece("dqe", "Détail quantitatif estimatif")])
def test_un_devis_a_cote_d_un_tableau_de_prix_reste_une_piece_de_plus(prix):
    devis = _demande("devis", _piece("autre", "Devis détaillé"))
    for lot in ("_commun", "lot3"):
        assert [(l.canonical_type, l.devis) for l in plan_checklist([_demande("prix", prix, lot=lot), devis]).lines if l.canonical_type == "autre"] == [("autre", None)]
    dpgf = plan_checklist([_demande("DPGF", _piece("dpgf", "DPGF")), _demande("CCTP", _piece("dpgf", "Devis quantitatif"))]).lines
    assert [(l.label, l.devis) for l in dpgf] == [("Décomposition du prix global et forfaitaire (DPGF)", None)]


@pytest.mark.parametrize("piece", [_piece("autre", "Devis descriptif"), _piece("autre", "Devis de maintenance"), _piece("autre", "Devis détaillé joint à la DPGF"),
                                   _piece("autre", "Devis détaillé", si="au_choix"), _piece("autre", "Devis détaillé", quand="attribution")])
def test_tout_devis_n_est_pas_le_prix_de_l_offre(piece):
    assert [l.canonical_type for l in plan_checklist([_demande("devis", piece)]).lines] == ["autre"]


def test_le_planning_a_rendre_signe_a_son_fichier_et_le_dit():
    """Dix points sur cent à « la transmission du planning d'exécution signé » : l'analyse le range dans le mémoire, l'acte d'engagement l'annexe."""
    signe = _demande("signé", _piece("memoire_technique", "Planning d'exécution signé par l'entreprise"), extrait="- Transmission du planning d’exécution signé par l’entreprise")
    annexe = _demande("annexe", _piece("planning", "Planning prévisionnel d'exécution"), extrait="- Planning prévisionnel d'exécution ;")
    for demandes in ([signe], [signe, annexe], [annexe, signe]):
        [ligne] = plan_checklist(demandes).lines
        assert (ligne.canonical_type, ligne.group, ligne.source_excerpt) == ("planning", "synorix", signe.source_excerpt)
    dedans = _demande("dedans", _piece("memoire_technique", "Planning d'exécution"), extrait="Le mémoire technique, comprenant le planning d'exécution")
    assert [l.canonical_type for l in plan_checklist([dedans]).lines] == ["memoire_technique"]


def test_la_demande_signee_du_meme_tableau_se_lit():
    sans, signee = _demande("RC", _piece("dpgf", "DPGF"), extrait="La DPGF complétée"), _demande("CCTP", _piece("dpgf", "DPGF"), extrait="Le cadre de DPGF complété et signé")
    plus_tard = _demande("CCAP", _piece("dpgf", "DPGF", quand="attribution"), extrait="La DPGF signée")
    assert [l.source_excerpt for l in plan_checklist([sans, signee]).lines] == [l.source_excerpt for l in plan_checklist([signee, sans]).lines] == [signee.source_excerpt]
    assert [l.source_excerpt for l in plan_checklist([sans, plus_tard]).lines] == [sans.source_excerpt]


def test_la_liste_des_salaries_etrangers_n_est_demandee_qu_une_fois():
    noms = ("Liste nominative des salariés étrangers", "Liste nominative des salariés étrangers soumis à autorisation de travail",
            "Liste des travailleurs étrangers prévue à l'article D. 8254-2 du code du travail")
    assert len(plan_checklist([_demande(n, _piece("autre", n, quand="attribution")) for n in noms]).lines) == 1
    for autre in ("Liste nominative des salariés détachés", "Liste des salariés étrangers du sous-traitant", "Attestation sur l'honneur relative à l'emploi de salariés étrangers"):
        assert len(plan_checklist([_demande(n, _piece("autre", n, quand="attribution")) for n in (noms[0], autre)]).lines) == 2, autre


@pytest.mark.parametrize("nom, type_", [
    ("Attestation d'assurance Responsabilité Civile", "rc_civile"), ("Attestation RC professionnelle", "rc_civile"),
    ("Attestation d'assurance garantie décennale", "decennale"), ("Attestation d’assurance de responsabilité civile décennale", "decennale"),
    ("Attestation de garantie décennale du fabricant", "autre"), ("Attestation de responsabilité civile du sous-traitant", "autre")])
def test_une_assurance_nommee_au_cahier_du_lot_est_celle_du_coffre(nom, type_):
    """Le règlement et les notes communes les demandent toutes deux : celle du cahier restait « à joindre » à côté de celle du coffre."""
    assert [l.canonical_type for l in plan_checklist([_demande(nom, _piece("autre", nom), lot="lot10")]).lines] == [type_]


def test_la_copie_d_un_certificat_est_ce_certificat():
    lignes = _lignes(*(_demande(n, _piece("qualification", n)) for n in ("Certificat Qualibat 2112", "Carte professionnelle", "La copie de la carte professionnelle")))
    assert [l[1] for l in lignes] == ["Certificat Qualibat 2112, Carte professionnelle"]


@pytest.mark.parametrize("nom, attendu", [
    ("Acte d'engagement distinct de la PSE", "Acte d'engagement distinct pour les prestations supplémentaires (PSE)"),
    ("Acte d'engagement distinct pour les prestations supplémentaires éventuelles (PSE)", "Acte d'engagement distinct pour les prestations supplémentaires (PSE)"),
    ("Acte d’engagement pour chaque PSE", "Acte d'engagement distinct pour les prestations supplémentaires (PSE)"),
    ("Acte d'engagement distinct de l'offre variante", "Acte d'engagement distinct pour la variante"),
    ("Acte d'engagement et annexes, un par lot", None), ("Acte d'engagement (offre de base, PSE et variantes)", None), ("Acte d'engagement ATTRI1", None)])
def test_un_acte_d_engagement_a_part_a_sa_ligne(nom, attendu):
    """Un règlement en veut un second pour chaque prestation supplémentaire, « distinct de l'offre de base » : la ligne de l'acte d'engagement le cachait."""
    a_part = _demande("à part", _piece("acte_engagement", nom, si="autre"), extrait="L'acte d'engagement (document distinct de l'offre de base)")
    lignes = plan_checklist([_demande("AE", _piece("acte_engagement", "Acte d'engagement")), a_part, a_part]).lines
    assert [(l.group, l.canonical_type, l.label, l.si) for l in lignes] == [
        ("completer", "acte_engagement", "Acte d'engagement (AE)", None), *([("fournir", "autre", attendu, "autre")] if attendu else [])]
    assert [l.canonical_type for l in plan_checklist([a_part]).lines] == ["acte_engagement"]        # le seul que le dossier demande : c'est lui


def test_un_renseignement_s_ecrit_dans_le_formulaire():
    """Le numéro SIREN, demandé « dans le dossier de candidature » : une ligne du DC1, aucun fichier ne se joint."""
    siren = _demande("Le SIREN", _piece("autre", "Numéro unique d'identification (SIREN de l'entreprise)"))
    contact = _demande("Le contact", _piece("autre", "Nom et coordonnées professionnelles du représentant du titulaire"))
    dc1 = _demande("Lettre", _piece("dc1"))
    plan = plan_checklist([siren, dc1, contact])
    assert [(l.canonical_type, l.merged_count) for l in plan.lines] == [("dc1", 3)]
    assert len(_lignes(siren, contact)) == 2                                                    # aucun formulaire à remplir : rien ne se perd
    assert len(_lignes(dc1, _demande("x", _piece("autre", "Coordonnées bancaires")), _demande("y", _piece("autre", "Nomenclature du matériel")))) == 3


@pytest.mark.parametrize("texte, nom", [
    ("Liste des travaux des trois dernières années", "Références de travaux (3 dernières années)"),
    ("Travaux exécutés au cours des cinq (5) dernières années", "Références de travaux (5 dernières années)"),
    ("Références de moins de 5 ans", "Références de travaux (5 dernières années)"),
    ("3 références similaires", "Références de travaux"), ("Références de la dernière année", "Références de travaux")])
def test_les_references_disent_la_periode_demandee(texte, nom):
    assert _lignes(_demande(texte, _piece("references")))[0][1] == nom
    assert _lignes(_demande("Des références", _piece("references")), _demande(texte, _piece("references")))[0][1] == nom


@pytest.mark.parametrize("nom, si, attendu", [
    # l'écriture de l'arrêté du 22 mars 2019, reprise par beaucoup de règlements : presque toute société est concernée
    ("Bilans ou extraits de bilans des 3 dernières années", "autre", ("bilans", "Bilans ou extraits de bilans (3 dernières années), si la loi vous oblige à en établir", "depot", None)),
    ("Bilans", None, ("bilans", "Bilans ou extraits de bilans (3 dernières années)", "depot", None)),
    ("Bilans du membre", "groupement", ("autre", "Groupement : pouvoirs et pièces de chaque membre", "depot", "groupement")),
    ("Déclaration du chiffre d'affaires et bilans", None, ("chiffre_affaires", "Chiffre d'affaires (3 derniers exercices)", "depot", None)),
    ("Déclaration du chiffre d'affaires", "autre", ("chiffre_affaires", "Chiffre d'affaires (3 derniers exercices)", "depot", "autre")),
])
def test_des_bilans_ne_sont_pas_un_chiffre_d_affaires(nom, si, attendu):
    """Rangés sous « Chiffre d'affaires », la fiche de l'entreprise y répondait à leur place, et la ligne attendait parmi les facultatives."""
    demande = _demande("Fournir les bilans", _piece("chiffre_affaires", nom, si=si), extrait="Bilans ou extraits de bilans, concernant les trois dernières années")
    assert _lignes(demande) == [attendu]


@pytest.mark.parametrize("nom, type_", [
    ("Bilans ou extraits de bilan des trois dernières années", "bilans"), ("Les extraits de bilans", "bilans"), ("Bilan comptable certifié", "bilans"),
    ("Bilan ou extraits du bilan", "bilans"), ("Bilans et comptes de résultat", "bilans"),
    ("Bilan de Gaz à Effet de Serre (BEGES)", "autre"), ("Bilans carbone", "autre"), ("Bilans thermiques et aérauliques", "autre"),
    ("Bilan de puissance", "autre"), ("Bilans de puissance électrique", "autre"), ("Bilan social", "autre"), ("Note sur les bilans", "autre")])
def test_des_bilans_ranges_sans_code_sont_ceux_de_l_entreprise(nom, type_):
    """L'IA les donne tantôt « chiffre d'affaires », tantôt « autre » : ils attendaient alors parmi les pièces « si concerné »."""
    [ligne] = _lignes(_demande("Fournir les bilans", _piece("autre", nom, si="autre"), extrait="Bilans ou extraits de bilan"))
    assert ligne[0] == type_ and (ligne[3] is None) == (type_ == "bilans")


def test_les_certificats_portent_leurs_noms():
    general = PIECES["qualibat_rge"][1]

    def nom(*noms):
        [ligne] = _lignes(*(_demande(str(n), _piece("qualification", n)) for n in noms))
        return ligne[1]
    assert nom(None) == general and nom(None, "Qualibat 2112") == "Qualibat 2112" == nom("Qualibat 2112", None)
    assert nom("Qualibat 2112", "Qualifelec", "qualibat 2112") == "Qualibat 2112, Qualifelec"
    assert nom("Qualibat", "Qualibat 2112") == "Qualibat 2112"
    assert len(nom(*(f"Certificat numéro {n} de l'organisme" for n in range(40)))) <= 480          # la colonne en garde 490


def test_dix_huit_certificats_se_lisent_tous():
    """Vu sur deux vrais règlements : la liste s'arrêtait au cinquième (« Certificat FNTP… »), alors qu'il faut les dix-huit sous peine d'élimination."""
    fntp = ["5141", "261", "5116", "5121", "3421", "3622", "3642", "346", "6412", "6413", "651", "6721", "681", "7317"]
    noms = [*(f"Certificat FNTP {code}" for code in fntp), "Certificat Qualibat 5121", "Certificat Qualifelec CFMGTI3 mention FO", "Qualification Qualifelec EP TN4",
            "Certificats et qualifications demandés à l'article 9"]
    [ligne] = _lignes(*(_demande(nom, _piece("qualification", nom)) for nom in noms))
    assert ligne[1] == ("Certificats FNTP 261, 3421, 346, 3622, 3642, 5116, 5121, 5141, 6412, 6413, 651, 6721, 681, 7317 ; Qualibat 5121 ; "
                        "Qualifelec CFMGTI3 mention FO, EP TN4")
    [autre] = _lignes(*(_demande(nom, _piece("qualification", nom)) for nom in ("Qualibat 2112", "Qualibat 3211", "Certification amiante (SS3)")))
    assert autre[1] == "Qualibat 2112, Qualibat 3211, Certification amiante (SS3)"


def test_chaque_habilitation_du_personnel_a_sa_ligne():
    """Le Relecq-Kerhuon : AIPR, CATEC et amiante SS3 sur une seule ligne, où se joint un seul fichier."""
    noms = ("Habilitation AIPR ou équivalent", "Habilitation CATEC ou équivalent", "Habilitation amiante SS3 ou équivalent")
    redite = _demande("Fournir les certificats de qualification professionnelle (AIPR, CATEC, amiante SS3) ou des preuves équivalentes.",
                      _piece("qualification", "Certificats de qualification professionnelle"))
    attendues = [("autre", nom, "depot", None) for nom in noms]
    assert _lignes(*(_demande(f"Disposer d'une {nom}", _piece("qualification", nom)) for nom in noms), redite) == attendues
    assert _lignes(*(_demande(nom, _piece("qualification", nom)) for nom in noms[:2]), redite)[2][:2] == ("qualibat_rge", "Certificats de qualification professionnelle")
    sans_les_dire = _demande("Fournir vos certificats de qualification.", _piece("qualification", "Certificats de qualification professionnelle"))
    assert len(_lignes(*(_demande(nom, _piece("qualification", nom)) for nom in noms), sans_les_dire)) == 4


def test_une_habilitation_redite_n_a_qu_une_ligne():
    demandes = [_demande("a", _piece("qualification", "Habilitation AIPR")), _demande("b", _piece("autre", "Attestation AIPR du personnel")),
                _demande("c", _piece("qualification", "Attestation CACES R482"))]
    assert [ligne[:2] for ligne in _lignes(*demandes)] == [("autre", "Habilitation AIPR"), ("caces", "CACES")]


@pytest.mark.parametrize("nom", ["Certificats de qualification professionnelle et titres d'habilitation électrique", "Habilitations AIPR et CATEC",
                                 "Certification amiante (SS3)", "Qualification Qualibat 2112"])
def test_ce_qui_reste_un_certificat_de_l_entreprise(nom):
    assert _lignes(_demande("a", _piece("qualification", nom)))[0][:2] == ("qualibat_rge", nom)


def test_une_note_qui_parle_de_travail_en_hauteur_n_est_pas_une_habilitation():
    demandes = [_demande("a", _piece("qualification", "Habilitation travail en hauteur")),
                _demande("b", _piece("autre", "Note sur la formation au travail en hauteur"))]
    assert len(_lignes(*demandes)) == 2


def test_les_pieces_d_une_autre_entreprise_tiennent_en_une_ligne():
    """Le DC2 du sous-traitant n'est pas celui de l'entreprise : une ligne par cas, jamais comptée comme obligatoire."""
    demandes = [_demande("DC4 par sous-traitant", _piece("dc4", si="sous_traitance")), _demande("DC2 du sous-traitant", _piece("dc2", si="sous_traitance")),
                _demande("Notice du sous-traitant", _piece("autre", "Notice", si="sous_traitance")),
                _demande("Pouvoirs des cotraitants", _piece("pouvoir", si="groupement")), _demande("DC2 de chaque membre", _piece("dc2", si="groupement")),
                _demande("Engagement écrit du tiers", _piece("autre", "Engagement", si="capacites_tiers")), _demande("Mon DC2", _piece("dc2"))]
    assert _lignes(*demandes) == [
        ("dc4", "Déclaration de sous-traitance (DC4), avec les pièces du sous-traitant : déclaration du candidat (DC2), notice", "depot", "sous_traitance"),
        ("autre", "Groupement : pouvoirs et pièces de chaque membre", "depot", "groupement"),
        ("autre", "Engagement et pièces de l’entreprise dont vous utilisez les moyens", "depot", "capacites_tiers"),
        ("dc2", PIECES["dc2"][1], "depot", None)]


def test_la_ligne_du_dc4_nomme_les_pieces_du_sous_traitant():
    """Un règlement les énumère, la ligne ne disait que « DC4 » : l'entreprise les découvrait au dépôt. Le formulaire porte déjà ses déclarations."""
    def demande(type_, nom, **plus):
        return _demande(nom, _piece(type_, nom, si="sous_traitance", **plus))
    [(_, dit, *_)] = _lignes(
        demande("dc4", "Acte spécial (ATTRI2)"), demande("rib", "RIB du sous-traitant"), demande("kbis", "Extrait Kbis du sous-traitant"), demande("rib", "Relevé bancaire"),
        demande("memoire_technique", "CV et qualifications des sous-traitants proposés"), demande("autre", "Capacités financières du sous-traitant"),
        demande("declaration_honneur", "Déclaration du sous-traitant"), demande("autre", "Attestation sur l'honneur du sous-traitant (casier judiciaire)"),
        demande("urssaf", "Attestation du sous-traitant", quand="attribution"))
    assert dit == ("Déclaration de sous-traitance (DC4), avec les pièces du sous-traitant : RIB, extrait Kbis, CV et qualifications, capacités financières")
    assert [l[1] for l in _lignes(demande("dc4", "DC4"))] == ["Déclaration de sous-traitance (DC4)"]


def test_le_dc1_porte_la_declaration_sur_l_honneur():
    """Le DC1 est lui-même cette déclaration : une seule ligne ; laissé au choix, il devient la pièce qui la porte."""
    honneur = _demande("Déclaration sur l'honneur", _piece("declaration_honneur"))
    dc1 = PIECES["dc1"][1] + ", déclaration sur l’honneur comprise"
    assert _lignes(_demande("Lettre", _piece("dc1")), honneur) == [("dc1", dc1, "depot", None)]
    assert _lignes(honneur, _demande("Un DC1 peut servir", _piece("dc1", si="au_choix"))) == [("dc1", dc1, "depot", None)]
    assert [l[0] for l in _lignes(honneur, _demande("DC1 du mandataire", _piece("dc1", quand="attribution")))] == ["declaration_honneur", "dc1"]
    # le modèle que l'acheteur joint, trouvé par les seuls mots-clés, reste une pièce à part
    seule = _demande("Compléter la déclaration sur l'honneur (modèle joint)")
    assert [l[0] for l in _lignes(_demande("Lettre", _piece("dc1")), seule)] == ["dc1", "declaration_honneur"]


def test_le_dume_remplace_les_formulaires():
    dume, honneur = _demande("Un DUME", _piece("dume")), _demande("Déclaration sur l'honneur", _piece("declaration_honneur"))
    remplace = ("dume", "DUME, à la place des formulaires DC1 et DC2", "depot", "au_choix")
    assert _lignes(dume, _demande("Déclaration", _piece("dc2"))) == [remplace, ("dc2", PIECES["dc2"][1], "depot", None)]
    assert _lignes(dume) == [("dume", "DUME", "depot", None)]
    assert _lignes(dume, honneur) == [("dume", "DUME, déclaration sur l’honneur comprise", "depot", None)]
    assert _lignes(_demande("Lettre", _piece("dc1")), dume, honneur)[0][1].endswith("déclaration sur l’honneur comprise")


def test_un_dume_ou_a_defaut_les_formulaires_il_en_faut_un():
    """Vu sur un vrai règlement (« produire le DUME, qui peut être remplacé par les formulaires DC1 et DC2 ») : les trois étaient facultatifs."""
    dc1, dc2 = _demande("Lettre", _piece("dc1", si="au_choix")), _demande("Déclaration", _piece("dc2", si="au_choix"))
    a_remettre = [("dc1", "depot", None), ("dc2", "depot", None), ("dume", "depot", "au_choix")]
    for dume in (_demande("Un DUME", _piece("dume")), _demande("Un DUME", _piece("dume", si="au_choix"))):
        assert sorted((l[0], *l[2:]) for l in _lignes(dume, dc1, dc2)) == a_remettre
    # un seul des deux est au choix, à côté d'un DUME qui l'est aussi : le règlement le dit facultatif, il le reste
    obligatoire = _demande("Lettre", _piece("dc1"))
    assert sorted((l[0], *l[2:]) for l in _lignes(_demande("Un DUME", _piece("dume", si="au_choix")), obligatoire, dc2)) == [
        ("dc1", "depot", None), ("dc2", "depot", "au_choix"), ("dume", "depot", "au_choix")]
    assert _lignes(dc1, dc2)[0][3] == "au_choix"                 # sans DUME, rien ne change


def test_le_document_de_candidature_de_l_acheteur_passe_avant_les_formulaires_du_ministere():
    """Vu sur un vrai règlement : « les candidats peuvent utiliser le Document unique de candidature joint », « le DUME », « les formulaires DC1
    et DC2 ». Les quatre étaient à remplir."""
    propre = _demande("Le DUC joint", _piece("autre", "Document unique de candidature"))
    dc1, dc2, dume = (_demande(nom, _piece(nom, si="au_choix")) for nom in ("dc1", "dc2", "dume"))
    honneur = _demande("Déclaration sur l'honneur", _piece("declaration_honneur"))
    lignes = {l[0]: l[1:] for l in _lignes(propre, dc1, dc2, dume, honneur)}
    assert lignes["autre"] == ("Document unique de candidature, déclaration sur l’honneur comprise", "depot", None)
    assert {type_: ligne[2] for type_, ligne in lignes.items() if type_ != "autre"} == dict.fromkeys(("dc1", "dc2", "dume"), "au_choix")
    assert all(ligne[0].endswith(", à la place du document de candidature de l’acheteur") for type_, ligne in lignes.items() if type_ != "autre")
    facultatif = _demande("Le DUC joint", _piece("autre", "Formulaire de candidature", si="au_choix"))
    assert [l[3] for l in _lignes(facultatif, dc1) if l[0] == "autre"] == [None]                  # l'un ou l'autre, mais il en faut un
    # exigés à côté du sien, ou un dossier qui n'est pas un formulaire : rien ne change
    exige = _demande("Lettre", _piece("dc1"))
    assert [l[1:] for l in _lignes(propre, exige)] == [l for un in (propre, exige) for l in [x[1:] for x in _lignes(un)]]
    dossier = _demande("Le dossier", _piece("autre", "Dossier de candidature"))
    assert not any("à la place" in l[1] for l in _lignes(dossier, dc1, dc2))


def test_ce_que_le_memoire_comprend_n_est_pas_une_piece_de_plus():
    """« Le mémoire technique comprenant : la note environnementale », puis « critère jugé sur la note environnementale » : une seule pièce."""
    memoire, dedans = _demande("Le mémoire", _piece("memoire_technique")), _demande("Il comprend", _piece("memoire_technique", "Note environnementale"))
    seule = _demande("Le critère", _piece("autre", "Note environnementale"))
    assert [l[0] for l in _lignes(memoire, dedans, seule)] == ["memoire_technique"]
    assert "Note environnementale" in [l[1] for l in _lignes(memoire, seule)]                        # rien ne la dit dans le mémoire
    ailleurs = _demande("Le certificat", _piece("autre", "Note environnementale", quand="attribution"))
    assert len(_lignes(memoire, dedans, ailleurs)) == 2


def test_la_liste_des_marques_que_le_memoire_comprend_n_est_pas_demandee_a_part():
    """« La liste des fabricants et matériaux retenus » dans la note technique ; au cahier, « fournir les marques, types et caractéristiques des
    matériaux proposés » : la même liste. Un tableau de l'acheteur à compléter reste une pièce."""
    memoire, liste = _demande("La note", _piece("memoire_technique")), _demande("Elle précise", _piece("memoire_technique", "Liste des fabricants et matériaux retenus"))
    marques = _demande("Avec l'offre", _piece("autre", "Marques, types et caractéristiques des matériels et matériaux proposés"))
    assert [l[0] for l in _lignes(memoire, liste, marques)] == ["memoire_technique"]
    planning = _demande("Elle comprend", _piece("memoire_technique", "Planning prévisionnel"))
    assert len(_lignes(memoire, marques)) == len(_lignes(memoire, planning, marques)) == 2           # rien ne la dit dans le mémoire
    annexe = _demande("L'annexe", _piece("autre", "Annexe matériaux du CCTP complétée (marques et types de produits)"))
    assert len(_lignes(memoire, liste, annexe)) == 2


def test_une_traduction_se_demande_une_fois():
    """Celle des offres à un article du règlement, celle des justificatifs à un autre."""
    noms = ("Traduction en français", "Traduction en français des justificatifs en langue étrangère", "Traduction certifiée en français")
    assert [l[1] for l in _lignes(*(_demande(nom, _piece("autre", nom, si="autre")) for nom in noms))] == ["Traduction en français"]


def test_la_preuve_d_une_qualification_exigee_n_est_pas_facultative():
    """« Justifier de la qualification Qualibat 2181 ou équivalent, par tout moyen », sous « minima exigés » : l'écran la disait facultative."""
    def ligne(nom, priorite):
        demande = _demande(f"Justifier : {nom}", _piece("qualification", nom, si="au_choix"))
        return _lignes(SimpleNamespace(**vars(demande), priority=priorite))[0][1:]
    assert ligne("Certificat QUALIBAT 2181 ou équivalent", "obligatoire") == ("Certificat QUALIBAT 2181 ou équivalent", "depot", None)
    assert ligne("Qualibat 2181", "obligatoire") == ("Qualibat 2181, ou équivalent", "depot", None)
    assert ligne("Certificats de qualification", "souhaitée") == ("Certificats de qualification", "depot", "au_choix")


@pytest.mark.parametrize("nom, types, signe", [
    ("Cahier des clauses administratives particulières (CCAP)", ("ccap", "ccp"), False), ("Le CCTP et ses annexes", ("cctp", "ccp"), False),
    ("C.C.A.P. daté et signé", ("ccap", "ccp"), True), ("CCAP avec la mention « Lu et approuvé »", ("ccap", "ccp"), True),
    ("Cahier des clauses techniques particulières, paraphé à chaque page", ("cctp", "ccp"), True),
    ("CCAP (signature non demandée)", ("ccap", "ccp"), False),
    ("CCP", ("ccap", "cctp", "ccp"), False), ("Cahiers des charges", ("ccap", "cctp", "ccp"), False),
    ("CCAG Travaux", (), False), ("Cahier des clauses administratives générales", (), False),
    ("Attestations d'assurance reprises dans le CCAP", None, False), ("Note d'accès au chantier", None, False)])
def test_le_cahier_de_l_acheteur_se_reconnait_a_son_nom(nom, types, signe):
    """« Attestations d'assurance reprises dans le CCAP », demandées à un vrai marché, passaient pour le CCAP et devenaient facultatives."""
    assert (types_demandes(nom), a_signer(nom)) == (types, signe)
    assert classer(_demande("x", _piece("autre", nom))).canonical_type == ("autre" if types is None else "cahier")


@pytest.mark.parametrize("extrait, signe", [
    ("L'acte d'engagement daté et signé, le CCAP, le CCTP", False), ("Le CCAP daté et signé ; le CCTP", True), ("Lu et approuvé", True),
    ("Le CCAP sera signé par l'attributaire", False), ("Le CCTP ; le mémoire technique signé", False), (None, False)])
def test_l_extrait_dit_si_le_cahier_se_rend_signe(extrait, signe):
    assert a_signer("CCAP", extrait) is signe


def test_rien_ne_se_perd():
    demandes = [_demande("Remettre avant midi", RIEN), _demande("DC1", _piece("dc1")), _demande("Honneur", _piece("declaration_honneur")),
                _demande("Déposer l'offre sur la plateforme")]
    plan = plan_checklist(demandes)
    assert sum(l.merged_count for l in plan.lines) + len(plan.excluded) == len(demandes) and len(plan.excluded) == 2


def test_une_piece_d_un_lot_rejoint_celle_de_tous():
    assert len(_lignes(_demande("DC1", _piece("dc1")), _demande("DC1 du lot", _piece("dc1"), lot="lot2"))) == 1
    assert len(_lignes(_demande("Fiche", _piece("autre", "Fiche technique")), _demande("Fiche du lot", _piece("autre", "Fiche technique"), lot="lot2"))) == 1


# ── Quand et à quelle condition ───────────────────────────────────────────────

@pytest.mark.parametrize("quand, condition, extrait, attendu", [
    ("depot", None, "Si le candidat le souhaite, l'attributaire remettra", ("obligatoire", "depot")),       # l'analyse a lu le passage entier
    ("attribution", None, "joindre à l'offre", ("obligatoire", "attribution")),
    ("depot", "au_choix", None, ("facultatif", "depot")), ("depot", "groupement", None, ("si_concerne", "depot")),
    ("depot", "autre", None, ("si_concerne", "depot")),
    (None, None, "En cas de groupement, un pouvoir est joint", ("si_concerne", "depot")),                   # liste d'avant : l'extrait
    (None, None, None, ("obligatoire", "depot")),
])
def test_l_obligation_et_le_moment(quand, condition, extrait, attendu):
    ligne = SimpleNamespace(document_type_required="pouvoir", quand=quand, condition=condition, source_in_rc=extrait)
    assert (lire_obligation(ligne), lire_phase(ligne)) == attendu


# ── De l'analyse à la liste ───────────────────────────────────────────────────

def test_l_analyse_ecrit_les_pieces_et_la_liste_les_suit(client, ao, monkeypatch, test_org):  # noqa: F811
    def lue(texte, categorie="candidature", **plus):
        return {"exigence": texte, "source_document": "RC", "source_excerpt": texte, "category": categorie, **plus}
    reponse = {"requirements": [
        lue("Lettre de candidature", piece={"type": "dc1", "nom": "Lettre", "quand": "depot", "si": None}),
        lue("Remettre l'offre avant midi avec l'attestation URSSAF en tête", "offre", piece=None),
        lue("Extrait Kbis de l'attributaire", piece={"type": "kbis", "quand": "attribution"}),
        lue("La note environnementale est jugée sur 10 points", "criteres_notation", piece={"type": "autre", "nom": "Note environnementale"}),
        lue("Le prix compte pour 40 %", "criteres_notation", piece=None),
        lue("Lot 1 : justifier d'une qualification", piece={"type": "qualification", "nom": "Qualibat 2112"}),
        lue("Un pouvoir, le cas échéant", piece={"type": "pouvoir", "si": "autre"}),
        lue("Fournir le DC2")], "criteres_jugement": [], "infos_marche": {}}
    monkeypatch.setattr(client_du_sdk, "REPONSE", json.dumps(reponse))
    monkeypatch.setattr(dce_analyzer.anthropic, "Anthropic", lambda **_kw: client_du_sdk.FauxClient())
    monkeypatch.setattr(analysis, "DCEAnalyzer", DCEAnalyzer)
    _analyser(client, "lot1")
    ao.expire_all()
    ecrites = {e.exigence_text: e.piece for e in ao.query(ComplianceItem).filter_by(project_id=AO)}
    assert ecrites["Lettre de candidature"] == _piece("dc1", "Lettre") and ecrites["Le prix compte pour 40 %"] == RIEN and ecrites["Fournir le DC2"] is None
    assert ao.query(ComplianceItem).filter(ComplianceItem.project_id == AO, ComplianceItem.piece.is_(None)).count() == 1    # un vrai NULL
    generate_checklist_from_db(ao, AO, test_org.id)
    ao.commit()
    lignes = {l.details: (l.quand, l.condition, l.lot) for l in ao.query(ChecklistItem).filter_by(project_id=AO)}
    assert lignes == {PIECES["dc1"][1]: ("depot", None, None), PIECES["dc2"][1]: (None, None, None), PIECES["kbis"][1]: ("attribution", None, None),
                      "Note environnementale": ("depot", None, None), PIECES["pouvoir"][1]: ("depot", "autre", None),
                      "Qualibat 2112": ("depot", None, "lot1")}
    rendues = {l["details"]: (l["obligation"], l["phase"], "condition" in l) for l in client.get(f"/api/projects/{AO}/checklist").json()}
    assert rendues[PIECES["kbis"][1]] == ("obligatoire", "attribution", False)
    assert rendues[PIECES["pouvoir"][1]] == ("si_concerne", "depot", False)


def test_les_modifications_que_l_entreprise_propose_ne_sont_dues_que_par_elle():
    """Salle de sports, janvier 2027 : le cahier d'un lot veut « une note explicative jointe à son offre » à qui le modifie ; la liste la
    demandait à tous, deux fois, à côté de deux « plans de (ses) prescriptions environnementales »."""
    def exigence(nom, page):
        return SimpleNamespace(exigence_text=f"Joindre : {nom}", lot="lot2", source_excerpt=nom, source_document="CCTP.pdf", source_page=page, category="offre",
                               piece=piece_lue({"type": "autre", "nom": nom, "quand": "depot", "si": None}))
    lignes = plan_checklist([exigence(nom, n) for n, nom in enumerate((
        "Note explicative des modifications ou compléments au dossier", "Modifications ou compléments proposés avec justifications",
        "Plan de ses prescriptions environnementales", "Plan de prescriptions environnementales", "Attestation de non modification du DPGF"), 1)]).lines
    assert [(l.label, l.si) for l in lignes] == [("Note explicative des modifications ou compléments au dossier", "autre"),
                                                 ("Plan de ses prescriptions environnementales", None), ("Attestation de non modification du DPGF", None)]


# ── Les colonnes ──────────────────────────────────────────────────────────────

def test_la_migration_0052_ajoute_puis_retire_les_colonnes(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0052", Path(__file__).resolve().parents[1] / "alembic/versions/0052_pieces_demandees.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def colonnes():
        return {(table, c["name"]): (str(c["type"]), c["nullable"]) for table in ("compliance_items", "checklist_items")
                for c in sa.inspect(moteur).get_columns(table)}
    du_modele = colonnes()
    jouer(m.downgrade), jouer(m.downgrade)
    assert set(du_modele) - set(colonnes()) == {("compliance_items", "piece"), ("checklist_items", "quand"), ("checklist_items", "condition")}
    jouer(m.upgrade), jouer(m.upgrade)
    assert colonnes() == du_modele


def test_un_certificat_nomme_par_son_intitule_a_sa_ligne():
    """Deux certificats de paysagiste et un Qualibat tenaient sur une ligne, que la Qualibat du coffre-fort suffisait à remplir."""
    def ligne(nom, **quoi):
        return _demande(f"Fournir : {nom}", _piece("qualification", nom, **quoi))
    creation, entretien, qualibat = ("Certificat Aménagements paysagers - confirmé ou équivalent", "Certificat « Entretien d'espaces verts confirmé »", "Qualibat 4411")
    assert _lignes(*map(ligne, (creation, entretien, qualibat))) == [
        ("autre", creation, "depot", None), ("autre", entretien, "depot", None), ("qualibat_rge", qualibat, "depot", None)]
    assert _lignes(ligne("Certificats de qualification professionnelle"), ligne("Certificats FNTP 5121"))[0][0] == "qualibat_rge"
    exigee = ligne("Certificat Aménagements paysagers", si="au_choix")                # la preuve est exigée, son nom au choix
    assert _lignes(SimpleNamespace(**vars(exigee), priority="obligatoire")) == [("autre", "Certificat Aménagements paysagers, ou équivalent", "depot", None)]


@pytest.mark.parametrize("phrase, extrait, condition", [
    ("Dans le cas où il s'agit de terres stockées avant le marché, un rapport détaillé doit faire partie de la proposition.", "un rapport détaillé doit faire partie", "autre"),
    ("Si des terres sont apportées, le candidat joint un rapport détaillé à son offre.", "le candidat joint un rapport détaillé", "autre"),
    ("Le candidat joint un rapport détaillé à son offre, si possible illustré.", "un rapport détaillé à son offre", None),
    ("Dans le cas où l'entreprise le souhaite. Un rapport détaillé est joint à son offre, avec ses photos.", "Un rapport détaillé est joint", None),
])
def test_la_condition_qui_ouvre_la_phrase_vaut_pour_la_piece(db_session, test_org, phrase, extrait, condition):
    """L'extrait de l'analyse commençait après « Dans le cas où » : une pièce demandée à quelques-uns manquait au dossier de tous."""
    db_session.add(Project(id="p-cond", organization_id=test_org.id, name="AO"))
    db_session.add(ProjectDocument(id="cctp-cond", project_id="p-cond", file_name="CCTP.pdf", file_url="/uploads/projects/p-cond/CCTP.pdf", type="cctp",
                                   extracted_text=f"4.2 - Terres\nLes terres sont analysées.\n{phrase}\n4.3 - Semis\nLe semis se fait au printemps."))
    db_session.add(ComplianceItem(project_id="p-cond", exigence_text="Joindre un rapport détaillé sur les terres", category="offre", priority="obligatoire",
                                  status="non_couvert", lot="_commun", source_document="CCTP.pdf", source_page=1, source_excerpt=extrait,
                                  piece=_piece("autre", "Rapport détaillé sur les terres")))
    db_session.commit()
    generate_checklist_from_db(db_session, "p-cond", test_org.id)
    [ligne] = [l for l in db_session.query(ChecklistItem).filter_by(project_id="p-cond") if "Rapport" in l.details]
    assert (ligne.condition, lire_obligation(ligne)) == (condition, "si_concerne" if condition else "obligatoire")
