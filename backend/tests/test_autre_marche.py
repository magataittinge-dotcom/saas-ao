"""Un DC1, un DC2 ou un acte d'engagement repris d'un marché précédent (``services/autre_marche.py``). Textes inventés."""
import pytest
from docx import Document

from models.project import Project, ProjectDocument
from services import autre_marche as am
from services import formulaires_remplis
from services.montant_offre import ACTE

MOTS = am.mots_de(["Ville de Chantemerle, aménagement de la place du marché, Hôtel de ville, 24000 Périgueux. " + " ".join(f"mot{a}{b}{c}xyz" for a in "abcdef" for b in "abcdef" for c in "abcdef")])
MARCHE = am.Marche("Ville de Chantemerle", "1", MOTS)


def _dc1(acheteur, lot="01", lots="……………"):
    return ("Lettre de candidature\nA - Identification de l’acheteur\n(Reprendre le contenu de la mention figurant dans l’avis ;\ndans tous les cas, le numéro suffit.)\n"
            f"{acheteur}\nB - Objet de la consultation\nTravaux de Montfleury\nC - Objet de la candidature\n(Cocher la case correspondante.)\npour tous les lots de la procédure ;\n"
            f"pour le lot n°{lot} ou les lots n°{lots} de la procédure de passation du marché public\nD - Présentation du candidat\nVoirie Exemple, lot n° 9\n")


@pytest.mark.parametrize("acheteur", ["Ville de Montfleury", "Commune de Montfleury\n35300 MONTFLEURY", "Mairie : Hôtel de ville\nMontfleury"])
@pytest.mark.parametrize("type_", am.DC)
def test_l_acheteur_d_avant_se_dit(acheteur, type_):
    motif = am.motif(_dc1(acheteur), type_, MARCHE)
    assert motif.startswith("L’acheteur écrit en tête de ce formulaire, « ") and "ontfleury" in motif
    assert "n’est nommé nulle part dans ce dossier (acheteur : Ville de Chantemerle) : vérifiez que ce formulaire ne vient pas d’un marché précédent." in motif


@pytest.mark.parametrize("acheteur", [
    "Ville de Chantemerle", "COMMUNE DE CHANTEMERLE (Dordogne)", "Mairie, Périgueux",                 # écrit quelque part dans le dossier reçu
    "", "La mairie", "CCPL", "Le maître d’ouvrage public"])                                            # rien, un nom commun, un sigle : rien ne le distingue
def test_dans_le_doute_rien(acheteur):
    assert am.motif(_dc1(acheteur), "dc1_template", MARCHE) is None


def test_un_dossier_sans_texte_ne_prouve_rien():
    assert am.motif(_dc1("Ville de Montfleury"), "dc1_template", MARCHE._replace(mots=frozenset({"chantemerle"}))) is None
    assert am.motif(None, "dc1_template", MARCHE) is None and am.motif(_dc1("Ville de Montfleury"), "attestation_visite", MARCHE) is None
    sans_acheteur = am.motif(_dc1("Ville de Montfleury"), "dc1_template", MARCHE._replace(acheteur=""))
    assert "n’est nommé nulle part dans ce dossier : vérifiez" in sans_acheteur


@pytest.mark.parametrize("lot, lots, motif", [
    ("2", "…………", "Ce formulaire nomme le lot 2, et vous préparez ici le lot 1 : vérifiez la rubrique C."),
    ("……", "2 et 3", "Ce formulaire nomme les lots 2 et 3, et vous préparez ici le lot 1 : vérifiez la rubrique C."),
    ("01", "……", None), ("……", "1, 2 et 3", None), ("……", "1 à 4", None), ("……", "3 / 1", None), ("1a", "……", None), ("……", "……", None)])
def test_le_lot_coche_n_est_pas_celui_qu_on_prepare(lot, lots, motif):
    assert am.motif(_dc1("Ville de Chantemerle", lot, lots), "dc1_template", MARCHE) == motif
    assert am.motif(_dc1("Ville de Chantemerle", lot, lots), "dc1_template", MARCHE._replace(lot="")) is None


def test_l_acte_d_un_autre_marche():
    vierge = "ACTE D'ENGAGEMENT\nVille de Chantemerle\nMontant : ………"
    assert am.motif("Acte d'engagement\nVille de Montfleury\n12 000 euros", ACTE, MARCHE, trame=vierge) == (
        "Ce fichier ne nomme pas l’acheteur, Ville de Chantemerle : vérifiez que c’est bien l’acte d’engagement de ce dossier.")
    assert am.motif("Acte d'engagement\nVILLE DE CHANTEMERLE\n12 000 euros", ACTE, MARCHE, trame=vierge) is None
    assert am.motif("Acte d'engagement\n12 000 euros", ACTE, MARCHE, trame="ACTE D'ENGAGEMENT\nAcheteur : ………") is None, "le modèle vierge ne le nommait pas non plus"


def test_au_depot_le_controle_le_dit_avant_les_cases_vides(db_session, test_org, tmp_path):
    projet = Project(id="ao-autre", organization_id=test_org.id, name="AO", selected_lot="lot1", maitre_ouvrage="Ville de Chantemerle", lots_detectes=[{"id": "lot1", "nom": "Lot 1"}])
    db_session.add(projet)
    db_session.add(ProjectDocument(id="rc-autre", project_id="ao-autre", type="rc", file_url="x", file_name="RC.pdf", extracted_text=" ".join(MOTS)))
    db_session.add(ProjectDocument(id="cctp-autre", project_id="ao-autre", type="cctp", file_url="y", file_name="CCTP.pdf", extracted_text="Dalles de Montfleury"))
    db_session.commit()
    marche = formulaires_remplis.marche_de(db_session, "ao-autre")
    assert (marche.acheteur, marche.lot) == ("Ville de Chantemerle", "1") and "chantemerle" in marche.mots and "montfleury" not in marche.mots
    fichier = tmp_path / "DC1.docx"
    document = Document()
    for ligne in _dc1("Ville de Montfleury").split("\n"):
        document.add_paragraph(ligne)
    document.save(fichier)
    lu = formulaires_remplis.controler(fichier, "dc1_template", raison_sociale="Voirie Exemple", siret=None, marche=marche)
    assert lu["motif"].startswith("L’acheteur écrit en tête de ce formulaire, « Ville de Montfleury »")
    sans = formulaires_remplis.controler(fichier, "dc1_template", raison_sociale="Voirie Exemple", siret=None)
    assert "Montfleury" not in ((sans or {}).get("motif") or "")
    autre = formulaires_remplis.controler(fichier, "dc1_template", raison_sociale="Peinture Modèle", siret=None, marche=marche)
    assert "ni votre raison sociale" in autre["motif"], "le nom de l'entreprise d'abord"
