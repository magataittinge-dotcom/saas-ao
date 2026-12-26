"""Le lot d'une pièce que son nom ne dit pas, « AE_02 - 913 26 97.docx », « DPGF04PORTAUTO.xlsx » : elle le porte en titre.

Deux AO ouverts sur onze sont faits ainsi. Chaque acte d'engagement passait pour commun à tous les lots : l'entreprise du lot 3 se voyait
donner à remplir celui du lot 1, et l'analyse les lisait tous. Textes inventés, de même forme."""
import time
from types import SimpleNamespace

import pytest

from models.project import ProjectDocument
from services.document_tagger import lots_de_la_piece
from services.lots_cites import lot_du_titre
from tests.docx_fabrique import docx, paragraphe
from tests.test_pieces_par_lot import AE, AO, DPGF, _lignes, _pieces_lues, ao  # noqa: F401 (la fixture)
from tests.test_tableurs_lecture import _xlsx

ACTE = "ACTE D'ENGAGEMENT\nMarché de travaux\nAménagement du forum\n{}\nCadre réservé à l'acheteur\nVariantes : définies par lot\n"


@pytest.mark.parametrize("texte, lot", [
    (ACTE.format("Lot n° 02 - 913 26 97 : Peinture"), "2"),
    (ACTE.format("Lot ° 4 Porte automatique"), "4"),
    ("LOT N°1:  Maçonnerie\nDésignation\tUnité\tQuantité", "1"),
    ("DCE\tLot n°4 : Électricité\tCadre de prix", "4"),
    ("Ville de Valfleury\nDCE – CCTP Lot 2a CVC\nArticle 1", "2a"),
    ("CCTP\n• Lot n°3 – Étanchéité\nLe titulaire du lot 3 prévoit", "3"),
    # Un autre lot y est cité : elle vaut peut-être pour lui aussi
    (ACTE.format("☐ Lot n° 1 Maçonnerie\n☐ Lot n° 2 Électricité"), None),
    (ACTE.format("lot 01 : Corps d'états architecturaux\nmacro-lot 02 : Fluides"), None),
    ("Lot 1 Mobilier\t\t\n1.1\tTravaux préparatoires\n" + "Pose\tu\t1\n" * 900 + "Lot 2 Peinture", None),
    # Pas un titre
    ("Cadre de mémoire technique\nNB : pour le lot 01, il est demandé un mémoire spécifique", None),
    ("Clauses communes\n" + "Le titulaire respecte les règles de l'art.\n" * 60 + "Lot 3 : protections", None),
    ("CAHIER DES CLAUSES COMMUNES\nLot 00\nGénéralités", None), ("ACTE D'ENGAGEMENT\nLot n° ………… :\nLot(s) : ", None), ("", None),
])
def test_le_lot_que_la_piece_porte_en_titre(texte, lot):
    assert lot_du_titre(texte) == lot


@pytest.mark.parametrize("nom, type_, lots", [
    ("AE_02 - 913 26 97.docx", AE, ["2"]), ("DPGF04PORTAUTO.xlsx", DPGF, ["2"]), ("Cahier.pdf", "cctp", ["2"]), ("Trame.docx", "cadre_reponse", ["2"]),
    ("AE lot 3.docx", AE, ["3"]), ("AE lots 1 et 2.docx", AE, ["1", "2"]), ("CCTP lot 00.pdf", "cctp", ["all"]),      # le nom prime
    ("Acte d'engagement commun à tous les lots.doc", AE, ["all"]),
    ("RC.pdf", "rc", ["all"]), ("Additif n°1.pdf", "additif", ["all"]), ("DC1.docx", "dc1_template", ["all"]), ("Plan.pdf", "plan", ["info"]),
])
def test_son_nom_d_abord_et_pour_les_seules_pieces_d_un_lot(nom, type_, lots):
    assert lots_de_la_piece(SimpleNamespace(file_name=nom, type=type_, extracted_text=ACTE.format("Lot n° 02 : Peinture"))) == lots
    assert lots_de_la_piece(SimpleNamespace(file_name="AE_02.docx", type=AE, extracted_text=None)) == ["all"]


@pytest.mark.parametrize("motif", ["lot ", "lot 1 ", "dce - ", "\n• ", "lots 1, ", "ae " * 3 + "\n"])
def test_un_texte_demesure_se_lit_vite(motif):
    debut = time.perf_counter()
    lot_du_titre("Lot 1 Peinture\n" + motif * 200_000)
    lot_du_titre(motif * 200_000)
    assert time.perf_counter() - debut < 10


def _acte(lot):
    return docx("".join(map(paragraphe, ["ACTE D'ENGAGEMENT", lot])))


def _tableau(lot):
    return _xlsx({"Prix": [[lot], ["Désignation", "Unité", "Quantité", "Prix unitaire", "Montant"], ["Enduit", "m2", 12, None, None]]})


def test_chaque_lot_recoit_son_acte_et_son_tableau(client, ao):  # noqa: F811
    """Le lot 1 est ouvert. La liste, déjà établie, se refait quand le texte de la pièce ajoutée dit son lot."""
    documents = f"/api/projects/{AO}/documents"
    for piece in ao.query(ProjectDocument):
        assert client.delete(f"{documents}/{piece.id}").status_code == 204
    for type_, nom, contenu, lots, a_remplir in (
            (AE, "AE_02.docx", _acte("Lot n° 02 : Façades"), ["2"], None), (AE, "AE_01 GO.docx", _acte("Lot n° 01 : Gros œuvre"), ["1"], "AE_01 GO.docx"),
            (DPGF, "DPGF02FAC.xlsx", _tableau("LOT N°2 : Façades"), ["2"], None), (DPGF, "DPGF01.xlsx", _tableau("LOT N°1"), ["1"], "DPGF01.xlsx")):
        assert client.post(documents, files={"file": (nom, contenu, "application/octet-stream")}).status_code == 200
        _pieces_lues()
        ao.expire_all()
        pieces = {d.id: d for d in ao.query(ProjectDocument)}
        assert next(d.related_lots for d in pieces.values() if d.file_name == nom) == lots
        [ligne] = _lignes(client, type_)
        assert (ligne["lot"], pieces[ligne["template_project_doc_id"]].file_name if ligne["template_project_doc_id"] else None) == ("lot1", a_remplir)


def test_l_acte_modifie_garde_le_lot_de_son_titre(client, ao):  # noqa: F811
    documents = f"/api/projects/{AO}/documents"
    ids = [client.post(documents, files={"file": (nom, _acte(f"Lot n° 02 : {titre}"), "application/octet-stream")}).json()["id"]
           for nom, titre in (("AE_02.docx", "Façades"), ("AE_02 modifié.docx", "Façades et bardage"))]
    _pieces_lues()
    assert client.post(f"{documents}/remplacer", json={"remplacements": [{"ancienne": ids[0], "nouvelle": ids[1]}]}).status_code < 300
    ao.expire_all()
    assert ao.get(ProjectDocument, ids[1]).related_lots == ["2"]
