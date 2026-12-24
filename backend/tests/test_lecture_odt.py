"""Les textes de LibreOffice et d'OpenOffice (.odt) : acceptés au dépôt, lus comme un .docx.

Un .odt était refusé, et passé sous silence dans une archive ; la zone de dépôt annonçait pourtant « OpenDocument ». Le lecteur a été
comparé à LibreOffice sur 147 fichiers convertis du corpus d'Apache POI ; ici, des textes inventés."""
import io
import zipfile

import pytest

from models.project import ProjectDocument
from services import controle_fichiers_zip, document_processor, lot_detector
from services.document_processor import _WARN_SCANNED, _WARN_TEXTE_ILLISIBLE, DocumentProcessor
from tests.odt_fabrique import odt, paragraphe, tableau
from tests.test_depot_pieces_separees import PID, _ao, _attendre, disque, recherches  # noqa: F401
from tests.test_lecture_doc import LU, REGLEMENT, _docx, _Piece
from tests.word97_fabrique import word97

CORPS = ("<text:h>RÈGLEMENT DE LA <text:span>CONSULTATION</text:span></text:h><text:p/>"
         + paragraphe("Objet : réfection de l’école « Les Tilleuls » – 1ʳᵉ tranche, 120 000 € HT") + paragraphe("Article 3 – Allotissement")
         + tableau(("N° lot", "Désignation"), ("01", "Gros œuvre"), ("02", "Charpente, couverture"))
         + paragraphe("Article 4 – Critères de jugement des offres")
         + tableau(("Valeur technique", "60 %"), ("Prix des prestations", "40 %"))
         + paragraphe("Remise des offres : le 12/03/2027 à 12 h 00") + "<text:h>Article 5 – Visite facultative</text:h>")


def _lignes(corps: str) -> list:
    texte, pages, avertissement = DocumentProcessor().extract_ex(odt(corps), "RC.odt")
    assert (pages, avertissement) == (None, None)
    return texte.split("\n")


# ─── Le texte ─────────────────────────────────────────────────────────────────

def test_le_meme_texte_que_d_un_doc():
    assert "\n".join(_lignes(CORPS)) == LU == DocumentProcessor().extract_ex(word97(REGLEMENT), "RC.doc")[0]


def test_les_blancs_comme_a_l_ecran():
    assert _lignes(paragraphe("  Lot 1 \n   :<text:s text:c=\"3\"/>gros<text:s/>œuvre<text:tab/>120 m²<text:line-break/>suite  ")) == [
        "Lot 1 :   gros œuvre\t120 m²", "suite"]
    assert _lignes(paragraphe('a<text:s text:c="999999999"/>b<text:s text:c="x"/>c')) == ["a" + " " * 20 + "b c"]


def test_listes_sections_et_sommaire():
    assert _lignes("<text:table-of-content><text:table-of-content-source><text:index-title-template>modèle</text:index-title-template>"
                   "</text:table-of-content-source><text:index-body><text:index-title><text:p>Sommaire</text:p></text:index-title>"
                   "<text:p>Objet<text:tab/>3</text:p></text:index-body></text:table-of-content><text:section>" + paragraphe("Article 1")
                   + "<text:list><text:list-header><text:p>Pièces :</text:p></text:list-header><text:list-item><text:p>DC1</text:p><text:list>"
                     "<text:list-item><text:p>signé</text:p></text:list-item></text:list></text:list-item><text:list-item><text:p>DC2</text:p>"
                     "</text:list-item></text:list></text:section>" + paragraphe("Article 2")) == [
        "Sommaire", "Objet\t3", "Article 1", "Pièces :", "DC1", "signé", "DC2", "Article 2"]


def test_un_tableau_garde_ses_rangees():
    """Une ligne par rangée, l'en-tête répété compris ; un encadré garde ses paragraphes ; un tableau dans une cellule vient après sa rangée."""
    en_tete = "<table:table><table:table-column/><table:table-header-rows><table:table-row><table:table-cell><text:p>Critère</text:p>" \
              "</table:table-cell><table:table-cell><text:p>Poids</text:p></table:table-cell></table:table-row></table:table-header-rows>" \
              "<table:table-row><table:table-cell><text:p>Prix</text:p><text:p>des travaux</text:p></table:table-cell>" \
              "<table:table-cell><text:list><text:list-item><text:p>40<text:line-break/>%</text:p></text:list-item></text:list></table:table-cell>" \
              "</table:table-row></table:table>"
    assert _lignes(en_tete) == ["Critère\tPoids", "Prix des travaux\t40 %"]
    assert _lignes(tableau(("<text:p>Remise des offres</text:p><text:p>le 12/03/2027</text:p>", None, ""))) == ["Remise des offres", "le 12/03/2027"]
    assert _lignes(tableau(("<text:p>Lot 1</text:p>" + tableau(("Délai", "3 mois")), "Gros œuvre"), ("Lot 2", "Façades"))) == [
        "Lot 1\tGros œuvre", "Délai\t3 mois", "Lot 2\tFaçades"]


def test_une_zone_de_texte_suit_la_ligne_qui_la_porte():
    zone = "<draw:frame><draw:text-box>{}</draw:text-box><svg:desc>photo</svg:desc></draw:frame>"
    assert _lignes(paragraphe("Objet" + zone.format("<text:p>Date limite</text:p><text:p>12/03/2027</text:p>") + " du marché") + paragraphe("Fin")) == [
        "Objet du marché", "Date limite", "12/03/2027", "Fin"]
    assert _lignes(zone.format("<text:p>Mairie</text:p>") + paragraphe("<draw:g><draw:custom-shape><text:p>À remettre</text:p></draw:custom-shape></draw:g>")) == [
        "Mairie", "À remettre"]
    assert _lignes(tableau(("<text:p>Lot 1" + zone.format(tableau(("a", "b"))) + "</text:p>", "Gros œuvre"))) == ["Lot 1\tGros œuvre", "a\tb"]


def test_ni_note_ni_commentaire_ni_texte_supprime():
    """Le suivi des modifications range ce qu'il a supprimé, une ancienne date de remise par exemple, en tête du fichier."""
    supprime = "<text:tracked-changes><text:changed-region><text:deletion><text:p>10/02/2027</text:p></text:deletion></text:changed-region></text:tracked-changes>"
    note = "<text:note><text:note-citation>1</text:note-citation><text:note-body><text:p>note</text:p></text:note-body></text:note>"
    commentaire = "<office:annotation><text:p>à vérifier</text:p></office:annotation>"
    assert _lignes(supprime + "<office:forms/>" + paragraphe(f"Remise<text:change/> le {note}12/03/2027{commentaire}<!-- x --> à 12 h")) == [
        "Remise le 12/03/2027 à 12 h"]


# ─── D'après ce que le fichier est, et ceux qui ne se lisent pas ──────────────

def test_un_odt_enregistre_en_docx_et_l_inverse():
    assert DocumentProcessor().extract_ex(odt(paragraphe("Article 1")), "RC.docx") == ("Article 1", None, None)
    assert DocumentProcessor().extract_ex(_docx("Article 1"), "RC.odt") == ("Article 1", None, None)


@pytest.mark.parametrize("corps, avertissement", [
    ("<text:p>Article 1", _WARN_TEXTE_ILLISIBLE), ("<text:span>" * 5000 + "</text:span>" * 5000, _WARN_TEXTE_ILLISIBLE),
    ("", _WARN_SCANNED), ("<text:p><draw:frame><draw:image/></draw:frame></text:p>", _WARN_SCANNED)])
def test_ce_qui_ne_se_lit_pas_dit_quoi_faire(corps, avertissement):
    assert DocumentProcessor().extract_ex(odt(corps), "CCAP.odt") == ("", None, avertissement)


def test_aucun_fichier_du_serveur_n_est_lu(tmp_path):
    (tmp_path / "secret.txt").write_text("SECRET")
    avant = f'<!DOCTYPE office:document-content [<!ENTITY ext SYSTEM "file://{tmp_path / "secret.txt"}">]>\n'
    texte, _, _ = DocumentProcessor().extract_ex(odt(paragraphe("Article 1 &ext; du marché"), avant), "RC.odt")
    assert texte == "Article 1  du marché"


def test_une_bombe_n_est_pas_ouverte(monkeypatch):
    monkeypatch.setattr(document_processor, "lignes_odt", lambda _flux: pytest.fail("ouvert"))
    monkeypatch.setattr("services.garde_archives._MAX_XML", 1000)
    assert DocumentProcessor().extract_ex(odt(paragraphe("a" * 2000)), "CCAP.odt") == ("", None, _WARN_TEXTE_ILLISIBLE)


# ─── Au dépôt, dans la recherche des lots et dans le dossier de réponse ───────

@pytest.mark.parametrize("en_archive", [False, True])
def test_un_odt_depose_est_lu_et_reconnu_a_son_texte(client, db_session, test_org, disque, recherches, en_archive):  # noqa: F811
    _ao(db_session, test_org.id)
    nom, contenu = "Document1.odt", odt(CORPS)
    if en_archive:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(nom, contenu)
        nom, contenu = "DCE.zip", archive.getvalue()
    assert client.post(f"/api/projects/{PID}/documents", files={"file": (nom, contenu)}).status_code == 200
    _attendre()
    db_session.expire_all()
    piece = db_session.query(ProjectDocument).filter_by(project_id=PID).one()
    assert (piece.file_name, piece.type, piece.extracted_text, piece.extraction_warning) == ("Document1.odt", "rc", LU, None)


def test_un_faux_odt_est_refuse(client, db_session, test_org, disque, recherches):  # noqa: F811
    _ao(db_session, test_org.id)
    refus = client.post(f"/api/projects/{PID}/documents", files={"file": ("RC.odt", b"MZ\x90\x00 programme")})
    assert refus.status_code == 415 and "ODT" in refus.json()["detail"]


def test_les_lots_d_un_reglement_en_odt(tmp_path):
    (tmp_path / "RC.odt").write_bytes(odt(CORPS))
    lots = lot_detector.detect_all_lots([_Piece("RC.odt", None)], tmp_path)
    assert [lot["nom"] for lot in lots] == ["Lot 01 — Gros œuvre", "Lot 02 — Charpente, couverture"]


@pytest.mark.parametrize("nom, octets", [
    ("AE.odt", odt(paragraphe("Montant : [À COMPLÉTER]"))), ("AE.doc", word97("Montant : [À COMPLÉTER]\r")),
    ("AE.docx", _docx("Montant : [À COMPLÉTER]"))])
def test_ce_qui_reste_a_completer_dans_le_dossier_de_reponse(nom, octets):
    assert controle_fichiers_zip._comptes_par_page(nom, octets) == (1,)
