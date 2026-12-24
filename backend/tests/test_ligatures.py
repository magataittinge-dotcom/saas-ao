"""« œ » n'est pas un accent : la lettre ne doit disparaître ni d'un nom de fichier ni d'une comparaison (vu le 24/12/2026 :
« …_Lot_01_Gros_uvre… » dans le nom du dossier remis à l'acheteur)."""
import pytest

from services.sans_accents import sans_accents


@pytest.mark.parametrize("texte, attendu", [
    ("Gros œuvre", "Gros oeuvre"), ("GROS ŒUVRE", "GROS OEUVRE"), ("Maître d’œuvre", "Maitre d'oeuvre"),
    ("Curriculum vitæ", "Curriculum vitae"), ("Façade – été", "Facade  ete"), (None, ""),
])
def test_aucune_lettre_perdue(texte, attendu):
    assert sans_accents(texte) == attendu


def test_les_noms_de_fichiers_gardent_le_mot():
    from routers.export import _sanitize
    from routers.fiches_entreprise import _nom_de_fichier
    from services.export_naming import apply_convention
    assert _sanitize("Lot 01 — Gros œuvre") == "Lot_01_Gros_oeuvre"
    assert _nom_de_fichier("identite", "Cœur de Bâti", "pdf").endswith("_Coeur_de_Bati.pdf")
    assert apply_convention("{lot}_{piece}", lot="Gros œuvre", entreprise="", piece="Mémoire") == "Gros_oeuvre_Memoire"


@pytest.mark.parametrize("intitule", ["Gros œuvre", "GROS ŒUVRE", "Lot 2 : gros oeuvre"])
def test_le_metier_du_lot_est_reconnu(intitule):
    from services.lot_detector import _famille
    assert _famille(intitule) == 2


def test_la_feuille_du_tableau_de_prix_rejoint_son_lot():
    """Le règlement écrit « Gros œuvre », la feuille du tableur « GROS OEUVRE » : un lot, pas deux."""
    from services.lot_detector import LotDetection, _rapprocher_onglets
    rc = LotDetection(id="lot2", nom="Lot 2 — Gros œuvre", confidence=80, sources=["rc_text"])
    feuille = LotDetection(id="lot_sheet_gros_oeuvre", nom="GROS OEUVRE", confidence=60, sources=["dpgf_sheet"])
    assert [(lot.id, lot.sources) for lot in _rapprocher_onglets([rc, feuille])] == [("lot2", ["rc_text", "dpgf_sheet"])]


def test_la_raison_sociale_se_reconnait():
    from services import controle_formulaire, raison_sociale
    for forme in (controle_formulaire._forme, raison_sociale._forme):
        assert forme("Cœur de Bâti") == forme("COEUR DE BATI") != ""


def test_le_poste_et_la_piece_se_reconnaissent():
    from routers.projects import _normalize_fname
    from services.visuels.organigramme import CHANTIER, DIRECTION, classer_poste
    assert (classer_poste("Chef d’entreprise"), classer_poste("Chef d’équipe")) == (DIRECTION, CHANTIER)
    assert _normalize_fname("Maîtrise d’Œuvre.pdf") == "maitrise d'oeuvre.pdf"
