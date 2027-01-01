"""Le tableau de prix que Synorix prépare quand l'acheteur n'en donne pas : le classeur, et la ligne qui le propose."""
import io
import subprocess
import zipfile

import pytest
from openpyxl import load_workbook

from models.organization import Organization
from models.project import Project, ProjectDocument
from services import dpgf_checker
from services.libreoffice_isole import _soffice_binary
from services.pdf_export import soffice_available
from services.tableau_vierge import Ligne, lignes_du_cahier
from services.tableau_vierge_excel import OPTIONS, classeur
from tests.test_pieces_par_lot import AO, DPGF, _lignes, _refaire, ao  # noqa: F401
from tests.test_tableau_vierge import CAHIER

ENTETES = ("N°", "Désignation", "Unité", "Quantité", "Prix unitaire HT", "Montant HT")


def _classeur(lignes=None, **ecrits):
    octets = classeur(**{"titre": "Devis détaillé", "marche": "Abords de la mairie", "lot": "Lot 1 : Voirie", "entreprise": "Exemple SARL",
                         "lignes": lignes_du_cahier(CAHIER, "1") if lignes is None else lignes, **ecrits})
    return load_workbook(io.BytesIO(octets)).active


def _rangees(ws):
    return [[cellule.value for cellule in rangee] for rangee in ws.iter_rows(max_col=6)]


def test_les_lignes_du_cahier_sans_aucun_prix():
    rangees = _rangees(_classeur())
    assert [r[0] for r in rangees[:4]] == ["Devis détaillé", "Abords de la mairie", "Lot 1 : Voirie", "Exemple SARL"]
    assert tuple(rangees[5]) == ENTETES
    par_numero = {r[0]: r for r in rangees[6:] if r[0]}
    assert par_numero["2"] == ["2", "Revêtements", None, None, None, None]                      # un titre n'a rien à chiffrer
    assert par_numero["2.2"] == ["2.2", "Béton désactivé", "m²", 1110, None, '=IF(OR(D11="",E11=""),"",ROUND(D11*E11,2))']
    assert par_numero["2.3"][2:5] == [None, None, None]
    assert all(r[4] is None for r in rangees[6:])                                              # ni prix, ni taux de TVA


def test_les_options_sont_apres_les_totaux_qui_ne_les_comptent_pas():
    rangees = _rangees(_classeur(options=["Option : Enrobé de synthèse"]))
    designations = [r[1] for r in rangees]
    total = designations.index("Total HT")
    assert designations[total:total + 3] == ["Total HT", "TVA, au taux de", "Total TTC"]
    assert designations[designations.index(OPTIONS):] == [OPTIONS, "Option : bande de guidage", "Option : Enrobé de synthèse"]
    assert designations.index(OPTIONS) > total + 2
    assert rangees[total][5] == f'=IF(COUNT(F7:F{total})=0,"",SUM(F7:F{total}))'


def test_sans_aucune_ligne_le_tableau_s_ecrit_de_zero():
    rangees = _rangees(_classeur([], lot=None, entreprise=None))
    assert [r[0] for r in rangees[:2]] == ["Devis détaillé", "Abords de la mairie"] and tuple(rangees[3]) == ENTETES
    total = [r[1] for r in rangees].index("Total HT")
    assert total == 4 + 25 and OPTIONS not in [r[1] for r in rangees]


def test_un_texte_du_dossier_n_est_jamais_une_formule():
    ws = _classeur([Ligne("1", "=HYPERLINK(1)", False, False), Ligne("2", "Porte\x0b coupe-feu", False, False)], marche="=1+1")
    assert (ws["A2"].data_type, ws["B7"].data_type, ws["B7"].value, ws["B8"].value) == ("s", "s", "=HYPERLINK(1)", "Porte  coupe-feu")


def test_il_ne_nomme_pas_l_outil():
    octets = classeur("Devis", marche="AO", lot=None, entreprise="Exemple SARL", lignes=[])
    proprietes = load_workbook(io.BytesIO(octets)).properties
    assert (proprietes.creator, proprietes.lastModifiedBy) == ("Exemple SARL", "Exemple SARL")
    with zipfile.ZipFile(io.BytesIO(octets)) as zf:
        assert not [nom for nom in zf.namelist() if b"ynorix" in zf.read(nom)]


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_rempli_et_recalcule_le_controle_de_forme_lit_son_total(tmp_path):
    """Le client écrit ses prix dans son tableur, puis dépose le fichier : toutes ses lignes sont lues, et le total sans l'option."""
    wb = load_workbook(io.BytesIO(classeur("Devis", marche="AO", lot="Lot 1", entreprise="Exemple SARL", lignes=lignes_du_cahier(CAHIER, "1"))))
    ws = wb.active
    for rang in range(7, ws.max_row + 1):
        if ws.cell(rang, 2).value and "ROUND(D" in str(ws.cell(rang, 6).value):
            ws.cell(rang, 4).value = ws.cell(rang, 4).value or 1
            ws.cell(rang, 5).value = 10
        if ws.cell(rang, 2).value == "TVA, au taux de":
            ws.cell(rang, 5).value = 0.2
    wb.save(tmp_path / "devis.xlsx")
    # Le profil de l'appli ne recalcule rien ; celui-ci, neuf, calcule comme le tableur du client.
    subprocess.run([_soffice_binary(), "--headless", f"-env:UserInstallation=file://{tmp_path}/profil", "--convert-to", "xlsx", "--outdir",
                    str(tmp_path / "enregistre"), str(tmp_path / "devis.xlsx")], check=True, capture_output=True, timeout=120)
    lu = dpgf_checker.check_dpgf(tmp_path / "enregistre" / "devis.xlsx")
    assert (lu["valid"], lu["total_ht"], lu["nb_lignes"], lu["nb_lignes_remplies"]) == (True, 11140.0, 6, 6), lu["warnings"]      # 1 110 m² et quatre autres, à 10 €


# ── La ligne qui le propose ──────────────────────────────────────────────────

def _demander(client, ligne, suite="", projet=AO):
    return client.get(f"/api/projects/{projet}/checklist/{ligne}/tableau-vierge{suite}")


@pytest.fixture
def sans_trame(ao, test_org):  # noqa: F811
    """Le règlement demande une DPGF, le dossier n'en donne pas ; le cahier des charges du lot 1 y est."""
    ao.query(ProjectDocument).filter_by(type=DPGF).delete()
    ao.add(ProjectDocument(id="cctp", project_id=AO, type="cctp", file_name="CCTP lot 1.pdf", file_url="/uploads/cctp.pdf", related_lots=["lot1"],
                           extracted_text=CAHIER))
    projet = ao.get(Project, AO)
    projet.critical_fields = {**projet.critical_fields, "lot1": {"options": {"value": {"prestations": [
        {"code": "Option", "nom": "Enrobé de synthèse", "lot": "lot1"}, {"code": "Option", "nom": "Bande de guidage", "lot": None},
        {"code": "Option", "nom": "Portail", "lot": "lot2"}]}}}}
    ao.commit()
    _refaire(ao, test_org)
    return ao


def test_la_ligne_sans_trame_propose_son_tableau(client, sans_trame):
    [ligne] = _lignes(client, DPGF)
    assert ligne["template_project_doc_id"] is None
    assert _demander(client, ligne["id"], "/apercu").json() == {"ouvrages": 6, "quantites": 2, "options": 2}
    recu = _demander(client, ligne["id"])
    assert recu.status_code == 200 and recu.headers["content-type"].endswith("spreadsheetml.sheet")
    assert recu.headers["content-disposition"].endswith(".xlsx")
    designations = [r[1] for r in _rangees(load_workbook(io.BytesIO(recu.content)).active)]
    assert "Béton désactivé" in designations
    assert designations[-2:] == ["Option : bande de guidage", "Option : Enrobé de synthèse"]      # ni celle du lot 2, ni la même deux fois


def test_sans_cahier_lu_le_tableau_est_vide(client, sans_trame):
    sans_trame.query(ProjectDocument).filter_by(id="cctp").delete()
    sans_trame.commit()
    [ligne] = _lignes(client, DPGF)
    assert _demander(client, ligne["id"], "/apercu").json()["ouvrages"] == 0
    assert _demander(client, ligne["id"]).status_code == 200


def test_rien_quand_l_acheteur_donne_le_sien_ni_pour_une_autre_piece(client, ao):  # noqa: F811
    [avec_trame], [dc1] = _lignes(client, DPGF), _lignes(client, "dc1_template")
    assert avec_trame["template_project_doc_id"]
    assert [_demander(client, ligne["id"], suite).status_code for ligne in (avec_trame, dc1) for suite in ("", "/apercu")] == [404] * 4


def test_celui_d_une_autre_organisation_n_existe_pas(client, sans_trame):
    [ligne] = _lignes(client, DPGF)
    sans_trame.add(Organization(id="org-voisine", name="Voisine"))
    sans_trame.add(Project(id="ao-voisin", organization_id="org-voisine", name="Voisin"))
    sans_trame.add(Project(id="ao-a-moi", organization_id=sans_trame.get(Project, AO).organization_id, name="Le mien"))
    sans_trame.commit()
    sans_trame.query(Project).filter_by(id=AO).update({"organization_id": "org-voisine"})
    sans_trame.commit()
    demandes = [(ligne["id"], suite, projet) for projet in (AO, "ao-a-moi", "ao-voisin") for suite in ("", "/apercu")]      # le sien, puis par un autre AO
    assert [_demander(client, *demande).status_code for demande in demandes] == [404] * 6
