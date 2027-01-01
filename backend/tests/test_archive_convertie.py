"""Un dossier publié en .7z ou en .rar s'ouvre comme un ZIP : mêmes pièces, mêmes lots, mêmes plafonds, et rien ne reste sur le disque.

Archives et contenus inventés. Le .7z est écrit par libarchive, comme il est lu ; le .rar, qu'aucun outil libre n'écrit, l'est ici
octet par octet."""
import ctypes
import io
import os
import stat
import struct
import tempfile
import zipfile
import zlib

import pytest

from routers import projects as projects_mod
from services import archive_convertie, isolement, libreoffice_isole, stockage
from tests.test_archive_fichiers_laisses import _ecartes
from tests.test_depot_memes_noms import CCTP, DOCS, RC, _archive, _pieces, _zip, ao  # noqa: F401

avec_libarchive = pytest.mark.skipif(not archive_convertie.disponible(), reason="libarchive absente (paquet libarchive13t64)")
DOSSIER = (("DCE publié/Pièces/RC.pdf", RC), ("DCE publié/Lot 2/CCTP.pdf", CCTP), ("DCE publié/Plans/Façade.dwg", b"AC1032"))


@pytest.fixture(autouse=True)
def atelier(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNORIX_ARCHIVES_DIR", str(tmp_path / "archives"))
    (tmp_path / "archives").mkdir()
    return tmp_path / "archives"


def _7z(*membres) -> bytes:
    lib = ctypes.CDLL(archive_convertie._bibliotheque())
    lib.archive_write_new.restype = lib.archive_entry_new.restype = ctypes.c_void_p
    archive, place, ecrits = ctypes.c_void_p(lib.archive_write_new()), ctypes.create_string_buffer(4_000_000), ctypes.c_size_t()
    assert lib.archive_write_set_format_7zip(archive) == 0
    assert lib.archive_write_open_memory(archive, place, ctypes.c_size_t(len(place)), ctypes.byref(ecrits)) == 0
    for chemin, octets in membres:
        entree = ctypes.c_void_p(lib.archive_entry_new())
        lib.archive_entry_copy_pathname_w(entree, ctypes.c_wchar_p(chemin))
        lib.archive_entry_set_size(entree, ctypes.c_int64(len(octets)))
        lib.archive_entry_set_filetype(entree, ctypes.c_uint(stat.S_IFREG))
        lib.archive_entry_set_perm(entree, ctypes.c_uint(0o644))
        assert lib.archive_write_header(archive, entree) == 0
        lib.archive_write_data(archive, octets, ctypes.c_size_t(len(octets)))
        lib.archive_entry_free(entree)
    assert lib.archive_write_close(archive) == 0
    lib.archive_write_free(archive)
    return place.raw[:ecrits.value]


def _rar(*membres, protege: bool = False, noms_caches: bool = False) -> bytes:
    """Un RAR 4 sans compression ; ``protege`` : ses fichiers s'y disent chiffrés, ``noms_caches`` : jusqu'à leurs noms."""
    def bloc(genre: int, drapeaux: int, corps: bytes = b"") -> bytes:
        tete = struct.pack("<BHH", genre, drapeaux, 7 + len(corps)) + corps
        return struct.pack("<H", zlib.crc32(tete) & 0xFFFF) + tete

    octets = b"Rar!\x1a\x07\x00" + bloc(0x73, 0x80 if noms_caches else 0, bytes(6))
    for chemin, contenu in membres:
        nom = chemin.encode()
        octets += bloc(0x74, 0x8200 | (0x04 if protege else 0), struct.pack(
            "<IIBIIBBHI", len(contenu), len(contenu), 3, zlib.crc32(contenu), 0x5B214000, 20, 0x30, len(nom), 0o100644) + nom) + contenu
    return octets + bloc(0x7B, 0x4000)


def _rar5(*membres, renvoi: str = "") -> bytes:
    """Un RAR 5 sans compression ; ``renvoi`` : un dernier fichier de ce nom, que l'archive dit identique au premier."""
    def bloc(genre: int, drapeaux: int, corps: bytes = b"") -> bytes:
        corps = bytes([genre, drapeaux]) + corps
        tete = bytes([len(corps)]) + corps
        return struct.pack("<I", zlib.crc32(tete)) + tete

    def fichier(chemin: str, contenu: bytes, extra: bytes = b"") -> bytes:
        nom, taille = chemin.encode(), struct.pack("<BBB", len(contenu) & 0x7F | 0x80, len(contenu) >> 7 & 0x7F | 0x80, len(contenu) >> 14)
        return bloc(2, 3 if extra else 2, (bytes([len(extra)]) if extra else b"") + taille + b"\x04" + taille + b"\x00" + struct.pack(
            "<I", zlib.crc32(contenu)) + bytes([0, 1, len(nom)]) + nom + extra) + contenu

    octets = b"Rar!\x1a\x07\x01\x00" + bloc(1, 0, b"\x00") + b"".join(fichier(*membre) for membre in membres)
    if renvoi:
        cible = membres[0][0].encode()
        octets += fichier(renvoi, b"", bytes([len(cible) + 4, 5, 4, 0, len(cible)]) + cible)
    return octets + bloc(5, 0, b"\x00")


def _deposer(client, octets: bytes, nom: str):
    return client.post(DOCS, files={"file": (nom, octets, "application/octet-stream")})


FORMATS = pytest.mark.parametrize("faire, extension", [pytest.param(_7z, ".7z", marks=avec_libarchive), pytest.param(_rar, ".rar", marks=avec_libarchive), pytest.param(_rar5, ".rar", marks=avec_libarchive)],
    ids=["7z", "rar4", "rar5"])


@FORMATS
def test_le_dossier_s_ouvre_comme_un_zip(client, db_session, ao, atelier, faire, extension):  # noqa: F811
    r = _deposer(client, faire(*DOSSIER), f"DCE{extension}")
    assert r.status_code == 200, r.text
    assert _ecartes(r.json()) == [("Façade.dwg", "format")]
    par_zip = {nom: (p.type, p.related_lots, p.file_size) for nom, p in _pieces(db_session).items()}
    assert sorted(par_zip) == ["CCTP - Lot 2.pdf", "RC.pdf"] and par_zip["CCTP - Lot 2.pdf"][1] == ["2"] and par_zip["RC.pdf"][0] == "rc"
    assert list(atelier.iterdir()) == []


@FORMATS
def test_dans_le_zip_de_la_plateforme(client, db_session, ao, atelier, faire, extension):  # noqa: F811
    """Le .7z de l'acheteur porte lui-même un ZIP : les trois niveaux s'ouvrent. Posé en dernier et sans compression dans un .rar, ce
    ZIP se faisait prendre pour l'archive entière."""
    dedans = faire(*DOSSIER, ("DCE publié/Diagnostics.zip", _zip(("Amiante.pdf", CCTP))))
    r = _archive(client, (f"DCE publié{extension}", dedans))
    assert sorted(_pieces(db_session)) == ["Amiante.pdf", "CCTP - Lot 2.pdf", "RC.pdf"] and _ecartes(r) == [("Façade.dwg", "format")]
    assert list(atelier.iterdir()) == []


@FORMATS
def test_redepose_rien_ne_double(client, db_session, ao, faire, extension):  # noqa: F811
    _archive(client, *DOSSIER)
    r = _deposer(client, faire(*DOSSIER), f"DCE{extension}").json()
    assert sorted(r["deja_presentes"]) == ["CCTP.pdf", "RC.pdf"] and r["documents"] == []


@avec_libarchive
def test_un_fichier_abime_dans_l_archive_la_fait_refuser(client, db_session, ao):  # noqa: F811
    """Le dernier fichier ne se relit pas : sans ce refus, il entrerait au dossier à moitié vide, et rien ne le dirait."""
    octets = bytearray(_7z(("RC.pdf", RC), ("CCTP.pdf", b"%PDF-" + os.urandom(50_000))))
    octets[40_000] ^= 0xFF
    r = _deposer(client, bytes(octets), "DCE.7z")
    assert r.status_code == 400 and _pieces(db_session) == {}


@avec_libarchive
@pytest.mark.parametrize("nom, octets, constat", [
    ("DCE.7z", b"7z\xbc\xaf\x27\x1c" + b"abime" * 20, "ne s’ouvre pas ici"), ("DCE.rar", _rar(*DOSSIER)[:-180], "ne s’ouvre pas ici"),
    ("DCE.rar", _rar5(*DOSSIER, renvoi="Lot 3/CCTP.pdf"), "ne s’ouvre pas ici"),
    ("DCE.rar", _rar(*DOSSIER, protege=True), "est protégée par un mot de passe"),
    ("DCE.rar", _rar(*DOSSIER, noms_caches=True), "est protégée par un mot de passe")],
    ids=["abimee", "coupee", "renvoi", "mot-de-passe", "noms-caches"])
def test_une_archive_qui_ne_s_ouvre_pas_le_dit_et_n_entre_pas(client, db_session, ao, atelier, nom, octets, constat):  # noqa: F811
    r = _deposer(client, octets, nom)
    assert r.status_code == 400 and constat in r.json()["detail"] and "Décompressez-la sur votre appareil" in r.json()["detail"]
    assert _pieces(db_session) == {} and list(atelier.iterdir()) == []
    r = _archive(client, ("RC.pdf", RC), (f"Annexes/{nom}", octets))
    assert _ecartes(r) == [(nom, "illisible")] and list(_pieces(db_session)) == ["RC.pdf"]


def test_sans_le_programme_elle_reste_dehors_et_le_dit(client, db_session, ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(archive_convertie, "disponible", lambda: False)
    r = _deposer(client, _rar(*DOSSIER), "DCE.rar")
    assert r.status_code == 400 and "Décompressez-la sur votre appareil" in r.json()["detail"]
    assert _ecartes(_archive(client, ("RC.pdf", RC), ("DCE.rar", _rar(*DOSSIER)))) == [("DCE.rar", "format")]


def test_un_autre_contenu_sous_cette_extension_est_refuse(client, db_session, ao):  # noqa: F811
    assert _deposer(client, b"MZ" + bytes(40), "DCE.7z").status_code == 415
    assert _deposer(client, b"PK\x03\x04" + bytes(40), "DCE.rar").status_code == 415


@avec_libarchive
def test_un_texte_qui_nomme_des_fichiers_du_serveur_n_en_recopie_aucun(tmp_path):
    """Le format mtree de libarchive : « contents= » ferait entrer dans le dossier un fichier lu sur le serveur."""
    (tmp_path / "secret").write_bytes(b"cle")
    liste = f"#mtree\nRC.pdf type=file contents={tmp_path / 'secret'}\n".encode()
    with pytest.raises(archive_convertie.ArchiveNonOuverte) as refus, archive_convertie.en_zip(io.BytesIO(liste), 10**6):
        pass
    assert refus.value.raison == "echec"


@avec_libarchive
def test_plus_lourde_que_son_plafond_elle_est_rejetee_sans_remplir_le_disque(client, db_session, ao, atelier, monkeypatch):  # noqa: F811
    monkeypatch.setattr(projects_mod, "_ZIP_RATIO_MIN_DECLARED", 200_000)
    vus = []
    reel = archive_convertie._convertir
    monkeypatch.setattr(archive_convertie, "_convertir", lambda base, entree, octets_max, pendant: vus.append(octets_max) or reel(
        base, entree, octets_max, pendant))
    bombe = _7z(("RC.pdf", b"%PDF-" + bytes(3_000_000)))
    assert len(bombe) < 2000
    r = _deposer(client, bombe, "DCE.7z")
    assert r.status_code == 413 and "trop lourde" in r.json()["detail"] and vus == [200_000]
    r = client.post(DOCS, files={"file": ("DCE.zip", _zip(("DCE.7z", bombe)), "application/zip")})
    assert r.status_code == 413 and _pieces(db_session) == {}
    assert list(atelier.iterdir()) == []


@avec_libarchive
def test_le_disque_presque_plein_est_dit_comme_ailleurs(client, db_session, ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stockage, "_place_du_disque", lambda: 50_000)
    r = _deposer(client, _7z(("RC.pdf", b"%PDF-" + bytes(3_000_000))), "DCE.7z")
    assert r.status_code == 507 and r.json()["detail"] == stockage.MSG_DISQUE


@avec_libarchive
def test_le_zip_rouvert_compte_dans_la_place_du_disque(client, db_session, ao, monkeypatch):  # noqa: F811
    """Ouverte, l'archive tient deux fois sur le disque le temps de la lecture : ses fichiers, et le ZIP où ils sont lus."""
    poids = 1_000_000
    for place, attendu in ((poids * 1.5, 507), (poids * 2.5, 200)):
        monkeypatch.setattr(stockage, "_place_du_disque", lambda place=place: place)
        assert _deposer(client, _7z(("RC.pdf", b"%PDF-" + os.urandom(poids))), "DCE.7z").status_code == attendu


@avec_libarchive
def test_une_archive_deja_en_cours_d_ouverture(client, db_session, ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(archive_convertie, "_ATTENTE_S", 0.05)
    with libreoffice_isole.une_place(1, AssertionError):
        assert _deposer(client, _7z(*DOSSIER), "DCE.7z").status_code == 503
        r = client.post(DOCS, files={"file": ("DCE.zip", _zip(("RC.pdf", RC), ("DCE.7z", _7z(*DOSSIER))), "application/zip")})
    assert r.status_code == 503 and _pieces(db_session) == {}


@avec_libarchive
def test_un_fichier_en_memoire_ou_deja_sur_le_disque(tmp_path):
    octets = _7z(*DOSSIER)
    sur_disque, recu = tmp_path / "recu.7z", tempfile.SpooledTemporaryFile(max_size=10**6)
    sur_disque.write_bytes(octets)
    recu.write(octets)
    for source in (io.BytesIO(octets), open(sur_disque, "rb"), recu):
        with source, archive_convertie.en_zip(source, 10**6) as ouverte, zipfile.ZipFile(ouverte) as zf:
            assert {i.filename: zf.read(i) for i in zf.infolist() if not i.is_dir()} == dict(DOSSIER)
            source.seek(0)
            assert source.read() == octets


@avec_libarchive
def test_le_programme_lit_une_archive_qui_a_un_nom(tmp_path, atelier, monkeypatch):
    """Ubuntu (AppArmor) refuse à un programme isolé un fichier temporaire sans nom : chaque .7z y était dit « ne s'ouvre pas », ailleurs
    jamais. Un envoi en est un."""
    lus, reel = [], isolement.executer

    def executer(*args, entree, **autres):
        chemin = os.readlink(f"/proc/self/fd/{entree.fileno()}")
        lus.append((os.path.dirname(os.path.dirname(chemin)), os.path.samestat(os.stat(chemin), os.fstat(entree.fileno()))))
        return reel(*args, entree=entree, **autres)

    monkeypatch.setattr(isolement, "executer", executer)
    with tempfile.TemporaryFile() as envoi:
        envoi.write(_7z(*DOSSIER))
        with archive_convertie.en_zip(envoi, 10**6) as ouverte:
            assert len(zipfile.ZipFile(ouverte).namelist()) == len(DOSSIER) and lus == [(str(atelier), True)] and list(atelier.iterdir()) == []


@avec_libarchive
def test_la_copie_de_l_archive_compte_dans_la_place_du_disque(client, db_session, ao, monkeypatch):  # noqa: F811
    vus = []
    monkeypatch.setattr(archive_convertie, "_convertir", lambda base, entree, octets_max, pendant: vus.append(octets_max) or (base / "sortie.zip").write_bytes(_zip(("RC.pdf", RC))))
    monkeypatch.setattr(stockage, "_place_du_disque", lambda: 9_000_000)
    octets = _7z(("RC.pdf", b"%PDF-" + os.urandom(1_000_000)))
    assert _deposer(client, octets, "DCE.7z").status_code == 200 and vus == [9_000_000 - len(octets)]
