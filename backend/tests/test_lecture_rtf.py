"""Les .rtf de l'acheteur : son cadre de mémoire, son DC1, son DC2 (relance d'un bailleur social, 1/01/2027).

Le dépôt les refusait : les trois pièces à remplir de ce dossier n'existaient pas pour Synorix. Le lecteur a été comparé à celui des .docx et des
.doc sur 165 vrais Word convertis en RTF : mêmes mots, et les cases à cocher en plus. Ici, des textes inventés."""
import io
import time
import zipfile

import pytest

from models.project import ProjectDocument
from services import document_processor
from services.document_processor import _WARN_TEXTE_ILLISIBLE, DocumentProcessor, texte_word
from services.lecture_rtf import RtfIllisible, rangees_rtf, texte_rtf
from services.upload_validation import sniff_matches_extension
from tests.test_depot_pieces_separees import PID, _ao, _attendre, disque, recherches  # noqa: F401

TETE = (r"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\fswiss\fcharset0 Arial;}{\f1\fnil\fcharset2 Wingdings;}{\f2\froman\fcharset238 Times CE;}"
        r"{\f3\ftech\fcharset2 Symbol;}}{\colortbl;\red0\green0\blue0;}{\stylesheet{\s0 Normal;}}{\info{\title Ancien titre}}")


def _rtf(corps: str) -> bytes:
    return (TETE + corps + "}").encode("latin-1")


def _lu(corps: str) -> str:
    return texte_rtf(_rtf(corps))


REGLEMENT = (r"\pard\plain\f0 R\'c8GLEMENT DE LA CONSULTATION\par Article 1 \endash  Objet : rempla\'e7er 12 fen\u234\'eatres de l\u8217\'92\'e9cole\par"
             r"\trowd\cellx4000\cellx9000\pard\intbl Lot\cell D\'e9signation\cell\row"
             r"\trowd\cellx4000\cellx9000\pard\intbl 02\cell Menuiseries\par ext\'e9rieures\cell\row"
             r"\pard Crit\'e8res de jugement des offres : valeur technique 60 %\par")
LU = """RÈGLEMENT DE LA CONSULTATION
Article 1 – Objet : remplaçer 12 fenêtres de l’école
Lot\tDésignation
02\tMenuiseries extérieures
Critères de jugement des offres : valeur technique 60 %"""


def test_le_texte_et_les_tableaux_dans_l_ordre():
    assert _lu(REGLEMENT) == LU
    assert list(rangees_rtf(_rtf(REGLEMENT)))[2:4] == [["Lot", "Désignation"], ["02", "Menuiseries extérieures"]]


@pytest.mark.parametrize("corps, lu", [
    (r"fen\'eatre \f2 \'e8\f0  \u9745? \{6\~m\'b2\}", "fenêtre č ☑ {6\u00a0m²}"),                 # page du document, de la police, accolades
    (r"{\uc2 \u8364 EU}12 \uc0\u8364 12 \uc1\u-4051 x{\f1 \'fe} oui", "€12 €12 ☒ oui"),           # signes de remplacement ; une case en Wingdings
    (r"prix{\v  masqu\'e9}{\deleted  supprim\'e9} ferme", "prix ferme"),
    (r"a{\*\inconnu cach\'e9}b{\pict\pngblip 89504e47}c{\header En-t\'eate}d{\*\bkmkstart x}e", "abcde"),
    (r'{\field{\*\fldinst HYPERLINK "https://exemple.fr"}{\fldrslt le site}} de l\rquote acheteur', "le site de l’acheteur"),
    ("une li\ngne cou\r\np\\'e9e", "une ligne coupée"),
    (r"{\shp{\*\shpinst{\sp{\sn x}{\sv 1}}{\shptxt\pard Cadre \'e0 remplir\par}}{\shprslt double}}Raison sociale :\par Suite",
     "Raison sociale :\nCadre à remplir\nSuite"),
])
def test_ce_que_word_montre_et_rien_d_autre(corps, lu):
    assert _lu(rf"\pard\f0 {corps}\par") == lu


def test_une_image_binaire_se_passe_d_un_coup():
    assert texte_rtf(_rtf(r"Avant {\pict\bin9 ") [:-1] + b"}{\\par}{{ } apr\\'e8s\\par}") == "Avant  après"
    assert texte_rtf(_rtf(r"Avant \bin4 ")[:-1] + b"}}}} apr\\'e8s\\par}") == "Avant  après"


@pytest.mark.parametrize("etat, case", [(r"\ffres1\ffdefres0", "☒"), (r"\ffres0\ffdefres1", "☐"), (r"\ffres25\ffdefres1", "☒"), (r"\ffres25\ffdefres0", "☐")])
def test_une_case_de_formulaire_dit_son_etat(etat, case):
    champ = rf"{{\field{{\*\fldinst {{ FORMCHECKBOX }}{{\*\formfield{{\fftype1{etat}{{\*\ffname Case1}}}}}}}}{{\fldrslt }}}}"
    assert _lu(rf"{champ} Seul  {champ} En groupement\par") == f"{case} Seul  {case} En groupement"


def test_les_champs_d_un_formulaire_gardent_leur_texte():
    champ = r"{\field{\*\fldinst { FORMTEXT }{\*\formfield{\fftype0{\*\ffname Nom}{\*\ffdeftext aucun}}}}{\fldrslt ......}}"
    assert _lu(rf"Nom : {champ}\par") == "Nom : ......"


@pytest.mark.parametrize("numero, lu", [
    (r"{\listtext\pard\plain 2.\tab}", "2. Délais"),
    (r"{\pntext\pard\plain a)\tab}", "a) Délais"),
    (r"{\listtext\pard\plain\f3\'b7\tab}", "- Délais"),
    (r"{\listtext\pard\plain\f3\u-3913?\tab}", "- Délais"),
    (r"{\listtext\pard\plain\f0 o\tab}", "- Délais"),                       # la puce creuse de Word, un « o » en Courier
    (r"{\listtext\pard\plain\f1\'a8\tab}", "☐ Délais"),
    (r"{\listtext\pard\plain\tab}", "Délais"),
])
def test_le_numero_ou_la_puce_d_une_liste(numero, lu):
    assert _lu(rf"{numero}\pard\f0 D\'e9lais\par") == lu


def test_un_numero_tout_seul_ne_se_montre_que_dans_un_tableau():
    """Word numérote aussi un paragraphe vide, et ne l'affiche que là où il compte : « 1 | Gros œuvre »."""
    seul = r"{\listtext\pard\plain 1.\tab}"
    assert _lu(rf"Avant\par{seul}\par{seul}Objet\par") == "Avant\n1. Objet"
    assert _lu(rf"\pard\intbl {seul}\cell Gros \u339?uvre\cell\row\pard\intbl{{\listtext\f3\'b7\tab}}\cell Toiture\cell\row") == "1.\tGros œuvre\nToiture"


def test_un_tableau_dans_une_case_suit_sa_rangee():
    dedans = r"\pard\intbl\itap2 Prix\nestcell 40 %\nestcell{\*\nesttableprops\trowd\cellx1\cellx2\nestrow}{\nonesttables\par}"
    assert _lu(rf"\pard\intbl Crit\'e8res\par{dedans}\pard\intbl\itap1\cell Pi\'e8ces\cell\row\pard Fin\par").split("\n")[-1] == "Fin"
    lignes = _lu(rf"\pard\intbl Crit\'e8res\par{dedans}\pard\intbl\itap1\cell Pi\'e8ces\cell\row\pard Fin\par")
    assert "Prix\t40 %" in lignes and lignes.index("Pièces") < lignes.index("Prix")


# ─── Des fichiers piégés ──────────────────────────────────────────────────────

def test_un_fichier_coupe_rend_ce_qu_il_porte():
    entier = _rtf(REGLEMENT)
    assert texte_rtf(entier[:-90]).startswith("RÈGLEMENT DE LA CONSULTATION\nArticle 1 – Objet")
    for fin in range(len(TETE), len(entier), 7):
        texte_rtf(entier[:fin])


@pytest.mark.parametrize("octets", [b"", b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"{\\rtf1" + b"{" * 50_000, b" {\\rtf1 Article 1}"])
def test_ce_qui_n_est_pas_un_rtf_leve(octets):
    with pytest.raises(RtfIllisible):
        texte_rtf(octets)


@pytest.mark.parametrize("motif", [r"{\pict 00}", r"{\b gras}", r"\par", r"{\listtext 1.\tab}\par", r"\'e9", r"\u233?", r"{\*\x{}", "}", r"\bin9999999 ",
                                   r"{\shp{\*\shpinst{\shptxt a\par}}}", r"\pard\intbl a\cell\row", r"{\fonttbl{\f1\fcharset2 W;}}"])
def test_un_fichier_piege_ne_tourne_pas_en_rond(motif):
    octets = _rtf(motif * (600_000 // len(motif)))
    debut = time.perf_counter()
    try:
        texte_rtf(octets)
    except RtfIllisible:
        pass
    assert time.perf_counter() - debut < 5


def test_un_rtf_demesure_n_est_pas_charge(monkeypatch, tmp_path):
    fichier = tmp_path / "CCTP.rtf"
    fichier.write_bytes(_rtf(REGLEMENT))
    assert texte_word(str(fichier)) == LU
    monkeypatch.setattr(document_processor, "_MAX_DOC", fichier.stat().st_size - 1)
    monkeypatch.setattr(document_processor, "_octets", lambda _source: pytest.fail("lu en entier"))
    assert DocumentProcessor().extract_ex(str(fichier), "CCTP.rtf") == ("", None, _WARN_TEXTE_ILLISIBLE)


# ─── Au dépôt ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("fin, octets, accepte", [
    (".rtf", _rtf("DC1"), True), (".doc", _rtf("DC1"), True), (".docx", _rtf("DC1"), False), (".pdf", _rtf("DC1"), False),
    (".rtf", b"PK\x03\x04xxxx", False), (".rtf", b"MZ\x90\x00", False), (".rtf", b"", False),
])
def test_un_rtf_se_reconnait_a_ses_premiers_octets(fin, octets, accepte):
    assert sniff_matches_extension(octets, fin) is accepte


@pytest.mark.parametrize("nom", ["Document1.rtf", "Document1.doc"])
@pytest.mark.parametrize("en_archive", [False, True])
def test_un_rtf_depose_est_lu_et_reconnu_a_son_texte(client, db_session, test_org, disque, recherches, nom, en_archive):  # noqa: F811
    _ao(db_session, test_org.id)
    contenu = _rtf(REGLEMENT)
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
