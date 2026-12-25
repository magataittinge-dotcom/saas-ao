"""Un bloc rangé en bas du fichier alors que la page le montre plus haut se lit à sa place, et lui seul.

Vu dans un vrai règlement : le tableau du lot 4 écrit en dernier dans le PDF. L'analyse prêtait la qualification du lot 5 aux lots 4 et 5, et
posait deux questions à l'acheteur sur un tableau « sans intitulé »."""
import time

import pytest

from services import pdf_lecture, pdf_ordre, pdf_positions
from services.pdf_ancre import construire_ancre
from services.pdf_ordre import LIGNES_MAX, Ligne, ranger
from tests.pdf_fabrique import pdf_lignes, pdf_regle, pdf_texte

G, D = 72, 300                # la colonne de gauche, celle de droite


def _tableau(y, qualification):
    return [("Qualification", G, y), (f"Qualibat {qualification}, ou", G, y - 14), ("cinq chantiers", G, y - 28), ("Qualifications demandées", D, y - 14),
            ("Effectif", G, y - 42), ("3 personnes minimum", D, y - 42)]


def _lu(*lignes):
    """Les mots de la page, à la suite : deux cases voisines se lisent sur une ligne."""
    return " ".join(pdf_lecture.lire_pages(pdf_lignes(*lignes))[0].split())


def _dit(lignes):
    return " ".join(texte for texte, _x, _y in lignes)


def _reglement(*ordre):
    blocs = {"lot4": [("Lot 4 : Façade", G, 760)], "tableau4": _tableau(740, "6111"), "lot5": [("Lot 5 : Menuiseries", G, 660)],
             "tableau5": _tableau(640, "3522"), "lot6": [("Lot 6 : Plâtrerie", G, 560)], "tableau6": _tableau(540, "4132")}
    return [ligne for nom in ordre for ligne in blocs[nom]]


BON_ORDRE = _reglement("lot4", "tableau4", "lot5", "tableau5", "lot6", "tableau6")


@pytest.mark.parametrize("fichier", [
    ("lot4", "lot5", "tableau5", "lot6", "tableau6", "tableau4"),
    ("lot4", "lot5", "lot6", "tableau6", "tableau4", "tableau5"),                     # deux tableaux à la fin
    ("lot4", "lot5", "lot6", "tableau6", "tableau5", "tableau4"),
    ("lot4", "lot5", "tableau5", "tableau4", "lot6", "tableau6"),
], ids=["un seul", "deux", "deux à l'envers", "au milieu"])
def test_le_tableau_ecrit_en_dernier_se_lit_sous_son_lot(fichier):
    assert _lu(*_reglement(*fichier)) == _dit(BON_ORDRE)


def test_le_passage_se_montre_a_sa_place_dans_la_page():
    """« Voir dans le dossier » relit la page dans le même ordre : un extrait qui va du titre au tableau s'y retrouve, sous chaque ligne."""
    octets = pdf_lignes(*_reglement("lot4", "lot5", "tableau5", "lot6", "tableau6", "tableau4"))
    with pdf_positions.ouvrir(octets) as pdf:
        ancre = construire_ancre(pdf, "d", 1, "Lot 4 : Façade Qualification Qualibat 6111, ou")
        page = pdf.page(0)
        debut = page.texte.index("Qualibat 6111")
        rectangles = pdf.rectangles(0, debut, debut + 12)
    assert ancre["page"] == 1 and len(ancre["rects"]) == 3
    assert [round(842 * (1 - r[3])) in range(720, 728) for r in rectangles] == [True]


@pytest.mark.parametrize("lignes", [
    BON_ORDRE,
    # deux colonnes ; un vide dans celle de gauche ; celle de droite commence plus haut
    [("a1", G, 700), ("a2", G, 686), ("a3", G, 644), ("a4", G, 630), *((f"b{k}", D, 700 - 14 * k) for k in range(6))],
    [("a1", G, 700), ("a2", G, 672), ("a3", G, 658), *((f"b{k}", D, 686 - 14 * k) for k in range(4))],
    [("titre de la page", G, 760), ("a1", G, 700), ("a2", G, 686), *((f"b{k}", D, 740 - 14 * k) for k in range(8))],
    # une case d'une ligne à côté d'une case de deux lignes espacées
    [("Preuve d'assurance", G, 700), ("responsabilité civile", G, 660), ("Attestation", D, 680), ("Effectif", G, 630), ("Suite", G, 616)],
    # une adresse à droite, dont la fin longe un titre large écrit avant elle
    [("Extension de la salle communale, bâtiment des études", G, 760), ("Rapport initial de contrôle technique, version 1", G, 660), ("Page 1", G, 200),
     *((f"adresse {k}", 200, 710 - 14 * k) for k in range(6))],
    # un trait de tirets, écrit entre deux lignes serrées
    [("Nom de l'entreprise", G, 700), ("Adresse de l'entreprise", G, 686), ("Ville", G, 672), ("Pays", G, 658), ("------------", G, 693)],
    # l'en-tête et le pied de page, écrits avant le texte
    [("Commune de Lorval", G, 800), ("Page 2 sur 9", G, 40), *((f"ligne {k}", G, 700 - 14 * k) for k in range(8))],
], ids=["bon ordre", "colonnes", "colonnes décalées", "colonne plus haute", "cases", "adresse", "tirets", "pied de page"])
def test_le_reste_garde_l_ordre_du_fichier(lignes):
    assert _lu(*lignes) == _dit(lignes)


def test_une_page_tournee_garde_l_ordre_du_fichier():
    octets = pdf_lignes(*_reglement("lot4", "lot5", "tableau5", "tableau4"))
    assert pdf_lecture.lire_pages(octets)[0].index("6111") < pdf_lecture.lire_pages(octets)[0].index("Lot 5")
    tournee = pdf_lecture.lire_pages(pdf_regle(octets, rotation=180))[0]
    assert tournee.index("6111") > tournee.index("3522")


def test_une_page_en_ordre_se_lit_comme_avant(monkeypatch):
    octets = pdf_texte(["Article 1\n\nLes offres sont remises avant midi.\nArticle 2"])
    avec = pdf_lecture.lire_pages(octets)
    monkeypatch.setattr(pdf_lecture, "lignes_en_ordre", lambda *_: None)
    assert avec == pdf_lecture.lire_pages(octets)


def test_un_caractere_cache_ne_ferme_pas_un_vide_et_le_reste_quand_un_bloc_change_de_place(monkeypatch):
    lignes = [("Lot 4 : Façade", G, 760), ("Effectif d'une autre page", G, 715), *_reglement("lot5", "tableau5", "tableau4")]
    monkeypatch.setattr(pdf_lecture, "_detourages", lambda _page: {1: (0, 0, 1, 1)})
    rang = "".join(texte + "\r\n" for texte, _x, _y in lignes).index("Effectif")
    monkeypatch.setattr(pdf_lecture, "_caracteres_masques", lambda *_: frozenset(range(rang, rang + 25)))
    texte = pdf_lecture.lire_pages(pdf_lignes(*lignes))[0]
    assert "autre page" not in texte and texte.count("Effectif") == 2
    assert texte.index("6111") < texte.index("Lot 5") and "\n\n" not in texte


def _ligne(k, haut, gauche=0.0, droite=100.0):
    return Ligne(k, k + 1, gauche, haut - 10, droite, haut)


def test_au_dela_d_un_plan_rien_ne_se_range_et_le_calcul_reste_court():
    def desordre(n):
        return [_ligne(k, 10_000 - 20 * ((k * 7919) % n)) for k in range(n)]
    depart = time.perf_counter()
    ranger(desordre(LIGNES_MAX))
    assert time.perf_counter() - depart < 2
    en_retard = [_ligne(0, 1000), *(_ligne(k, 900 - 20 * k) for k in range(1, LIGNES_MAX)), _ligne(LIGNES_MAX, 940)]
    assert ranger(en_retard) is None
    assert ranger(en_retard[:20] + en_retard[-1:])[1] == en_retard[-1]


def test_la_plus_grande_part_de_la_page_ne_bouge_pas():
    corps = [_ligne(k, 700 - 20 * k) for k in range(2, 10)]
    assert ranger([_ligne(0, 800), _ligne(1, 50), *corps]) is None
    assert pdf_ordre.ranger([_ligne(0, 800), *(_ligne(k, 300 - 20 * k) for k in range(1, 8)), *corps[:3]])[1:4] == corps[:3]
