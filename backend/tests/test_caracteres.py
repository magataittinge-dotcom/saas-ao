"""Lormont : « limité à un maximum de 20 pages recto/verso – Police Arial – taille 9 ou 10 ». Le mémoire sortait en Calibri 11."""
import pytest

from services.caracteres import HABITUELS, Caracteres, caracteres_imposes


def _lire(*textes):
    return caracteres_imposes([{"texte": t, "source": {"type": "champ", "document": f"RC{k}.pdf"}} for k, t in enumerate(textes)])


@pytest.mark.parametrize("texte, attendu", [
    ("Le mémoire justificatif ; établi sur la base des critères de l'article 8.2 et limité à un maximum de 20 pages recto/verso – Police Arial –\ntaille 9 ou 10\nNon",
     ("Arial", 10, 9)),
    ("Le mémoire technique ne dépassera pas 20 pages (police Arial 11).", ("Arial", 11, 11)),
    ("Le mémoire technique est rédigé en police Times New Roman, taille 12, interligne simple.", ("Times New Roman", 12, 12)),
    ("Mémoire technique de 15 pages maximum, police de caractères Arial de taille 10 minimum.", ("Arial", 10, 10)),
    ("Mémoire technique : 30 pages A4, taille de police minimum 10.", ("Calibri", 11, 10)),
    ("La note méthodologique sera écrite en caractères d'au moins 12 points.", ("Calibri", 12, 12)),
    ("Le mémoire est écrit en Arial 10 ou Calibri 11.", ("Calibri", 11, 11)),
    ("Mémoire technique limité à 10 pages (Arial, 11 pts mini).", ("Arial", 11, 11)),
    ("Mémoire technique de 25 pages, corps 10 maximum.", ("Calibri", 10, 0)),
    ("Mémoire technique : 2 pages maximum recto police 10 (hors page de garde).", ("Calibri", 10, 10)),
    ("Mémoire technique de 25 pages. Police : Arial.", HABITUELS[:3]),          # la phrase ne dit pas de quoi elle parle
    ("Le mémoire technique, 25 pages au plus en police Arial.", ("Arial", 10, 0)),
    ("Le mémoire technique sera écrit en Verdana 10.", HABITUELS[:3]),
    ("Le mémoire technique sera écrit en police Verdana, taille 10.", ("Calibri", 10, 10)),
])
def test_la_police_et_la_taille_du_memoire(texte, attendu):
    assert tuple(_lire(texte)[:3]) == attendu


@pytest.mark.parametrize("texte", [
    "Le candidat fournit sa police d'assurance de 10 ans et son mémoire technique.",
    "Le planning est rendu au format A3, police Arial 8. Le mémoire technique fait 20 pages.",
    "Les étiquettes des tableaux portent des caractères Arial 12, comme le dit la notice.",
    "Le mémoire technique tient en 5 000 caractères, 12 lignes par réponse.",
    "Le mémoire technique, d'une taille de 10 pages, présente les moyens.",
    "Le mémoire technique pèse 10 Mo au plus, taille maximale 12 Mo.",
    "Le mémoire technique décrit le corps d'état et les 12 compagnons.",
    "La police municipale règle le stationnement. Mémoire technique : 11 parties.",
    "",
])
def test_rien_d_autre_n_est_une_taille(texte):
    assert _lire(texte) == HABITUELS


def test_le_premier_texte_qui_en_parle_l_emporte_avec_son_passage():
    lus = _lire("Règlement sans consigne.", "Additif : le mémoire technique est écrit en Arial 10. Le reste est sans changement.", "Le mémoire est écrit en Arial 12.")
    assert (lus.police, lus.corps) == ("Arial", 10)
    assert lus.source == {"type": "champ", "document": "RC1.pdf", "extrait": "Additif : le mémoire technique est écrit en Arial 10"}


def test_les_autres_tailles_suivent_celle_du_texte():
    arial = Caracteres("Arial", 10.0, 9.0)
    assert [arial.taille(t) for t in (11, 16, 13, 9.5, 8.5)] == [10, 14.5, 12, 9, 9]
    assert [HABITUELS.taille(t) for t in (11, 8.5, 10.25)] == [11, 8.5, 10.25]
    assert Caracteres("Calibri", 11.0, 10.0).taille(9.5) == 10
