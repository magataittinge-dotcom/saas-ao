"""Huit tableaux de prix sur douze d'un même acheteur passaient pour abîmés : son logiciel écrit, sur les noms du classeur, un attribut que
la norme n'a pas. Un tableur les ouvre ; l'entreprise qui lisait « redéposez-le » n'y pouvait rien."""
import io
import re
import zipfile
from pathlib import Path

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName

from services import additions_des_prix, dpgf_ouvrages, lots_tableur, tableur_ancre
from services.document_processor import DocumentProcessor
from services.lecture_xlsx import ouvrir_xlsx

SERVICES = Path(dpgf_ouvrages.__file__).parent


def _classeur(chemin, attributs=' isReadOnly="false"', feuilles=""):
    """Un tableau de prix, ses quantités nommées comme le fait ce logiciel, et les attributs qu'il ajoute."""
    wb = openpyxl.Workbook()
    wb.active.title = "Lot 02 - VRD"
    for rangee in (["N°", "Désignation", "U", "Quantité", "P.U.", "Total"], ["2.1", "Décapage isReadOnly=\"oui\" de la terre végétale", "m²", 120, None, "=D2*E2"],
                   ["2.2", "Bordures T2", "ml", 45, None, "=D3*E3"]):
        wb.active.append(rangee)
    wb.defined_names["QTE_1"] = DefinedName("QTE_1", attr_text="'Lot 02 - VRD'!$D$2")
    octets = io.BytesIO()
    wb.save(octets)
    with zipfile.ZipFile(octets) as lu, zipfile.ZipFile(chemin, "w", zipfile.ZIP_DEFLATED) as ecrit:
        for nom in lu.namelist():
            contenu = lu.read(nom)
            if nom == "xl/workbook.xml":
                contenu = contenu.replace(b"<definedName ", b"<definedName%s " % attributs.encode())
                assert attributs.encode() in contenu
            ecrit.writestr(nom, contenu)
    return chemin


def test_le_tableau_de_prix_se_lit_partout(tmp_path):
    chemin = _classeur(tmp_path / "DPGF LOT 02 - VRD.xlsx")
    with pytest.raises(TypeError):
        openpyxl.load_workbook(chemin, read_only=True)                      # ce que le produit disait « abîmé »
    texte, avertissement = DocumentProcessor()._extract_xlsx(chemin.read_bytes())
    assert "Bordures T2" in texte and 'Décapage isReadOnly="oui" de la terre végétale' in texte
    assert "abîmé" not in (avertissement or "")
    assert [nom for nom, _ in dpgf_ouvrages._onglets_xlsx(chemin)] == ["Lot 02 - VRD"]
    assert [nom for nom, _ in additions_des_prix._onglets_xlsx(chemin)] == ["Lot 02 - VRD"]
    assert [lot["id"] for lot in lots_tableur.detect_lots_from_excel(str(chemin))] == ["lot2"]
    assert tableur_ancre.calculer_ancres(str(chemin), "doc", [{"id": "e", "extrait": "Bordures T2"}])["e"]["ligne"] == 3


def test_plusieurs_attributs_inconnus(tmp_path):
    chemin = _classeur(tmp_path / "prix.xlsx", ' isReadOnly="false" verrou=\'1\' origine="logiciel de prix"')
    classeur = ouvrir_xlsx(str(chemin), data_only=True)
    assert [feuille.max_row for feuille in classeur.worksheets] == [3]
    classeur.close()


def test_un_classeur_vraiment_illisible_le_reste(tmp_path):
    casse = tmp_path / "casse.xlsx"
    casse.write_bytes(_classeur(tmp_path / "bon.xlsx").read_bytes()[:400])
    with pytest.raises(zipfile.BadZipFile):
        ouvrir_xlsx(str(casse), data_only=True)
    with pytest.raises(TypeError):                                          # au-delà de douze, ce n'est plus un attribut de trop
        ouvrir_xlsx(str(_classeur(tmp_path / "trop.xlsx", "".join(f' inconnu{n}="1"' for n in range(13)))), data_only=True)


def test_une_seule_porte_ouvre_les_classeurs():
    """Un lecteur qui ouvrirait le classeur de son côté le dirait abîmé quand les autres le lisent."""
    assert [f.name for f in SERVICES.rglob("*.py") if re.search(r"\bload_workbook\(", f.read_text(encoding="utf-8"))] == []
