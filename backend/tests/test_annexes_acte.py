"""Treizième vrai dossier (Lormont) : la liste demandait un fichier pour chaque annexe de l'acte d'engagement, deux y étaient déjà écrites."""
import uuid

import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from services.annexes_acte import avec_les_annexes, numero_du_fichier
from services.checklist_builder import generate_checklist_from_db
from services.checklist_typology import ChecklistLine

CORPS = "Le titulaire tient secrètes les informations dont il a connaissance pendant le chantier. " * 4
ACTE = (f"ACTE D'ENGAGEMENT\nLe titulaire respecte l'annexe 3 à l'acte d'engagement.\nANNEXE 1 – CLAUSE DE CONFIDENTIALITÉ\n{CORPS}\n"
        f"ANNEXE 2 – CLAUSE RGPD\n{CORPS}\nANNEXE 4 – RÉPARTITION\nVoir document joint.")
LIVRET = "Livret de sécurité. Les intervenants portent leur badge. " * 5


def _ligne(label, type_="autre", groupe="fournir", **plus):
    return ChecklistLine(None, groupe, type_, label, "", plus.pop("source_excerpt", None), **plus)


class _Piece:
    def __init__(self, id, file_name, extracted_text, type="acte_engagement_template"):
        self.id, self.file_name, self.extracted_text, self.type = id, file_name, extracted_text, type


AE = _ligne("Acte d'engagement (AE)", "acte_engagement", "completer", trame_id="ae")


def _lire(*labels, pieces=(), acte=ACTE):
    rendues = avec_les_annexes([AE, *map(_ligne, labels)], [_Piece("ae", "AE.docx", acte), *pieces])
    return [(l.label, l.group, l.canonical_type, l.trame_id) for l in rendues]


def test_les_annexes_ecrites_dans_l_acte_partent_avec_lui():
    assert _lire("Annexe 1 à l'AE : clause de confidentialité", "Annexe n° 2 de l'acte d'engagement : clause RGPD") == [
        ("Acte d'engagement (AE), annexes 1 et 2 comprises", "completer", "acte_engagement", "ae")]
    assert _lire("Annexe 2 à l'AE")[0][0] == "Acte d'engagement (AE), annexe 2 comprise"


@pytest.mark.parametrize("label", [
    "Annexe 1 à l'AE : clause RGPD",                     # le même numéro, une autre annexe
    "Annexe 4 à l'AE : répartition des prestations",     # l'acte n'en a que le titre
    "Annexe 3 à l'AE : livret de sécurité",              # l'acte la cite sans la porter
    "Annexe 1 du CCAP : clause de confidentialité",
    "Clause de confidentialité",
])
def test_un_doute_laisse_la_ligne(label):
    assert _lire(label) == [("Acte d'engagement (AE)", "completer", "acte_engagement", "ae"), (label, "fournir", "autre", None)]


# ─── Trente-neuvième dossier : nommée par son titre, au règlement et au volet social, jamais par son numéro ────────────────────

SOCIAL = f"ACTE D'ENGAGEMENT\nANNEXE N° 1 : DÉSIGNATION DES CO-TRAITANTS\n{CORPS}\nANNEXE N° 2 : ACTION D’INSERTION PROFESSIONNELLE\n{CORPS}"


def test_une_annexe_nommee_par_son_titre_part_aussi_avec_l_acte():
    """La même feuille était demandée deux fois, à joindre, alors que l'acte d'engagement la porte."""
    assert _lire("Annexe insertion « Action d'insertion professionnelle »",
                 "Annexe à l'acte d'engagement « Action d’insertion professionnelle obligatoire »", acte=SOCIAL) == [
        ("Acte d'engagement (AE), annexe 2 comprise", "completer", "acte_engagement", "ae")]


@pytest.mark.parametrize("label", [
    "Conditions d'exécution de l'action d'insertion professionnelle",                      # une autre feuille, sans le mot « annexe »
    "Annexe « Conditions d'exécution de l'action d'insertion professionnelle »",           # … ou avec
    "Annexe au CCAP « Action d'insertion professionnelle »",
    "Annexe « Action »",
    "Annexe insertion",
])
def test_un_titre_qui_n_est_pas_le_sien_laisse_la_ligne(label):
    assert len(_lire(label, acte=SOCIAL)) == 2


def test_un_titre_d_un_seul_mot_ne_designe_pas_une_annexe():
    assert len(_lire("Annexe « Charte d'insertion »", acte=SOCIAL.replace("ACTION D’INSERTION PROFESSIONNELLE", "INSERTION"))) == 2


def test_le_sommaire_de_l_acte_n_est_pas_son_annexe():
    acte = f"Sommaire\nANNEXE 1 : CLAUSE DE CONFIDENTIALITÉ\t13\nANNEXE 2 : RGPD ........ 14\n{CORPS}"
    assert len(_lire("Annexe 1 à l'AE : clause de confidentialité", acte=acte)) == 2


def test_deux_actes_un_par_lot_doivent_la_porter_tous():
    lignes = [AE, _ligne("Acte d'engagement (AE)", "acte_engagement", "completer", trame_id="ae2"), _ligne("Annexe 1 à l'AE : clause de confidentialité")]
    porte, sans = _Piece("ae", "AE1.docx", ACTE), _Piece("ae2", "AE2.docx", "ACTE D'ENGAGEMENT du lot 2")
    assert len(avec_les_annexes(lignes, [porte, sans])) == 3
    assert len(avec_les_annexes(lignes, [porte, _Piece("ae2", "AE2.docx", ACTE)])) == 2


TABLEAU = "Poste Désignation Nbre Prix unitaire HT Prix total HT\n" + "Dépose et évacuation de l'étanchéité 1\n" * 8 + "Montant total HT\n"
CCAP = ("Cahier des clauses administratives particulières\nANNEXE 1 Bordereau des prix et délais\nANNEXE 2 Règles de conduite\n1.1 Documents\n"
        f"Annexe 1 : bordereau des prix et délais\nAnnexe 2 : règles de conduite\n{CORPS}\nANNEXE 1\nBordereau des prix et délais\n{TABLEAU}"
        f"ANNEXE 2\nREGLES DE CONDUITE\nN° EXIGENCES CONTRACTUELLES\nDE CONDUITE\n{CORPS}")


def _prix(type_, extrait, document="RC.pdf", **plus):
    return _ligne(type_.upper(), type_, "workflow", source_excerpt=extrait, source_document=document, **plus)


def _du_ccap(*lignes, texte=CCAP, type_="ccap"):
    rendues = avec_les_annexes([AE, *lignes], [_Piece("ae", "CCAP.pdf", texte, type_)])
    return [l.label for l in rendues]


def test_le_ccap_qui_vaut_acte_porte_ses_annexes_et_son_tableau_de_prix():
    """Vingt et unième vrai dossier : cinq lignes à joindre pour un seul fichier à rendre, et « aucune trame repérée » pour les prix."""
    assert _du_ccap(
        _prix("bpu", "Annexe 1 : bordereau des prix et délais", "CCAP.pdf"), _prix("dpgf", "Le DPGF est en annexe 1 du CCAP", "questions-reponses.pdf"),
        _ligne("Annexe 2 du CCAP : Règles de conduite"), _ligne("Exigences contractuelles de conduite", source_document="CCAP.pdf"),
    ) == ["Acte d'engagement (AE), annexes 1 (tableau des prix) et 2 comprises"]


@pytest.mark.parametrize("ligne", [
    _prix("dpgf", "Le candidat remet sa DPGF"),                                              # rien ne dit qu'elle est dans le CCAP
    _prix("dpgf", "Annexe 1 : décomposition du prix"),                                       # l'annexe 1 du règlement
    _prix("dpgf", "La DPGF figure en annexe 2 du CCAP"),                                     # l'annexe 2 n'est pas un tableau de prix
    _prix("dpgf", "La DPGF est en annexe 1 du CCAP", trame_id="dpgf"),                       # l'acheteur l'a donnée à part
    _ligne("Exigences contractuelles de conduite", source_document="RC.pdf"),
    _ligne("Attestation de formation", source_document="CCAP.pdf"), _ligne("Exigences", source_document="CCAP.pdf"),
])
def test_dans_le_doute_la_ligne_du_ccap_reste(ligne):
    assert _du_ccap(ligne) == ["Acte d'engagement (AE)", ligne.label]


def test_l_annexe_du_ccap_ne_se_lit_pas_dans_un_acte_a_part_ni_sans_ses_colonnes():
    demande = _prix("dpgf", "La DPGF est en annexe 1 du CCAP")
    assert len(_du_ccap(demande, type_="acte_engagement_template")) == 2
    assert len(_du_ccap(demande, texte=CCAP.replace(TABLEAU, f"Le candidat joint son propre bordereau. {CORPS}"))) == 2
    assert len(_du_ccap(_prix("dpgf", "Annexe 1 à l'acte d'engagement : DPGF"), type_="acte_engagement_template")) == 1


def test_l_annexe_donnee_a_part_part_telle_quelle_ou_se_remplit():
    label = "Annexe 3 à l'AE : livret de sécurité du prestataire"
    nom = "Annexe 3 AE - Livret sécurité v2.pdf"
    assert _lire(label, pieces=[_Piece("l", nom, LIVRET)])[1] == (label, "completer", "cahier", "l")
    assert _lire(label, pieces=[_Piece("l", nom, LIVRET + "\nDate et signature du prestataire")])[1] == (label, "completer", "autre", "l")
    assert _lire(label, pieces=[_Piece("l", "Annexe 3 AE.docx", LIVRET)])[1] == (label, "completer", "autre", "l")
    assert _lire(label, pieces=[_Piece("l", nom, LIVRET), _Piece("m", nom, LIVRET)])[1][3] is None        # laquelle ?


def test_le_numero_se_lit_dans_le_nom_du_fichier():
    assert numero_du_fichier("Annexe 3 AE - Livret.pdf") == "3"
    assert numero_du_fichier("AE_annexe_n°2_acte_d'engagement.docx") == "2"
    assert [numero_du_fichier(n) for n in ("Annexe 3 CCTP_NOTICE.pdf", "12. Annexe AE DC4.docx", "Annexe 1 aéraulique.pdf")] == [None] * 3


def test_la_liste_du_dossier(db_session, test_org):
    db, projet = db_session, Project(id=str(uuid.uuid4()), organization_id=test_org.id, name="Soins")
    db.add(projet)
    db.flush()
    livret = str(uuid.uuid4())
    for id_, type_, nom, texte in ((str(uuid.uuid4()), "acte_engagement_template", "AE.docx", ACTE), (livret, "autre", "Annexe 3 AE - Livret.pdf", LIVRET)):
        db.add(ProjectDocument(id=id_, project_id=projet.id, type=type_, file_name=nom, file_url=f"/x/{nom}", extracted_text=texte))
    demandes = (("acte_engagement", None), ("autre", "Annexe 1 à l'AE : clause de confidentialité"), ("autre", "Annexe 2 à l'AE : clause RGPD"),
                ("autre", "Annexe 3 à l'AE : livret de sécurité"))
    for type_, nom in demandes:
        db.add(ComplianceItem(project_id=projet.id, exigence_text=nom or "Remettre l'acte d'engagement", category="offre", source_excerpt=nom,
                              source_document="RC.pdf", piece={"type": type_, "nom": nom, "quand": "depot", "si": None}))
    db.commit()
    generate_checklist_from_db(db, projet.id, test_org.id)
    lignes = db.query(ChecklistItem).filter(ChecklistItem.project_id == projet.id).order_by(ChecklistItem.rc_position).all()
    assert [(l.document_type_required, l.details, l.status) for l in lignes] == [
        ("acte_engagement_template", "Acte d'engagement (AE), annexes 1 et 2 comprises", "manquant"),
        ("cahier", "Annexe 3 à l'AE : livret de sécurité", "present")]
    assert lignes[1].template_project_doc_id == livret
