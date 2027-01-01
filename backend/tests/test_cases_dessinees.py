"""Les cases à cocher d'un PDF ou d'un Word arrivent au texte (services/cases_dessinees.py).

Une trame de règlement garde les deux phrases, « il n'est pas prévu de visite » et « il est prévu des visites » : sans la coche, l'une vaut
l'autre, et la visite passait pour obligatoire. Textes inventés."""
import io
import zipfile

import pytest

from services import cases_dessinees as cd
from services.document_processor import texte_docx
from services.pdf_lecture import lire_document
from tests.pdf_fabrique import pdf_dessin, pdf_formulaire

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _lignes(octets: bytes) -> list[str]:
    return [ligne.strip() for page in lire_document(octets).pages for ligne in page.splitlines() if ligne.strip()]


def test_la_case_cochee_et_la_case_vide_se_lisent_devant_leur_phrase():
    lues = _lignes(pdf_formulaire([("Visite du site", 70, 100), ("Il n'est pas prévu de visite", 90, 120), ("Il est prévu des visites", 90, 140)],
                                  [(72, 120, 9, True), (72, 140, 9, False)]))
    assert lues == ["Visite du site", "☒ Il n'est pas prévu de visite", "☐ Il est prévu des visites"]


def test_la_case_qui_ferme_la_ligne_se_lit_apres_sa_reponse():
    """« oui ☒ non ☐ » : la seconde case est à « non », pas à la ligne d'après."""
    lues = _lignes(pdf_formulaire([("Clause sociale : oui", 70, 100), ("non", 200, 100), ("Article suivant", 70, 120)],
                                  [(170, 100, 9, True), (222, 100, 9, False)]))
    assert lues[0].replace("  ", " ").startswith("Clause sociale : oui") and lues[0].endswith("non ☐")
    assert lues[0].count("☒") == 1 and lues[1:] == ["Article suivant"]


def test_une_croix_ecrite_en_lettre_dans_le_carre_coche_et_ne_se_lit_plus():
    lues = _lignes(pdf_formulaire([("x", 74, 120), ("Il est prévu une tranche ferme", 90, 120), ("Sans tranche", 90, 140)],
                                  [(72, 120, 9, False), (72, 140, 9, False)]))
    assert lues == ["☒ Il est prévu une tranche ferme", "☐ Sans tranche"]


def test_des_carres_tous_vides_restent_des_puces():
    """Une liste à petits carrés, ou un formulaire que personne n'a encore rempli : rien ne s'ajoute au texte."""
    lues = _lignes(pdf_formulaire([("Enduits", 90, 120), ("Peintures", 90, 140)], [(72, 120, 9, False), (72, 140, 9, False)]))
    assert lues == ["Enduits", "Peintures"]


@pytest.mark.parametrize("cote", [4, 20])
def test_un_carre_trop_petit_ou_trop_grand_n_est_pas_une_case(cote):
    lues = _lignes(pdf_formulaire([("Il est prévu une visite", 110, 120), ("Cochée", 110, 200)], [(80, 120, cote, True)]))
    assert lues == ["Il est prévu une visite", "Cochée"]


def test_un_numero_dans_son_carre_n_est_pas_une_case():
    lues = _lignes(pdf_formulaire([("3", 74, 120), ("Porte coupe-feu", 90, 120), ("Retenu", 90, 160)], [(72, 120, 10, False), (72, 160, 9, True)]))
    assert lues == ["3 Porte coupe-feu", "☒ Retenu"]


def test_une_case_tracee_deux_fois_au_meme_endroit_se_lit_une_fois():
    lues = _lignes(pdf_formulaire([("Il est prévu une visite", 90, 120)], [(72, 120, 9, True), (72.5, 120, 9, False)]))
    assert lues == ["☒ Il est prévu une visite"]


def test_une_poussiere_dans_le_carre_ne_coche_pas():
    """Un point de trame, un bout de filet : moins de la moitié de la case. Et trop de cases sur la page, ce n'est plus un formulaire."""
    def dites(x, y, rangs=1):
        cases = [cd.Trace(10, 100 + 20 * k, 20, 110 + 20 * k, True) for k in range(rangs)]
        return cd.marques([*cases, cd.Trace(12, 102, 12 + x, 102 + y, False)], [cd.Lettre(0, 25, 101, 30, 109, "O")], {}).devant
    assert dites(7, 7) == {0: cd.COCHEE} and dites(3, 7) == dites(7, 3) == {}
    assert dites(7, 7, cd._CASES_MAX) == {0: cd.COCHEE} and dites(7, 7, cd._CASES_MAX + 1) == {}


def test_un_plan_couvert_de_carres_ne_se_lit_pas_comme_un_formulaire():
    cases = [(60 + 20 * (k % 24), 60 + 20 * (k // 24), 9, k == 0) for k in range(cd._CASES_MAX + 30)]
    assert not any("☒" in ligne or "☐" in ligne for ligne in _lignes(pdf_formulaire([("Plan de repérage", 72, 800)], cases)))


def test_un_fond_de_couleur_n_est_pas_une_case():
    lues = _lignes(pdf_dessin([("Tâche", 120, 100)], cases=[(100, 92, 110, 102, (20, 80, 160))]))
    assert lues == ["Tâche"]


@pytest.mark.parametrize("code,police,attendu", [
    (0xF0FE, "ABCDEF+Wingdings-Regular", cd.COCHEE), (0xF0A8, "Wingdings", cd.VIDE), (0xF0A7, "Wingdings", None),
    (0xF052, "Wingdings 2", cd.COCHEE), (0xF0A3, "Wingdings2", cd.VIDE), (0xF0FE, "Wingdings 3", None), (0xF0FE, "Symbol", None),
    (ord("❑"), "Arial", cd.VIDE), (ord("o"), "Wingdings", None)])
def test_lettres_des_polices_de_symboles(code, police, attendu):
    assert cd.glyphe(code, lambda: police) == attendu


def test_marques_un_glyphe_coche_fait_lire_les_cases_vides_de_la_page():
    lettres = [cd.Lettre(1, 90, 10, 95, 20, "O"), cd.Lettre(3, 90, 30, 95, 40, "N")]
    vue = cd.marques([cd.Trace(75, 11, 84, 20, True)], lettres, {2: cd.COCHEE})
    assert vue.devant == {2: cd.COCHEE, 1: cd.VIDE} and vue.remplaces == {2}
    assert cd.marques([cd.Trace(75, 11, 84, 20, True)], lettres, {}) is cd.AUCUNE


def _docx(corps: str) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" '
                   'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" '
                   'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{_W}"><w:body>{corps}</w:body></w:document>')
    return tampon.getvalue()


def _case(etat: str) -> str:
    return f'<w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:checkBox><w:sizeAuto/>{etat}</w:checkBox></w:ffData></w:fldChar></w:r>'


@pytest.mark.parametrize("etat,marque", [
    ('<w:default w:val="1"/>', "☒"), ('<w:default w:val="0"/>', "☐"), ('<w:default w:val="0"/><w:checked/>', "☒"),
    ('<w:default w:val="1"/><w:checked w:val="0"/>', "☐"), ("", "☐"), ('<w:default w:val="false"/>', "☐")])
def test_la_case_de_formulaire_d_un_word_dit_son_etat(etat, marque):
    """Ce que l'on y a fait l'emporte sur son état d'origine."""
    assert texte_docx(_docx(f'<w:p>{_case(etat)}<w:r><w:t xml:space="preserve">  Il est prévu des visites</w:t></w:r></w:p>')) == f"{marque} Il est prévu des visites"


def test_la_case_en_symbole_d_un_word():
    corps = ('<w:p><w:r><w:sym w:font="Wingdings" w:char="F0FE"/></w:r><w:r><w:t> Oui</w:t></w:r></w:p>'
             '<w:p><w:r><w:sym w:font="Wingdings" w:char="00A8"/></w:r><w:r><w:t> Non</w:t></w:r></w:p>'
             '<w:p><w:r><w:sym w:font="Wingdings" w:char="F0E0"/></w:r><w:r><w:t>Voir annexe</w:t></w:r></w:p>'
             '<w:p><w:r><w:sym w:font="Wingdings" w:char="zz"/></w:r><w:r><w:t>Illisible</w:t></w:r></w:p>')
    assert texte_docx(_docx(corps)).splitlines() == ["☒ Oui", "☐ Non", "Voir annexe", "Illisible"]
