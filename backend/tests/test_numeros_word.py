"""Les numéros d'articles et les puces que Word calcule à l'affichage sont dans le texte lu (`services/numeros_word.py`).

Avant : « Article 3.2 – Délais » n'arrivait à l'analyse que par « Délais ». Aucune exigence d'un règlement en Word ne pouvait citer son
article, et un tableau de lots numéroté par Word perdait ses numéros. Attendus vérifiés contre LibreOffice sur les mêmes fichiers.
"""
import pytest

from services import numeros_word
from services.document_processor import DocumentProcessor
from services.lot_detector import _detect_lots_from_rc_text
from tests.docx_fabrique import docx, liste, modele, niveau, paragraphe as p, style, tableau

NEUF = [niveau(rang, "".join(f"%{r + 1}." for r in range(rang + 1))) for rang in range(9)]
SIMPLE = modele(1, *NEUF) + liste(1, 1)


def _lignes(corps: str, listes: str = SIMPLE, styles: str = "") -> list[str]:
    texte, _pages, avertissement = DocumentProcessor().extract_ex(docx(corps, listes, styles), "CCAP.docx")
    assert avertissement is None
    return texte.split("\n")


# ── Les articles d'un cahier des charges ─────────────────────────────────────

ARTICLES = modele(7, niveau(0, "Article %1 -", style="Titre1"), niveau(1, "%1.%2", style="Titre2"), niveau(2, "%3)", "lowerLetter")) + liste(3, 7)
TITRES = style("Titre1", liste=3) + style("Titre2", liste=3) + style("Clause", herite="Titre2") + style("Corps")


def test_les_articles_portent_le_numero_que_word_affiche():
    corps = (p("Objet du marché", style="Titre1") + p("Consistance des travaux", style="Titre2") + p("Le présent marché…", style="Corps")
             + p("Lieu d'exécution", style="Titre2") + p("terrassements", 3, 2) + p("voirie", 3, 2)
             + p("Délais", style="Titre1") + p("Période de préparation", style="Clause") + p("deux mois", 3, 2))
    assert _lignes(corps, ARTICLES, TITRES) == [
        "Article 1 - Objet du marché", "1.1 Consistance des travaux", "Le présent marché…", "1.2 Lieu d'exécution", "a) terrassements",
        "b) voirie", "Article 2 - Délais", "2.1 Période de préparation", "a) deux mois"]


def test_un_titre_sort_de_la_liste_de_son_style():
    corps = p("Un", style="Titre1") + p("Annexe", 0, 0, style="Titre1") + p("Deux", style="Titre1")
    assert _lignes(corps, ARTICLES, TITRES) == ["Article 1 - Un", "Annexe", "Article 2 - Deux"]


def test_des_styles_qui_heritent_en_rond_ne_bouclent_pas():
    assert _lignes(p("Objet", style="A"), ARTICLES, style("A", herite="B") + style("B", herite="A")) == ["Objet"]


# ── Les listes ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("dessin, format_", [("\uf0b7", "bullet"), ("o", "bullet"), ("•", "bullet"), ("–", "none")])
def test_une_puce_est_un_tiret(dessin, format_):
    puces = modele(1, niveau(0, dessin, format_)) + liste(1, 1)
    assert _lignes(p("Le mémoire précisera :") + p("les moyens humains", 1, 0) + p("", 1, 0) + tableau(("Délais", p("", 1, 0)))
                   + p("le planning.", 1, 0), puces) == ["Le mémoire précisera :", "- les moyens humains", "Délais", "- le planning."]


def test_les_numeros_d_un_tableau_de_lots_donnent_les_lots():
    numeros = modele(1, niveau(0, "%1", "decimalZero")) + liste(1, 1)
    lignes = _lignes(p("Le marché comprend les lots suivants :")
                     + tableau(("N° du lot", "Désignation"), *((p("", 1, 0), nom) for nom in ("Gros œuvre", "Charpente", "Peinture"))), numeros)
    assert lignes[1:] == ["N° du lot\tDésignation", "01\tGros œuvre", "02\tCharpente", "03\tPeinture"]
    assert [lot.nom for lot in _detect_lots_from_rc_text("\n".join(lignes), "rc")] == ["Lot 01 — Gros œuvre", "Lot 02 — Charpente", "Lot 03 — Peinture"]


@pytest.mark.parametrize("niveaux, attendus", [
    ((0, 1, 1, 2, 0, 1), ["1.", "1.1.", "1.2.", "1.2.1.", "2.", "2.1."]),
    ((0, 2, 1, 2), ["1.", "1.1.1.", "1.2.", "1.2.1."]),                 # un niveau sauté compte comme s'il avait sa ligne
    ((2, 1, 0, 1), ["1.1.1.", "1.2.", "2.", "2.1."]),
])
def test_chaque_niveau_compte_sous_celui_d_au_dessus(niveaux, attendus):
    assert _lignes("".join(p("x", 1, rang) for rang in niveaux)) == [f"{attendu} x" for attendu in attendus]


@pytest.mark.parametrize("listes, suite, attendus", [
    (liste(2, 1), (1, 1, 2, 1, 2), "1 2 3 4 5"),                        # deux listes d'un même modèle se suivent
    (liste(2, 1, n0=1), (1, 1, 2, 2, 1, 2), "1 2 1 2 3 4"),             # « Recommencer à 1 » : à sa première ligne seulement
    (liste(2, 1, n0=5), (1, 2, 2), "1 5 6"),
    (modele(9, *NEUF) + liste(2, 9), (1, 2, 1), "1 1 2"),
])
def test_deux_listes_se_suivent_ou_recommencent(listes, suite, attendus):
    assert _lignes("".join(p("x", ident, 0) for ident in suite), SIMPLE + listes) == [f"{n}. x" for n in attendus.split()]


@pytest.mark.parametrize("format_, depart, attendus", [
    ("lowerLetter", 26, "z aa"), ("upperLetter", 1, "A B"), ("lowerRoman", 8, "viii ix"), ("upperRoman", 1994, "MCMXCIV MCMXCV"),
    ("decimalZero", 9, "09 10"), ("ordinal", 1, "1er 2e"), ("cardinalText", 3, "3 4"), ("upperRoman", 4000, "4000 4001"), ("lowerLetter", 0, "0 a"),
])
def test_les_formats_de_numero(format_, depart, attendus):
    listes = modele(1, niveau(0, "%1)", format_, depart=depart)) + liste(1, 1)
    assert _lignes(p("x", 1, 0) * 2, listes) == [f"{n}) x" for n in attendus.split()]


def test_un_article_romain_et_ses_paragraphes_en_chiffres():
    listes = modele(1, niveau(0, "Article %1", "upperRoman"), niveau(1, "%1.%2", plus="<w:isLgl/>"), niveau(2, "%1.%2.%3")) + liste(1, 1)
    assert _lignes(p("a", 1, 0) + p("b", 1, 0) + p("c", 1, 1) + p("d", 1, 2), listes) == ["Article I a", "Article II b", "2.1 c", "II.1.1 d"]


def test_un_niveau_peut_ne_jamais_repartir():
    listes = modele(1, niveau(0, "%1."), niveau(1, "Clause %2", reprise=0), niveau(2, "%3)", reprise=1)) + liste(1, 1)
    assert _lignes("".join(p("x", 1, rang) for rang in (0, 1, 2, 1, 2, 0, 1, 2)), listes) == [
        "1. x", "Clause 1 x", "1) x", "Clause 2 x", "2) x", "2. x", "Clause 3 x", "1) x"]


def test_une_liste_change_un_niveau_de_son_modele():
    listes = SIMPLE + f'<w:num w:numId="2"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0">{niveau(0, "%1/", "upperLetter")}</w:lvlOverride></w:num>'
    assert _lignes(p("x", 2, 0) + p("y", 2, 1), listes) == ["A/ x", "A.1. y"]


def test_une_liste_prise_dans_un_style_de_liste():
    listes = ('<w:abstractNum w:abstractNumId="1"><w:numStyleLink w:val="MesListes"/></w:abstractNum>'
              f'<w:abstractNum w:abstractNumId="2"><w:styleLink w:val="MesListes"/>{NEUF[0]}</w:abstractNum>' + liste(1, 1) + liste(2, 2))
    assert _lignes(p("x", 1, 0) + p("y", 2, 0), listes) == ["1. x", "2. y"]


# ── Ce qui compte, ce qui ne s'écrit pas ─────────────────────────────────────

def test_une_ligne_vide_compte_une_ligne_retiree_non():
    retiree = '<w:rPr><w:del w:id="1" w:author="relecteur"/></w:rPr>'
    assert _lignes(p("a", 1, 0) + p("", 1, 0) + p("c", 1, 0) + p("", 1, 0, plus=retiree) + p("d", 1, 0)) == ["1. a", "3. c", "4. d"]


def test_un_niveau_qui_cite_ceux_d_en_dessous_ne_les_ecrit_pas():
    assert _lignes(p("x", 1, 0) + p("y", 1, 1), modele(1, niveau(0, "%1.%2"), niveau(1, "%1.%2")) + liste(1, 1)) == ["1. x", "1.1 y"]


@pytest.mark.parametrize("partie, lien", [("word/numbering7.xml", "numbering7.xml"), ("listes/n.xml", "/listes/n.xml"), ("listes/n.xml", "../listes/n.xml")])
def test_la_numerotation_se_trouve_par_le_lien_du_document(partie, lien):
    contenu = docx(p("Délais", 1, 0), SIMPLE, numerotation=partie, lien=lien)
    assert DocumentProcessor().extract_ex(contenu, "CCAP.docx")[0] == "1. Délais"


def test_un_numero_tape_a_la_main_reste_seul():
    assert _lignes(p("3.2 Délais") + p("Pénalités", 1, 0)) == ["3.2 Délais", "1. Pénalités"]


@pytest.mark.parametrize("listes", ["<w:num", modele(1) + liste(1, 1), liste(1, 8),
                                    '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="douze"/></w:abstractNum>' + liste(1, 1)],
                         ids=["abîmée", "sans niveau", "sans modèle", "rang illisible"])
def test_une_numerotation_illisible_ne_fait_pas_perdre_le_texte(listes):
    assert _lignes(p("Délais", 1, 0) + p("Pénalités", 1, 0), listes) == ["Délais", "Pénalités"]


def test_une_liste_abimee_laisse_les_autres():
    assert _lignes(p("Délais", 5, 0) + p("Pénalités", 1, 0), liste(5, 8) + SIMPLE) == ["Délais", "1. Pénalités"]


def test_une_numerotation_demesuree_n_est_pas_lue(monkeypatch):
    monkeypatch.setattr(numeros_word, "_PARTIE_MAX", 100)
    assert _lignes(p("Délais", 1, 0)) == ["Délais"]


def test_un_numero_forge_reste_court():
    listes = modele(1, niveau(8, "%9" * 4000, "lowerRoman", depart=10 ** 30)) + liste(1, 1)
    [ligne] = _lignes(p("x", 1, 8), listes)
    assert len(ligne) <= 70
