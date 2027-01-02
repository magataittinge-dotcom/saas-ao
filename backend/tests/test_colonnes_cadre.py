"""La colonne de la réponse, dans un tableau de l'acheteur qui la laisse étroite (`services/colonnes_cadre.py`)."""
import io

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Twips

from services import cadre_rempli as cr
from services import pages_cadre
from tests.cadre_fabrique import EFFECTIF, HUMAINS, METHODE, cadre, contenu, lu

TETE = ("ARTICLE", "CRITERES", "POINTS DEVELOPPES PAR LE CANDIDAT", "POINTS")
RANGEES = [TETE, ("2. VALEUR TECHNIQUE", "2.1. Moyens humains et matériels¶Moyens adaptés au site et au projet", "", "6"),
           ("", "2.2. Méthodologie d'exécution¶Modes opératoires et enchaînement des tâches", "", "4")]
LARGEURS = (2660, 4876, 5606, 887)


def _cotes(*largeurs, puis=None):
    def preparer(doc):
        for colonne, large in zip(doc.tables[0].columns, largeurs):
            colonne.width = Twips(large)
            for case in colonne.cells:
                case.width = Twips(large)
        if puis:
            puis(doc)
    return preparer


def _remplir(octets, **options):
    return cr.remplir(octets, contenu(), libelles={HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}, candidat=[("nom", "E")],
                      lot=None, titre="t", org_name="E", **options)


def _grille(octets) -> tuple[list[int], set[tuple[int, ...]]]:
    tableau = Document(io.BytesIO(octets)).tables[0]._tbl
    return ([int(c.get(qn("w:w"))) for c in tableau.tblGrid.findall(qn("w:gridCol"))],
            {tuple(int(tc.tcPr.find(qn("w:tcW")).get(qn("w:w"))) for tc in tr.findall(qn("w:tc"))) for tr in tableau.findall(qn("w:tr"))})


def test_les_voisines_cedent_ce_que_leur_texte_n_emploie_pas():
    """Martigné, lot 10 : 10 cm pour répondre sur une page couchée, 43 pages presque blanches."""
    depart = cadre(RANGEES, preparer=_cotes(*LARGEURS))
    rempli = _remplir(depart)
    grille, rangees = _grille(rempli)
    assert sum(grille) == sum(LARGEURS) and grille[2] > 1.3 * LARGEURS[2] and grille[3] == LARGEURS[3]
    assert grille[1] >= 0.55 * LARGEURS[1] and rangees == {tuple(grille)}                # chaque case suit sa colonne
    lignes = lu(rempli)
    assert lignes[-3] == list(TETE) and [[r[0], r[1], r[3]] for r in lignes[-2:]] == [["2. VALEUR TECHNIQUE", RANGEES[1][1].replace("¶", "\n"), "6"],
                                                                                      ["", RANGEES[2][1].replace("¶", "\n"), "4"]]
    assert EFFECTIF in lignes[-2][2]


def test_un_mot_long_garde_sa_colonne():
    rangees = [TETE, ("2. VALEUR ENVIRONNEMENTALE", *RANGEES[1][1:]), RANGEES[2]]
    assert _grille(_remplir(cadre(rangees, preparer=_cotes(*LARGEURS))))[0][0] == LARGEURS[0]


def _dessin(doc):
    doc.tables[0].cell(1, 1).paragraphs[0].add_run()._r.append(OxmlElement("w:drawing"))


def _hors_de_la_grille(doc):
    avant = OxmlElement("w:gridBefore")
    avant.set(qn("w:val"), "1")
    doc.tables[0].rows[0]._tr.get_or_add_trPr().append(avant)


def _une_case_de_moins(doc):
    rangee = doc.tables[0].rows[0]._tr
    rangee.remove(rangee.findall(qn("w:tc"))[-1])


@pytest.mark.parametrize("largeurs, puis", [
    ((1500, 4000, 7000, 887), None),                # elle a déjà la moitié du tableau
    ((1300, 1390, 2000, 1300), None),               # rien à prendre : des colonnes de numéros
    ((1300, 4876, 5606, 1300), _dessin),            # un dessin tient toute sa colonne
    (LARGEURS, _hors_de_la_grille),                 # une rangée qui commence plus loin que la grille
    (LARGEURS, _une_case_de_moins),                 # ou qui finit avant elle
])
def test_un_tableau_reste_comme_l_acheteur_l_a_fait(largeurs, puis):
    depart = cadre(RANGEES, preparer=_cotes(*largeurs, puis=puis))
    assert _grille(_remplir(depart))[0] == list(largeurs)


@pytest.mark.parametrize("tete, remplit", [("Réponse du candidat", True), ("Points développés par l’entreprise", True), ("Observations", False)])
def test_quatre_colonnes_egales_dont_l_acheteur_dit_laquelle_est_la_notre(tete, remplit):
    """Moins du tiers du tableau : trop étroite pour un texte, sauf si sa tête dit que l'entreprise y répond."""
    depart = cadre([("Critère", "Attendu", tete, "Points"), ("1. Moyens humains et matériels", "Équipe et matériel", "", "6"),
                    ("2. Méthodologie d'exécution", "Modes opératoires", "", "4")], preparer=_cotes(3500, 3500, 3500, 3500))
    if remplit:
        rempli = _remplir(depart)
        assert EFFECTIF in lu(rempli)[-2][2] and _grille(rempli)[0][2] > 5500
    else:
        with pytest.raises(cr.CadreInadapte):
            _remplir(depart)


def test_le_compte_des_pages_suit_la_colonne_elargie(monkeypatch):
    long = contenu(partie_c={"materiels": "Une mini-pelle. " * 600, "methodologie": "Trois phases. " * 600})

    def pages():
        return pages_cadre.compteur(cadre(RANGEES, preparer=_cotes(*LARGEURS)), libelles={HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"},
                                    candidat=[("nom", "E")], lot=None)(long).occupees

    elargie = pages()
    monkeypatch.setattr(cr, "donner_de_la_place", lambda *_: None)
    assert elargie < 0.8 * pages()


def test_la_rangee_dont_on_compte_les_pages_ne_se_coupe_pas():
    """« Note de motivation (1 A4 maximum) » : commencée au bas d'une page, elle en tenait deux."""
    tableau = Document(io.BytesIO(_remplir(cadre(RANGEES, preparer=_cotes(*LARGEURS)), en_haut={METHODE}))).tables[0]
    assert [r._tr.trPr is not None and r._tr.trPr.find(qn("w:cantSplit")) is not None for r in tableau.rows] == [False, False, True]
