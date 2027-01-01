"""Les anciens fichiers Office (.xls, .doc) : leur conteneur est lu sans jamais tourner en rond ni prendre toute la mémoire.

Un .xls de 4 Ko dont une chaîne revient sur elle-même occupait un fil de l'API pour toujours, et sa mémoire montait sans fin : tout le site
en pâtissait."""
import io
import random
import re
import signal
from pathlib import Path
from struct import pack_into, unpack_from

import pytest
import xlrd
import xlwt

from services.document_processor import _WARN_TABLEUR_ILLISIBLE, DocumentProcessor
from services.dpgf_checker import check_dpgf
from services.lecture_xls import feuilles_xls, ouvrir_xls
from services.lots_tableur import detect_lots_from_excel
from services.ole2 import Ole2, Ole2Illisible
from tests.ole2_fabrique import LIBRE, ole2

BACKEND = Path(__file__).resolve().parent.parent


class TourneEnRond(BaseException):
    """Pas une `Exception` : le produit rattrape les siennes et rendrait « illisible », comme si de rien n'était."""


@pytest.fixture(autouse=True)
def vingt_secondes():
    """Une lecture sans fin échoue ici, au lieu de bloquer tout le passage."""
    def assez(*_):
        raise TourneEnRond

    avant = signal.signal(signal.SIGALRM, assez)
    signal.alarm(20)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, avant)


def _hasard(taille: int) -> bytes:
    return random.Random(taille).randbytes(taille)


def _classeur(feuilles: int = 1, loin: bool = False) -> bytes:
    classeur = xlwt.Workbook()
    for i in range(feuilles):
        feuille = classeur.add_sheet(f"Lot {i + 1}")
        feuille.write(0, 0, "Désignation")
        feuille.write(0, 1, 12.5)
        if loin:
            feuille.write(65535, 255, 1.0)
    sortie = io.BytesIO()
    classeur.save(sortie)
    return sortie.getvalue()


def _secteur(octets, place: int) -> int:
    """Où commence, dans le fichier, le secteur que désigne ce champ de l'en-tête."""
    return 512 * (unpack_from("<I", octets, place)[0] + 1)


# ─── Lire ce qu'il porte ──────────────────────────────────────────────────────

@pytest.mark.parametrize("secteur", [512, 4096])
def test_chaque_flux_est_rendu_a_l_octet_pres(secteur):
    flux = {f"f{n}": _hasard(n) for n in (0, 1, 63, 64, 65, 511, 512, 4095, 4096, 4097, 200_000)}
    conteneur = Ole2(ole2(flux, secteur))
    assert {nom: conteneur.flux(nom) for nom in flux} == flux


def test_un_fichier_de_plus_de_sept_megaoctets():
    """Sa table ne tient plus dans l'en-tête : elle se suit de secteur en secteur."""
    gros = _hasard(16 << 20)
    conteneur = Ole2(ole2({"avant": b"a", "Gros": gros, "après": _hasard(5000)}))
    assert conteneur.flux("Gros") == gros and conteneur.flux("après") == _hasard(5000)


def test_le_premier_nom_trouve_sans_regarder_la_casse():
    conteneur = Ole2(ole2({"BOOK": b"ancien", "autre": b"x"}))
    assert conteneur.flux("Workbook", "Book") == b"ancien"
    assert conteneur.flux("Workbook") is None


def test_un_classeur_d_excel_95_s_appelle_book():
    assert ouvrir_xls(ole2({"Book": Ole2(_classeur()).flux("Workbook")})).sheet_names() == ["Lot 1"]


def test_un_classeur_aux_centaines_d_objets_incorpores():
    """xlrd échoue au-delà de 249 entrées."""
    classeur = Ole2(_classeur()).flux("Workbook")
    assert ouvrir_xls(ole2({**{f"objet {i}": b"x" for i in range(400)}, "Workbook": classeur})).sheet_by_index(0).row_values(0) == ["Désignation", 12.5]


def test_le_flux_d_un_objet_incorpore_n_est_pas_celui_du_document():
    octets = bytearray(ole2({"ObjectPool": b"", "WordDocument": b"un autre document"}))
    premier = _secteur(octets, 0x30) + 128
    octets[premier + 0x42] = 1                                    # un dossier…
    pack_into("<3I", octets, premier + 0x44, LIBRE, LIBRE, 2)     # … qui contient l'autre entrée
    conteneur = Ole2(bytes(octets))
    assert conteneur.flux("WordDocument") is None and conteneur.flux("ObjectPool") is None


# ─── Des fichiers piégés ou abîmés ────────────────────────────────────────────

def _petite_chaine_en_boucle() -> bytes:
    octets = bytearray(ole2({"Workbook": Ole2(_classeur()).flux("Workbook")[:2000]}))
    pack_into("<I", octets, _secteur(octets, 0x3C) + 4 * 5, 0)
    return bytes(octets)


def _repertoire_entrelace() -> bytes:
    """Chaque entrée mène deux fois à la suivante : deux puissance soixante chemins."""
    octets = bytearray(ole2({f"f{i}": b"" for i in range(60)}))
    for i in range(1, 60):
        pack_into("<II", octets, _secteur(octets, 0x30) + 128 * i + 0x44, i + 1, i + 1)
    return bytes(octets)


def _chaines_en_boucle(place: int) -> bytes:
    """La chaîne qui part de ce champ de l'en-tête revient sur son premier secteur."""
    octets = bytearray(ole2({"Workbook": _hasard(9000), "petit": b"x"}))
    debut, = unpack_from("<I", octets, place)
    pack_into("<I", octets, _secteur(octets, 0x4C) + 4 * debut, debut)
    return bytes(octets)


def _table_repetee() -> bytes:
    """Quatre mégaoctets de places qui désignent toutes le même secteur : lues une à une, cinq cents mégaoctets de table."""
    octets = bytearray(4 << 20)
    octets[:512] = ole2({"Workbook": b"x"})[:512]
    pack_into("<110I", octets, 0x48, 1, *[5] * 109)
    pack_into("<I", octets, 0x44, 0)
    for n in range(len(octets) // 512 - 1):
        pack_into("<128I", octets, 512 * (n + 1), *[5] * 127, n + 1)
    return bytes(octets)


def _places_en_boucle() -> bytes:
    """Le secteur qui dit où est la table n'en dit rien, et renvoie à lui-même."""
    octets = bytearray(ole2({}).ljust(4096, b"\0"))
    pack_into("<I", octets, 0x44, 5)
    pack_into("<109I", octets, 0x4C, *[LIBRE] * 109)
    pack_into("<128I", octets, 512 * 6, *[LIBRE] * 127, 5)
    return bytes(octets)


PIEGES = {
    "petite chaîne en boucle": _petite_chaine_en_boucle, "répertoire entrelacé": _repertoire_entrelace, "places en boucle": _places_en_boucle,
    "répertoire en boucle": lambda: _chaines_en_boucle(0x30), "petite table en boucle": lambda: _chaines_en_boucle(0x3C), "table répétée": _table_repetee,
}


@pytest.mark.parametrize("piege", PIEGES)
def test_un_xls_piege_est_dit_illisible_tout_de_suite(piege, tmp_path):
    fichier = tmp_path / "DPGF.xls"
    fichier.write_bytes(PIEGES[piege]())
    assert DocumentProcessor().extract_ex(str(fichier), "DPGF.xls") == ("", None, _WARN_TABLEUR_ILLISIBLE)
    assert not [lot for lot in detect_lots_from_excel(str(fichier)) if lot["id"] != "!!"]
    assert check_dpgf(fichier)["warnings"][0].startswith("Tableur non lisible en l’état")


def test_la_table_ne_pese_pas_plus_que_le_fichier():
    assert 4 * len(Ole2(_table_repetee())._table) <= 4 << 20


def test_un_conteneur_abime_ne_leve_qu_une_seule_erreur():
    """Coupé ou altéré n'importe où : un résultat, ou « illisible »."""
    sain, tirage = ole2({"Workbook": _hasard(9000), "petit": _hasard(700)}), random.Random(45)
    for essai in range(400):
        octets = bytearray(sain[:tirage.randrange(len(sain))] if essai % 2 else sain)
        for _ in range(6):
            if octets:
                pack_into("<B", octets, tirage.randrange(min(len(octets), 1 << 14)), tirage.choice((0, 1, 5, 127, 254, 255)))
        try:
            Ole2(bytes(octets)).flux("Workbook", "petit")
        except Ole2Illisible:
            pass


@pytest.mark.parametrize("octets, motif", [
    (b"", "pas un conteneur"), (b"PK\x03\x04" + ole2({"Workbook": b"x"})[4:], "pas un conteneur"), (ole2({})[:511], "pas un conteneur"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "taille de secteur"), (ole2({})[:512], "répertoire"),
])
def test_ce_n_est_pas_un_conteneur(octets, motif):
    with pytest.raises(Ole2Illisible, match=motif):
        Ole2(octets)


# ─── Le classeur ──────────────────────────────────────────────────────────────

def test_une_cellule_tout_au_bout_ne_remplit_pas_la_memoire():
    classeur = ouvrir_xls(_classeur(feuilles=2, loin=True))
    for feuille in feuilles_xls(classeur):
        assert (feuille.nrows, feuille.row_len(0), feuille.row_len(1), feuille.row_len(65535)) == (65536, 2, 0, 256)
        assert sum(ouverte is not None for ouverte in classeur._sheet_list) == 1      # une seule feuille à la fois


def test_les_deux_cent_cinquante_cinq_premieres_feuilles():
    noms = [feuille.name for feuille in feuilles_xls(ouvrir_xls(_classeur(feuilles=300)))]
    assert len(noms) == 255 and noms[-1] == "Lot 255"


def test_ce_que_dit_xlrd_ne_va_pas_au_journal():
    """Laissé à lui-même, il écrit ses remarques, dont le nom des feuilles, sur la sortie du serveur."""
    assert isinstance(ouvrir_xls(_classeur()).logfile, io.StringIO)


def test_un_classeur_sans_feuille_leve_l_erreur_d_xlrd():
    with pytest.raises(xlrd.XLRDError):
        ouvrir_xls(ole2({"WordDocument": _hasard(5000)}))


def test_personne_d_autre_n_ouvre_un_xls():
    """xlrd ne reçoit jamais le fichier d'un client : seulement le classeur, sorti de son conteneur."""
    ailleurs = [f"{f.relative_to(BACKEND)}" for dossier in ("services", "routers", "tasks", "scripts") for f in (BACKEND / dossier).rglob("*.py")
                if re.search(r"xlrd\.open_workbook\(|\bCompDoc\b|xlrd\.compdoc", f.read_text(encoding="utf-8")) and f.name != "lecture_xls.py"]
    assert ailleurs == []


@pytest.mark.parametrize("textes", [3, 4_000], ids=["un bloc", "plusieurs blocs"])
@pytest.mark.parametrize("accent", ["é", "œ"], ids=["un octet", "deux octets"])
def test_un_classeur_qui_annonce_plus_de_textes_qu_il_n_en_contient_se_lit(textes, accent):
    """Un logiciel d'économiste y écrit le nombre de cases de texte, répétitions comprises. Excel l'ouvre, et les treize tableaux de prix
    d'un même dossier étaient dits « abîmés »."""
    classeur = xlwt.Workbook()
    feuille = classeur.add_sheet("LOT 01")
    for i in range(textes):
        feuille.write(i, 0, f"Ouvrage n{accent} {i}")
        feuille.write(i, 1, "ens")
    feuille.write_rich_text(1, 2, [("Fourniture", xlwt.easyfont("bold true")), " et pose"])       # un texte à deux écritures
    sortie = io.BytesIO()
    classeur.save(sortie)
    octets = bytearray(sortie.getvalue())
    ecrits = (2 * textes + 1).to_bytes(4, "little") + (textes + 2).to_bytes(4, "little")
    assert octets.count(ecrits) == 1
    place = octets.index(ecrits) + 4
    octets[place:place + 4] = (2 * textes + 1).to_bytes(4, "little")
    with pytest.raises(AssertionError):
        xlrd.open_workbook(file_contents=bytes(octets), logfile=io.StringIO())

    lues = next(feuilles_xls(ouvrir_xls(bytes(octets))))
    assert lues.nrows == textes
    assert [lues.cell_value(i, 0) for i in (0, textes - 1)] == [f"Ouvrage n{accent} 0", f"Ouvrage n{accent} {textes - 1}"]
    assert (lues.cell_value(textes - 1, 1), lues.cell_value(1, 2)) == ("ens", "Fourniture et pose")
