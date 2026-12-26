"""Les tableaux de prix (ceux de l'acheteur, celui que l'entreprise rend) se lisent dans le processus d'extraction, jamais dans l'API.

Un classeur de 25 ko peut en déclarer soixante d'un million de lignes vides : il tenait l'API plus d'une minute, pour tous ses clients."""
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

from services import dpgf_checker, dpgf_ouvrages, extraction_processus, lot_detector, lots_tableur, ouvrages_du_lot
from services import pdfium_processus as pp

BACKEND = Path(__file__).resolve().parent.parent
MODULES = (dpgf_checker, dpgf_ouvrages, lots_tableur)


@pytest.fixture
def processus(monkeypatch):
    monkeypatch.setenv("SYNORIX_EXTRACTION_PROCESSUS", "1")
    pp.arreter()
    yield
    pp.arreter()


@pytest.fixture
def dpgf(tmp_path):
    classeur = openpyxl.Workbook()
    classeur.remove(classeur.active)
    for lot, ouvrage in ((1, "Mur en parpaings"), (2, "Peinture acrylique")):
        feuille = classeur.create_sheet(f"Lot {lot}")
        for ligne in ([f"LOT {lot} — {'Maçonnerie' if lot == 1 else 'Peinture'}"], ["Désignation", "Unité", "Quantité", "Prix unitaire HT", "Total HT"],
                      [ouvrage, "m2", 10, 25, 250], ["Total HT", None, None, None, 250]):
            feuille.append(ligne)
    chemin = tmp_path / "DPGF.xlsx"
    classeur.save(chemin)
    return chemin


def _piece(chemin):
    return SimpleNamespace(id="piece-1", file_name=chemin.name, file_url=f"/uploads/{chemin.name}", type="dpgf_template", related_lots=["all"],
                           is_user_completed=False, extracted_text="")


def _lectures(chemin):
    piece = _piece(chemin)
    return (dpgf_checker.check_dpgf(chemin), ouvrages_du_lot.texte_ouvrages_du_lot([piece], "lot2", chemin.parent, "Lot 2 — Peinture"),
            [lot["nom"] for lot in lot_detector.detect_all_lots([piece], uploads_root=chemin.parent)])


def test_les_trois_lectures_rendent_la_meme_chose_hors_de_l_api(dpgf, processus, monkeypatch):
    def interdit(*_a, **_k):
        raise AssertionError("classeur ouvert dans l'API")
    with monkeypatch.context() as m:
        m.setattr(openpyxl, "load_workbook", interdit)
        dehors = _lectures(dpgf)
    monkeypatch.setenv("SYNORIX_EXTRACTION_PROCESSUS", "0")
    assert dehors == _lectures(dpgf)
    forme, ouvrages, lots = dehors
    assert forme["valid"] and forme["nb_lignes_remplies"] == 2 and "Peinture acrylique\tm2\t10" in ouvrages and "parpaings" not in ouvrages
    assert lots == ["Lot 1 — Maçonnerie", "Lot 2 — Peinture"]


def test_un_classeur_piege_ne_tient_pas_l_api(tmp_path, processus, monkeypatch):
    """Interrompu au bout du délai : le dépôt continue, sans relire le fichier."""
    feuille = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><dimension ref="A1:XFD1048576"/><sheetData>'
               '<row r="1"><c t="inlineStr"><is><t>Désignation</t></is></c><c t="inlineStr"><is><t>Prix HT</t></is></c></row>'
               '<row r="1048576"><c r="XFD1048576"><v>1</v></c></row></sheetData></worksheet>')
    modele = tmp_path / "modele.xlsx"
    classeur = openpyxl.Workbook()
    for i in range(59):
        classeur.create_sheet(f"Lot {i + 1}")
    classeur.save(modele)
    piege = tmp_path / "DPGF.xlsx"
    with zipfile.ZipFile(modele) as entree, zipfile.ZipFile(piege, "w", zipfile.ZIP_DEFLATED) as sortie:
        for nom in entree.namelist():
            sortie.writestr(nom, feuille if nom.startswith("xl/worksheets/") else entree.read(nom))
    monkeypatch.setattr(extraction_processus, "DELAI_BASE_S", 0.5)
    forme, ouvrages, lots = _lectures(piege)
    assert not forme["valid"] and "redéposez-le" in forme["warnings"][0] and ouvrages == "" and lots == []


@pytest.mark.parametrize("nom", ["DPGF.xlsx", "DPGF.docx"])
def test_un_serveur_occupe_n_accuse_pas_le_fichier(tmp_path, processus, monkeypatch, nom):
    def occupe(*_a, **_k):
        raise pp.TravailPdfiumEchoue("attente")
    monkeypatch.setattr(pp, "executer", occupe)
    (tmp_path / nom).write_bytes(b"PK")
    rapport = dpgf_checker.check_dpgf(tmp_path / nom)
    assert rapport["valid"] and rapport["notes"] == [
        "Forme non vérifiée : beaucoup de fichiers se lisaient au même moment. Redéposez ce tableau pour la vérifier"]


def test_ces_modules_se_chargent_sans_la_base_ni_les_modeles():
    """Le processus n'a le droit de lire que `backend/services` : un import de `models` y ferait tomber chaque lecture."""
    code = f"import sys, {', '.join(m.__name__ for m in MODULES)}; print({{m.split('.')[0] for m in sys.modules}} & {{'models', 'config', 'database'}})"
    lu = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env={"PYTHONPATH": "."}, capture_output=True, text=True, timeout=60)
    assert lu.stdout.strip() == "set()", lu.stderr[-500:]
