"""« Si aucune case n'est cochée, … l'entreprise renonce au bénéfice de l'avance » : la phrase est dans presque tous les actes d'engagement.

Vu en déposant de vrais actes (janvier 2027) : cinq sur douze, remplis avec soin, laissaient cette case vide."""
import io

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.shared import Pt
from PIL import Image

from services.case_avance import AUCUNE, TOUTES, sans_choix
from services.controle_formulaire import motif_encore_a_remplir

QUESTION = "Le candidat renonce au bénéfice de l'avance (cocher la case correspondante) :"
NOTA = ("Nota : Si aucune case n'est cochée, ou si les deux cases sont cochées, le pouvoir adjudicateur considérera que l'entreprise "
        "renonce au bénéfice de l'avance.")
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _word(*lignes) -> bytes:
    """Un texte : un paragraphe ; une fonction : elle écrit dans le document."""
    doc = Document()
    for ligne in lignes:
        doc.add_paragraph(ligne) if isinstance(ligne, str) else ligne(doc)
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


def _acte(non="☐ NON", oui="☐ OUI", nota=NOTA, question=QUESTION):
    return _word("☒ un compte unique ouvert au nom du mandataire ;", "7 - Avance", question, non, "", oui, nota, "8 - Nomenclature", "☐ OUI")


def _carre(teinte, texte=""):
    def ecrire(doc):
        image = io.BytesIO()
        Image.new("L", (8, 8), teinte).save(image, "PNG")
        image.seek(0)
        rangee = doc.add_table(1, 2).rows[0].cells
        rangee[0].paragraphs[0].add_run().add_picture(image, width=Pt(12), height=Pt(12))
        rangee[1].text = texte
    return ecrire


def test_aucune_case_cochee():
    assert sans_choix(_acte()) == AUCUNE
    assert sans_choix(_acte(), _acte()) == AUCUNE


@pytest.mark.parametrize("cochee", [{"non": "☒ NON"}, {"oui": "☑ OUI"}])
def test_une_reponse_suffit(cochee):
    assert sans_choix(_acte(**cochee)) is None
    assert sans_choix(_acte(**cochee), _acte()) is None


def test_les_deux_cases_cochees_ne_disent_rien_de_plus():
    assert sans_choix(_acte("☒ NON", "☒ OUI"), _acte()) == TOUTES
    nota = "Si aucune case n'est cochée, l'acheteur considérera que l'entreprise renonce à l'avance."
    assert sans_choix(_acte("☒ NON", "☒ OUI", nota)) is None                       # il n'écrit rien des deux cochées


def test_une_seule_case():
    """« ☐ Accepte l'avance », et la phrase au singulier."""
    nota = "Si la case n’est pas cochée, le pouvoir adjudicateur considérera que le titulaire renonce au bénéfice de l’avance."
    assert sans_choix(_word("Conformément au CCAP, le titulaire :", "☐ Accepte l’avance", nota)) == AUCUNE
    assert sans_choix(_word("Conformément au CCAP, le titulaire :", "☒ Accepte l’avance", nota)) is None


@pytest.mark.parametrize("nota", ["La case est à cocher par le candidat.", "Nota : Si aucune case n'est cochée, seul le CCAP s'applique.",
                                  "En l'absence de case cochée, le pouvoir adjudicateur considérera que le titulaire accepte l'avance."])
def test_sans_la_phrase_de_l_acheteur_rien_n_est_dit(nota):
    assert sans_choix(_acte(nota=nota)) is None


def test_sans_case_a_cocher_rien_n_est_dit():
    assert sans_choix(_acte("NON", "OUI")) is None


def test_une_croix_tapee_a_cote_est_une_reponse():
    assert sans_choix(_acte("☐ X NON")) is None
    assert sans_choix(_acte("☐ X NON"), _acte()) is None
    assert sans_choix(_acte("☐ NON (voir CCAP)"), _acte()) is None                 # autre chose a été écrit


def test_les_cases_d_une_autre_question_ne_comptent_pas():
    """Au-dessus de la question, celles du groupement ; en dessous, celles de la suite."""
    plein = _word("☒ solidaire", "Le candidat individuel agit pour le compte de sa société :", "☒ OUI", QUESTION, "☐ NON", "☐ OUI", NOTA, "☒ OUI")
    assert sans_choix(plein) == AUCUNE


def test_des_carres_dessines():
    """Un logiciel de rédaction très répandu pose une image de carré, que personne ne peut cocher : on tape un X, ou on la remplace."""
    vierge = _word(QUESTION, _carre(255, "NON"), _carre(255, "OUI"), NOTA)
    assert sans_choix(vierge) == AUCUNE and sans_choix(vierge, vierge) == AUCUNE
    for reponse in (_word(QUESTION, _carre(0, "NON"), _carre(255, "OUI"), NOTA),                 # le carré coché à la place du vide
                    _word(QUESTION, _carre(255, "X NON"), _carre(255, "OUI"), NOTA),
                    _word(QUESTION, "NON", _carre(255, "OUI"), NOTA)):                           # l'autre réponse effacée
        assert sans_choix(reponse, vierge) is None


def test_une_grande_image_n_est_pas_une_case():
    def logo(doc):
        image = io.BytesIO()
        Image.new("L", (8, 8), 0).save(image, "PNG")
        image.seek(0)
        doc.add_picture(image, width=Pt(90))
    assert sans_choix(_word(QUESTION, logo, NOTA)) is None


@pytest.mark.parametrize("cote, lu", [("12pt", AUCUNE), ("120pt", None)])
def test_les_carres_d_un_ancien_word(cote, lu):
    def carre(doc):
        doc.add_paragraph()._p.append(parse_xml(
            f'<w:r {W} xmlns:v="urn:schemas-microsoft-com:vml"><w:pict><v:shape style="width:{cote};height:{cote}"/></w:pict></w:r>'))
    assert sans_choix(_word(QUESTION, carre, "NON", carre, "OUI", NOTA)) == lu


def test_les_cases_des_formulaires_de_word():
    def case(etat):
        def ecrire(doc):
            p = doc.add_paragraph("NON ")
            p._p.append(parse_xml(f'<w:r {W}><w:fldChar w:fldCharType="begin"><w:ffData><w:checkBox><w:default w:val="{etat}"/></w:checkBox></w:ffData></w:fldChar></w:r>'))
        return ecrire
    assert sans_choix(_word(QUESTION, case(0), case(0), NOTA)) == AUCUNE
    assert sans_choix(_word(QUESTION, case(0), case(1), NOTA)) is None


def test_la_phrase_de_la_ligne():
    avance = "Aucune case n’est cochée pour l’avance, la somme versée au démarrage : l’acheteur écrit qu’il y verra une renonciation."
    assert motif_encore_a_remplir([]) is None
    assert motif_encore_a_remplir([], AUCUNE) == f"{avance} Corrigez-le, puis déposez-le de nouveau."
    assert motif_encore_a_remplir(["SIRET"], AUCUNE) == f"Encore à écrire dans ce formulaire : SIRET. {avance} Complétez-le, puis déposez-le de nouveau."
    assert motif_encore_a_remplir([], TOUTES).startswith("Toutes les cases sont cochées pour l’avance")
