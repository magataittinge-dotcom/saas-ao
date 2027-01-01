"""Un ancien Word (.doc) se lit avec les numéros que Word calcule à l'affichage, comme un .docx (`services/numeros_doc.py`).

Plougonvelin, lot 6 : la trame de mémoire de l'acheteur, en .doc, n'a dans son fichier que « Moyens humains » et son rang dans une liste. Sans ses
numéros, elle n'avait plus de chapitres : le plan du mémoire suivait les critères du règlement et disait « Aucun plan imposé ». Comparé à
LibreOffice sur cinquante .doc réels ; ici, des textes inventés."""
import random
from struct import error, pack_into, unpack_from

import pytest

from services.lecture_doc import DocIllisible, rangees_doc, texte_doc
from services.listes_texte import Repere, reperes
from services.ole2 import Ole2
from services.parties_annoncees import listes_du_memoire
from tests.ole2_fabrique import ole2
from tests.word97_fabrique import niveau, word97

TITRES = [niveau("%1.", 3, style=1), niveau("%1.%2", 3, style=2)] + [niveau("") for _ in range(7)]
TITRES[1] = niveau("%1.%2", 0, style=2)
PUCES = [niveau("\uf0b7", 23)]
STYLES = [(None, None, None), (1, None, 0), (1, None, 0), (None, None, 1), None]
TRAME = ("Cadre du mémoire technique\rMoyens humains\rEffectif prévu sur le chantier\rNombre de personnes :\x07\x07\x1d\rEffectif mobilisable\r"
         "Une puce\rDélais d’exécution\rPlanning prévisionnel\rGestion du chantier\rGestion des nuisances\rGestion des déchets\rPériode de garantie\r")
RANGS = {"Moyens": (1, None, None), "Effectif": (2, None, None), "Une puce": (0, 2, 0), "Délais": (1, None, None), "Planning": (2, None, None),
         "Gestion du": (1, None, None), "Gestion des": (2, None, None), "Période": (3, None, None)}
LU = """Cadre du mémoire technique
A. Moyens humains
A.1 Effectif prévu sur le chantier
Nombre de personnes :
A.2 Effectif mobilisable
- Une puce
B. Délais d’exécution
B.1 Planning prévisionnel
C. Gestion du chantier
C.1 Gestion des nuisances
C.2 Gestion des déchets
D. Période de garantie"""
LISTES = {"modeles": [TITRES, PUCES], "listes": [(0, {}), (1, {})], "styles": STYLES}


@pytest.mark.parametrize("morceau", [3, 40, 5000])
def test_les_numeros_des_titres_et_les_puces(morceau):
    """Le numéro vient de la liste du style, de celle d'un style dont il hérite (« Période de garantie »), ou de celle du paragraphe ; un
    paragraphe vide d'un tableau n'en prend pas."""
    assert texte_doc(word97(TRAME, morceau=morceau, rangs=RANGS, **LISTES)) == LU


def test_la_trame_en_doc_donne_ses_chapitres():
    texte = texte_doc(word97(TRAME, rangs=RANGS, **LISTES))
    [liste] = listes_du_memoire([{"texte": texte, "source": {}, "cadre": True}])
    assert [(p["numero"], p["libelle"], [(q["numero"], q["libelle"]) for q in p["sous"]]) for p in liste["parties"]] == [
        ("A", "Moyens humains", [("A.1", "Effectif prévu sur le chantier"), ("A.2", "Effectif mobilisable")]),
        ("B", "Délais d’exécution", [("B.1", "Planning prévisionnel")]),
        ("C", "Gestion du chantier", [("C.1", "Gestion des nuisances"), ("C.2", "Gestion des déchets")]),
        ("D", "Période de garantie", [])]


def _un_a_un(niveaux: list, listes: list, rangs: dict, corps: str) -> list[str]:
    return texte_doc(word97(corps, modeles=[niveaux], listes=listes, rangs=rangs)).split("\n")


def test_une_liste_reprise_repart_a_son_seul_niveau():
    """« D.1 », et non « A.1 », sous la quatrième partie ; les suivants continuent."""
    rangs = {"Partie": (0, 1, 0), "Point": (0, 1, 1), "Repris": (0, 2, 1)}
    assert _un_a_un(TITRES, [(0, {}), (0, dict.fromkeys(range(9), 1))], rangs, "Partie\rPartie\rPoint a\rPoint b\rRepris c\rRepris d\rPartie\r") == [
        "A. Partie", "B. Partie", "B.1 Point a", "B.2 Point b", "B.1 Repris c", "B.2 Repris d", "C. Partie"]


def test_un_depart_et_un_niveau_changes():
    rangs = {"Article": (0, 1, 0), "Suite": (0, 2, 0)}
    assert _un_a_un([niveau("Article %1 –")], [(0, {0: 5}), (0, {0: niveau("%1)", 4, depart=3)})], rangs, "Article dit\rArticle dit\rSuite\r") == [
        "Article 5 – Article dit", "Article 6 – Article dit", "c) Suite"]


@pytest.mark.parametrize(("format_", "premier", "second"), [(0, "1", "2"), (1, "I", "II"), (2, "i", "ii"), (3, "A", "B"), (4, "a", "b"), (5, "1er", "2e"),
                                                            (22, "01", "02")])
def test_les_formats(format_, premier, second):
    assert _un_a_un([niveau("%1.", format_)], [(0, {})], {"P": (0, 1, 0)}, "P\rP\r") == [f"{premier}. P", f"{second}. P"]


def test_un_niveau_qui_ne_repart_pas_et_des_articles_en_chiffres():
    """« Article II » puis « 2.1 » ; ses alinéas se comptent d'un bout à l'autre."""
    niveaux = [niveau("Article %1", 1), niveau("%1.%2", drapeaux=4 | 8, limite=0), *TITRES[2:]]
    rangs = {"Titre": (0, 1, 0), "Alinéa": (0, 1, 1)}
    assert _un_a_un(niveaux, [(0, {})], rangs, "Titre\rAlinéa\rTitre\rAlinéa\r") == ["Article I Titre", "1.1 Alinéa", "Article II Titre", "2.2 Alinéa"]


def test_un_tableau_dont_les_lignes_sont_numerotees():
    """La colonne des numéros n'a rien d'écrit : « 1 | Gros œuvre ». Une puce seule ne dit rien."""
    corps = "Lots\r\x07Gros œuvre\x07\x1d\x07Charpente\x07\x1d-\r"
    octets = word97(corps, modeles=[[niveau("%1")]], listes=[(0, {})], rangs={**dict.fromkeys(("Lots", "Gros", "Charpente", "-"), (0, 0, 0)), "": (0, 1, 0)})
    assert texte_doc(octets) == "Lots\n1\tGros œuvre\n2\tCharpente\n-"
    assert list(rangees_doc(octets))[:3] == ["Lots", ["1", "Gros œuvre"], ["2", "Charpente"]]


def test_ce_que_le_suivi_des_modifications_a_supprime_ne_compte_pas():
    corps = "Un\rDeux\rTrois\r"
    assert texte_doc(word97(corps, supprimes=((3, 8),), modeles=[[niveau("%1.")]], listes=[(0, {})], rangs={"Un": (0, 1, 0), "Deux": (0, 1, 0), "Trois": (0, 1, 0)})) == (
        "1. Un\n2. Trois")


def test_une_zone_de_texte_reste_sous_sa_ligne():
    corps = "Un\rDeux\rTrois\r"
    octets = word97(corps, zones=((4, "dans la zone\r"),), modeles=[[niveau("%1.")]], listes=[(0, {})], rangs={m: (0, 1, 0) for m in ("Un", "Deux", "Trois")})
    assert texte_doc(octets) == "1. Un\n2. Deux\ndans la zone\n3. Trois"


def test_un_signe_sur_deux_places_ne_decale_pas_les_numeros():
    lu = texte_doc(word97("\ud83d\ude00 Un\r\rDeux\rTrois\r", modeles=[[niveau("%1.")]], listes=[(0, {})], rangs={"\ud83d": (0, 1, 0), "Deux": (0, 1, 0)}))
    assert lu == "1. 😀 Un\n2. Deux\nTrois"


def test_une_numerotation_abimee_ne_perd_pas_le_texte():
    """Ses octets changés au hasard, le texte reste lu, ou le fichier est refusé ; jamais une attente sans fin."""
    sain = word97(TRAME, rangs=RANGS, **LISTES)
    flux = {nom: Ole2(sain).flux(nom) for nom in ("WordDocument", "1Table")}
    debut, = unpack_from("<I", flux["WordDocument"], 0xA2)
    hasard = random.Random(6)
    for _ in range(150):
        tables = bytearray(flux["1Table"])
        for _ in range(4):
            tables[hasard.randrange(debut, len(tables))] = hasard.randrange(256)
        assert "Période de garantie" in texte_doc(ole2({**flux, "1Table": bytes(tables)}))
    for place in (0xA2, 0x2E2, 0x2EA):                      # une table annoncée plus loin que la fin du fichier
        en_tete = bytearray(flux["WordDocument"])
        pack_into("<I", en_tete, place, 0x7FFF_FFFF)
        try:
            assert "Période de garantie" in texte_doc(ole2({**flux, "WordDocument": bytes(en_tete)}))
        except (DocIllisible, error):
            pytest.fail("le texte ne dépend pas de ses numéros")


@pytest.mark.parametrize(("ligne", "genre", "rang", "ecrit", "reste"), [
    ("A.1 Gestion des déchets", "A.", 1, "A.1", "Gestion des déchets"), ("II.3 – Délais", "II.", 3, "II.3", "Délais"),
    ("B.2.1. Moyens", "B.2.", 1, "B.2.1", "Moyens")])
def test_un_sous_chapitre_sous_une_lettre(ligne, genre, rang, ecrit, reste):
    assert reperes(ligne) == ([Repere(genre, rang, ecrit)], reste)


def test_une_abreviation_n_en_est_pas_un():
    assert reperes("A.1")[0] == [] and reperes("M. Martin")[0] != [] and reperes("PV.2 Essais")[0] == []
