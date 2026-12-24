"""Regression test for the CP437/CP850/CP1252 filename decoding bug.

Real-world reproduction: a French Windows ZIP containing the file
'CARNET DE DÉTAIL.pdf' arrives with bytes b'CARNET DE D\\x90TAIL.pdf'.
Python's zipfile module decodes CP437, mapping 0x90 to 'É' (U+00C9).
However, in some pipelines the byte was first treated as Latin-1, which
produces U+0090 (a DCS control char) and breaks downstream display.

Without the UTF-8 flag, the decoder now takes the bytes as UTF-8 when they are
valid UTF-8 (a Mac), else as CP850 or CP1252, whichever reads more like French.
"""
import io
import struct
import unicodedata
import zipfile
import zlib

import pytest

from routers.projects import _membres


class _Member:
    def __init__(self, filename: str, flag: int = 0):
        self.filename = filename
        self.flag_bits = flag

    def is_dir(self):
        return False


def _decode_zip_entry_name(member) -> str:
    """Le nom que l'extraction donne à ce membre."""
    ((_, _, nom, _),) = _membres(type("Archive", (), {"infolist": lambda self: [member]})(), ("DCE",))
    return nom


def test_clean_unicode_filename_passthrough():
    m = _Member("Mon Document.pdf", flag=0x800)  # UTF-8 flag
    assert _decode_zip_entry_name(m) == "Mon Document.pdf"


def test_french_accent_uppercase_recovered_from_cp437():
    """Python's CP437 decode of 0x90 = U+00C9 ('É'). Should pass through."""
    m = _Member("CARNET DE DÉTAIL.pdf")
    assert _decode_zip_entry_name(m) == "CARNET DE DÉTAIL.pdf"


def test_legacy_control_char_u0090_sanitized():
    """Bug case: filename already contains the U+0090 control char.
    Original bytes are gone, but at least the result must not contain
    control chars."""
    m = _Member("CARNET DE DTAIL.pdf")
    out = _decode_zip_entry_name(m)
    for c in out:
        assert ord(c) >= 0x20 and not 0x7F <= ord(c) < 0xA0
    assert "TAIL" in out


def test_legacy_control_char_u0082_sanitized():
    m = _Member("DTAIL.pdf")
    out = _decode_zip_entry_name(m)
    for c in out:
        assert ord(c) >= 0x20 or c in "\t\n\r"


def test_path_traversal_stripped():
    """Filename can't be relative path — only the basename survives."""
    m = _Member("../../../etc/passwd")
    out = _decode_zip_entry_name(m)
    assert "/" not in out and "\\" not in out
    assert out.endswith("passwd")


def test_invalid_chars_replaced():
    m = _Member('weird<file>:name|.pdf')
    out = _decode_zip_entry_name(m)
    for ch in '<>:"|?*':
        assert ch not in out


def test_empty_filename_falls_back_to_default():
    m = _Member("")
    out = _decode_zip_entry_name(m)
    assert out == "fichier_sans_nom"


@pytest.mark.parametrize("codage", ["utf-8", "cp850", "cp1252"])
@pytest.mark.parametrize("nom", [
    "Règlement de la consultation.pdf", "RÈGLEMENT DE LA CONSULTATION.pdf", "Pièces écrites Lot n°3.pdf", "Bâtiment A - Fenêtres.pdf",
    "CCTP lots 1à5.pdf", "Avis à tous les candidats.pdf", "Notice d’accessibilité.docx", "Lot 3 – Façades.pdf", "RC–CCAP.pdf",
    "Mémoire œuvre.docx", "ÉCOLE - Été 2027.pdf", "Lot°8 Ça.pdf",
])
def test_un_nom_accentue_se_lit_quel_que_soit_son_codage(nom, codage):
    """Sans le drapeau UTF-8, Python lit les octets en CP437. Un Mac écrit pourtant de l'UTF-8, et « Règlement.pdf » devenait
    « R├¿glement.pdf » ; une plateforme du CP1252, et « RÞglement.pdf » : ni l'un ni l'autre n'était reconnu."""
    try:
        octets = nom.encode(codage)
    except UnicodeEncodeError:
        pytest.skip(f"{codage} ne sait pas l'écrire")
    assert _decode_zip_entry_name(_Member(octets.decode("cp437"))) == nom


def test_un_nom_ecrit_aussi_a_part_en_utf8():
    """WinZip et WinRAR : le nom en CP437 où « È » et « ’ » deviennent « ? », et le vrai dans un champ à part, que zipfile lit."""
    vrai, pauvre = "RÈGLEMENT – L’ÉCOLE.pdf", "R?GLEMENT ? L??COLE.pdf"
    membre = zipfile.ZipInfo(pauvre)
    champ = struct.pack("<BL", 1, zlib.crc32(pauvre.encode())) + vrai.encode()
    membre.extra = struct.pack("<HH", 0x7075, len(champ)) + champ
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(membre, b"%PDF-1.4")
    with zipfile.ZipFile(archive) as z:
        (lu,) = z.infolist()
        assert not lu.flag_bits & 0x800 and _decode_zip_entry_name(lu) == vrai and z.read(lu) == b"%PDF-1.4"


def test_une_vraie_archive_de_mac():
    """Des accents en deux signes (NFD), et aucun drapeau : ce que range l'utilitaire d'archive d'un Mac."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("Reglement.pdf", b"%PDF-1.4")
    brut, ecrit = "Reglement.pdf".encode(), unicodedata.normalize("NFD", "Règlement.pdf").encode()
    octets = archive.getvalue().replace(brut, ecrit)
    for signature, position in ((b"PK\x03\x04", 26), (b"PK\x01\x02", 28)):              # la longueur du nom, deux fois annoncée
        i = octets.index(signature) + position
        octets = octets[:i] + struct.pack("<H", len(ecrit)) + octets[i + 2:]
    fin = octets.rindex(b"PK\x05\x06")
    taille, debut = struct.unpack("<II", octets[fin + 12:fin + 20])
    ajout = len(ecrit) - len(brut)
    octets = octets[:fin + 12] + struct.pack("<II", taille + ajout, debut + ajout) + octets[fin + 20:]
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        (membre,) = z.infolist()
        assert membre.filename != "Règlement.pdf" and _decode_zip_entry_name(membre) == "Règlement.pdf" and z.read(membre) == b"%PDF-1.4"
