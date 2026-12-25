"""Les anciens Word (.doc) : leur texte part à l'analyse, comme celui d'un .docx.

Un CCAP en .doc était accepté au dépôt, mais jamais lu : « Format .doc non pris en charge ». Ses exigences, ses pénalités, sa retenue de
garantie manquaient à l'analyse. Le lecteur a été comparé à LibreOffice sur les 153 .doc du corpus d'Apache POI ; ici, des textes inventés."""
import io
import random
import zipfile
from struct import error, pack, pack_into, unpack_from

import pytest

from models.project import ProjectDocument
from services import document_processor, lot_detector
from services.document_processor import _WARN_SCANNED, _WARN_TEXTE_ILLISIBLE, DocumentProcessor, texte_docx
from services.lecture_doc import DocIllisible, _efface_le_supprime, texte_doc
from services.ole2 import Ole2, Ole2Illisible
from tests.ole2_fabrique import ole2
from tests.test_depot_pieces_separees import PID, _ao, _attendre, disque, recherches  # noqa: F401
from tests.test_docx_tableaux import _octets as octets_docx
from tests.word97_fabrique import word97

REGLEMENT = ("RÈGLEMENT DE LA CONSULTATION\r\rObjet : réfection de l’école « Les Tilleuls » – 1ʳᵉ tranche, 120 000 € HT\r"
             "Article 3 – Allotissement\rN° lot\x07Désignation\x07\x0701\x07Gros œuvre\x07\x0702\x07Charpente, couverture\x07\x07"
             "Article 4 – Critères de jugement des offres\rValeur technique\x0760 %\x07\x07Prix des prestations\x0740 %\x07\x07"
             "Remise des offres : le 12/03/2027 à 12 h 00\x0cArticle 5 – Visite facultative\r")
LU = """RÈGLEMENT DE LA CONSULTATION
Objet : réfection de l’école « Les Tilleuls » – 1ʳᵉ tranche, 120 000 € HT
Article 3 – Allotissement
N° lot\tDésignation
01\tGros œuvre
02\tCharpente, couverture
Article 4 – Critères de jugement des offres
Valeur technique\t60 %
Prix des prestations\t40 %
Remise des offres : le 12/03/2027 à 12 h 00
Article 5 – Visite facultative"""


def _lire(octets: bytes, nom: str = "RC.doc") -> tuple:
    return DocumentProcessor().extract_ex(octets, nom)


# ─── Le texte ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("morceau", [1, 7, 40, 5000])
def test_le_texte_dans_l_ordre_quel_que_soit_son_decoupage(morceau):
    assert _lire(word97(REGLEMENT, morceau=morceau)) == (LU, None, None)


def test_l_autre_flux_de_tables():
    """Word écrit ses tables tantôt dans « 1Table », tantôt dans « 0Table » ; l'en-tête dit lequel."""
    assert texte_doc(word97(REGLEMENT, dans_1table=False)) == LU


def test_un_champ_ne_montre_que_son_resultat():
    corps = ('Page \x13 PAGE \x143\x15 sur \x13 NUMPAGES \x15\rProfil d’acheteur : \x13 HYPERLINK "https://exemple.fr/\x13 REF a \x141\x15" \x14'
             'exemple.fr, \x13 REF b \x14rubrique 2\x15\x15\r')
    assert texte_doc(word97(corps)) == "Page 3 sur\nProfil d’acheteur : exemple.fr, rubrique 2"


def test_les_signes_propres_a_word():
    assert texte_doc(word97("Un avant\x1eprojet\rDe la démo\x1flition\rUne ligne\x0bpuis l’autre\r\x01\x08Un plan\x05\r")) == (
        "Un avant-projet\nDe la démolition\nUne ligne\npuis l’autre\nUn plan")


@pytest.mark.parametrize("morceau", [3, 40, 5000])
def test_un_tableau_garde_ses_rangees(morceau):
    """Une ligne par rangée, même si une cellule a deux paragraphes ou est vide : « Prix des travaux » et « 40 % » restent ensemble."""
    corps = ("Critères\rCritère\x07Poids\x07\x1dPrix\x1cdes travaux\x1c\x0740\x0b%\x07\x1dDélai\x07\x0760 %\x07\x1bRemise des offres\x1cle 12/03/2027\x07\x1d"
             "Article 5\r")
    assert texte_doc(word97(corps, morceau=morceau)).split("\n") == [
        "Critères", "Critère\tPoids", "Prix des travaux\t40 %", "Délai\t60 %", "Remise des offres", "le 12/03/2027", "Article 5"]


def test_un_tableau_imbrique_suit_la_rangee_qui_le_porte():
    corps = "Lot 1\x1cDélai\x1a3\x18mois\x1a\x19Reprise\x1a2 mois\x1a\x19seul\x07Gros œuvre\x07\x1dLot 2\x07Travaux\x1a40 %\x1a\x19Façades\x07\x1d"
    assert texte_doc(word97(corps)).split("\n") == [
        "Lot 1 seul\tGros œuvre", "Délai\t3 mois", "Reprise\t2 mois", "Lot 2\tFaçades", "Travaux\t40 %"]


def test_une_case_a_cocher_n_est_pas_une_parenthese():
    corps = "( oui ( non (à préciser)\r"
    assert texte_doc(word97(corps, symboles=(0, 6), morceau=4)) == "oui  non (à préciser)"
    assert texte_doc(word97(corps, symboles=(2,))) == corps.strip()         # une lettre n'en est pas un


def test_une_zone_de_texte_suit_la_ligne_qui_la_porte():
    corps = "RÈGLEMENT\rObjet du marché\rLot\x07Nom\x07\x07Fin\r"
    zones = ((3, "Remise des offres :\rle 12/03/2027\r"), (corps.index("Nom"), "encadré du tableau\r"))
    assert texte_doc(word97(corps, zones=zones)).split("\n") == [
        "RÈGLEMENT", "Remise des offres :", "le 12/03/2027", "Objet du marché", "Lot\tNom", "encadré du tableau", "Fin"]


def test_une_zone_de_texte_dans_un_tableau_suit_sa_rangee():
    corps = "Lot 1\x1c1ʳᵉ tranche\x07Gros œuvre\x07\x1dLot 2\x07Façades\x07\x1d"
    assert texte_doc(word97(corps, zones=((3, "Attention\r"),))).split("\n") == ["Lot 1 1ʳᵉ tranche\tGros œuvre", "Attention", "Lot 2\tFaçades"]
    sans_mises_en_forme = "a\x07b\x07\x07" * 3 + "c\x07\x07\x07Fin\rSuite\r"
    assert texte_doc(word97(sans_mises_en_forme, zones=((sans_mises_en_forme.index("Fin"), "Attention\r"),))).split("\n") == [
        "a\tb", "a\tb", "a\tb", "c", "Fin", "Attention", "Suite"]


def test_deux_zones_de_la_meme_ligne_la_suivent_dans_l_ordre():
    zones = ((1, "première\r"), (5, "seconde\r"), (12, "autre\r"))
    assert texte_doc(word97("RÈGLEMENT\rObjet\rFin\r", zones=zones)).split("\n") == ["RÈGLEMENT", "première", "seconde", "Objet", "autre", "Fin"]


def test_des_ancres_dans_le_desordre_ne_repetent_pas_le_texte():
    """Un fichier piégé en ferait des Go."""
    zones = ((12, "autre"), (1, "première"))
    assert texte_doc(word97("RÈGLEMENT\rObjet\rFin\r", zones=zones)).split("\n") == ["RÈGLEMENT", "Objet", "autre", "première", "Fin"]


def test_une_zone_dont_l_ancre_est_perdue_n_est_pas_perdue():
    """Après la dernière ligne, il n'y a plus de ligne où la rattacher."""
    assert texte_doc(word97("Objet\rFin", zones=((8, "première\r"), (8, "seconde\r")))).split("\n") == ["Objet", "Fin", "première", "seconde"]


@pytest.mark.parametrize("supprime", [1, 0x81])
@pytest.mark.parametrize("morceau", [7, 40, 5000])
def test_ce_que_le_suivi_des_modifications_a_supprime_n_est_pas_lu(morceau, supprime):
    """L'acheteur a corrigé sa date sans accepter les modifications : l'ancienne est encore dans le fichier."""
    corps = "Article 6\rRemise des offres : le 10/02/2027 à 17 h 00 12/03/2027 à 12 h 00, délai de rigueur\rArticle 7\r"
    debut = corps.index("10/02")
    ancienne = (debut, debut + len("10/02/2027 à 17 h 00 "))
    assert texte_doc(word97(corps, supprimes=(ancienne,), morceau=morceau, supprime=supprime)) == (
        "Article 6\nRemise des offres : le 12/03/2027 à 12 h 00, délai de rigueur\nArticle 7")


# ─── D'après ce que le fichier est, pas son extension ─────────────────────────

def _docx(texte: str) -> bytes:
    from docx import Document

    document = Document()
    if texte:
        document.add_paragraph(texte)
    return octets_docx(document)


def test_un_docx_enregistre_en_doc_et_l_inverse():
    assert _lire(_docx("Article 1 : objet"), "CCAP.doc") == ("Article 1 : objet", None, None)
    assert _lire(word97("Article 1 : objet\r"), "CCAP.docx") == ("Article 1 : objet", None, None)


def _word_95() -> bytes:
    conteneur = Ole2(word97(REGLEMENT))
    return ole2({"WordDocument": b"\xdc\xa5" + conteneur.flux("WordDocument")[2:], "1Table": conteneur.flux("1Table")})


@pytest.mark.parametrize("octets", [
    word97(REGLEMENT, chiffre=True), _word_95(),
    ole2({"Workbook": bytes(5000)}), b"{\\rtf1 Article 1}", b"<html><body>Article 1", b"\xd0\xcf\x11\xe0old word", b"",
])
@pytest.mark.parametrize("nom", ["CCAP.doc", "CCAP.docx"])
def test_un_word_qui_ne_se_lit_pas_dit_quoi_faire(octets, nom):
    assert _lire(octets, nom) == ("", None, _WARN_TEXTE_ILLISIBLE)
    assert "enregistrez-le au format .docx ou PDF" in _WARN_TEXTE_ILLISIBLE


def test_un_ancien_word_demesure_n_est_pas_charge(monkeypatch, tmp_path):
    fichier = tmp_path / "CCTP.doc"
    fichier.write_bytes(word97(REGLEMENT))
    assert _lire(str(fichier))[0] == LU
    monkeypatch.setattr(document_processor, "_MAX_DOC", fichier.stat().st_size - 1)
    monkeypatch.setattr(document_processor, "_octets", lambda _source: pytest.fail("lu en entier"))
    assert _lire(str(fichier)) == ("", None, _WARN_TEXTE_ILLISIBLE)
    assert _lire(fichier.read_bytes()) == ("", None, _WARN_TEXTE_ILLISIBLE)


def test_un_word_qui_ne_porte_que_des_images_est_dit_numerise():
    assert _lire(word97("\x01\r\x08\r")) == ("", None, _WARN_SCANNED)
    assert _lire(_docx(""), "CCTP.docx") == ("", None, _WARN_SCANNED)


# ─── Des fichiers piégés ──────────────────────────────────────────────────────

def _altere(octets: bytes, flux: str, place: int, valeur: int) -> bytes:
    """Le même .doc, un entier de l'un de ses flux changé."""
    conteneur = Ole2(octets)
    contenus = {nom: bytearray(conteneur.flux(nom)) for nom in ("1Table", "WordDocument")}
    pack_into("<I", contenus[flux], place, valeur)
    return ole2({nom: bytes(contenu) for nom, contenu in contenus.items()})


def _place_des_morceaux(octets: bytes) -> int:
    return unpack_from("<I", Ole2(octets).flux("WordDocument"), 0x1A2)[0] + 6 + 5      # après une mise en forme et la longueur


def test_des_morceaux_qui_se_recouvrent():
    """Chaque morceau relirait tout le fichier : 64 Mo en feraient des To."""
    sain = word97("a" * 400, morceau=40)
    place = _place_des_morceaux(sain)
    assert texte_doc(_altere(sain, "1Table", place + 4 * 10, 400)) == "a" * 400
    with pytest.raises(DocIllisible, match="désordre"):
        texte_doc(_altere(sain, "1Table", place + 4 * 3, 4000))
    with pytest.raises(DocIllisible, match="plus de texte"):
        texte_doc(_altere(sain, "1Table", place + 4 * 10, 50_000))


def test_des_zones_de_texte_qui_se_recouvrent():
    sain = word97("Objet\r", zones=((0, "a" * 300 + "\r"), (0, "b" * 300 + "\r")))
    place = unpack_from("<I", Ole2(sain).flux("WordDocument"), 0x25A)[0]
    with pytest.raises(DocIllisible, match="désordre"):
        texte_doc(_altere(sain, "1Table", place + 4, 5000))


def test_des_passages_supprimes_qui_se_recouvrent():
    """Chacun effacerait de nouveau tout le texte : 64 Mo en portent treize millions. À l'envers ou au-delà du fichier, passés aussi."""
    def page(debut: int, fin: int) -> bytes:
        formes = bytearray(512)
        pack_into("<II", formes, 0, debut, fin)
        formes[8], formes[480:484], formes[511] = 240, b"\x03\x00\x08\x01", 1
        return bytes(formes)

    texte = b"a" * 1024 + page(0, 600) + page(1024, 0) + page(300, 1024) + page(700, 100_000)
    lu = bytearray(texte)
    _efface_le_supprime(lu, texte, pack("<9I", *range(5), 2, 3, 4, 5))
    assert bytes(lu) == b"\x02" * 600 + texte[600:]


@pytest.mark.parametrize("place, valeur", [(0, 0x7FFF_FFFF), (4, 0), (508, 0xFF00_0000), (508, 0x6600_0000)])
def test_une_page_de_mises_en_forme_abimee_ne_perd_pas_le_texte(place, valeur):
    sain = word97(REGLEMENT, supprimes=((5, 9),))
    document, tables = (Ole2(sain).flux(nom) for nom in ("WordDocument", "1Table"))
    page = 512 * unpack_from("<I", tables, unpack_from("<I", document, 0xFA)[0] + 8)[0]
    assert texte_doc(_altere(sain, "WordDocument", page + place, valeur)).split("\n")[1:] == LU.split("\n")[1:]


def test_un_doc_abime_se_lit_ou_leve_sans_tourner_en_rond():
    sain, tirage = word97(REGLEMENT, zones=((3, "Encadré\r"),), supprimes=((5, 9),)), random.Random(97)
    lus = 0
    for _ in range(600):
        octets = bytearray(sain)
        for _ in range(5):
            octets[tirage.randrange(512, len(octets))] = tirage.randrange(256)
        try:
            lus += len(texte_doc(bytes(octets))) <= 2 * len(sain)
        except (DocIllisible, Ole2Illisible, error, IndexError):
            lus += 1
    assert lus == 600


# ─── Au dépôt ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("en_archive", [False, True])
def test_un_doc_depose_est_lu_et_reconnu_a_son_texte(client, db_session, test_org, disque, recherches, en_archive):  # noqa: F811
    _ao(db_session, test_org.id)
    nom, contenu = "Document1.doc", word97(REGLEMENT)
    if en_archive:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(nom, contenu)
        nom, contenu = "DCE.zip", archive.getvalue()
    assert client.post(f"/api/projects/{PID}/documents", files={"file": (nom, contenu)}).status_code == 200
    _attendre()
    db_session.expire_all()
    piece = db_session.query(ProjectDocument).filter_by(project_id=PID).one()
    assert (piece.type, piece.extracted_text, piece.extraction_warning) == ("rc", LU, None)


# ─── La recherche des lots ────────────────────────────────────────────────────

class _Piece:
    def __init__(self, nom, texte, type_="rc"):
        self.id, self.file_name, self.file_url, self.type, self.extracted_text = nom, nom, f"/uploads/{nom}", type_, texte


@pytest.mark.parametrize("texte", [None, "[document volumineux - RC.doc]", LU])
def test_les_lots_d_un_reglement_en_doc(tmp_path, texte):
    (tmp_path / "RC.doc").write_bytes(word97(REGLEMENT))
    lots = lot_detector.detect_all_lots([_Piece("RC.doc", texte)], tmp_path)
    assert [(lot["id"], lot["nom"]) for lot in lots] == [("lot1", "Lot 01 — Gros œuvre"), ("lot2", "Lot 02 — Charpente, couverture")]


def test_une_piece_deja_lue_n_est_pas_relue_dans_l_api(tmp_path, monkeypatch):
    """Son texte est en base, ou la lecture isolée n'a rien pu en tirer : le fichier d'un client ne s'ouvre pas une seconde fois ici."""
    (tmp_path / "RC.doc").write_bytes(word97(REGLEMENT))
    monkeypatch.setattr(lot_detector, "texte_word", lambda _chemin: pytest.fail("fichier relu"))
    assert len(lot_detector.detect_all_lots([_Piece("RC.doc", LU)], tmp_path)) == 2
    assert lot_detector.detect_all_lots([_Piece("RC.doc", "")], tmp_path) == []


def test_le_docx_garde_son_lecteur():
    assert texte_docx(_docx("Article 1")) == "Article 1"
