"""Les espaces insécables du Word (services/texte_libre.espaces_fr)."""
import io

import pytest
from docx import Document

from services.docx_exporter import build_memoire_docx
from services.texte_libre import espaces_fr


@pytest.mark.parametrize("texte, attendu", [
    ("Bruit : horaires ; bennes à 80 % ?", "Bruit~: horaires~; bennes à 80~%~?"),
    ("DICT: 30 h, rabotage; (en ville): non!", "DICT~: 30 h, rabotage~; (en ville)~: non~!"),
    ("« PAE », «PAE», «~PAE~»", "«~PAE~», «~PAE», «~PAE~»"),
    (" : moteurs coupés", "~: moteurs coupés"), (": moteurs coupés", "~: moteurs coupés"),                        # après un mot en gras
    ("1 076 t, 26 563 m² et 9 197 m³ en 20 semaines", "1~076~t, 26~563~m² et 9~197~m³ en 20 semaines"),
    ("60 mm, 50 MPa, 8 kN, 160 °C, 3 293 t, 40%", "60~mm, 50~MPa, 8~kN, 160~°C, 3~293~t, 40~%"),
    ("https://exemple.fr/a?b=1:2 à 8:30, au 1:50", "https://exemple.fr/a?b=1:2 à 8:30, au 1:50"),
    ("4 murs, 2 tonnes, lot 12 200", "4 murs, 2 tonnes, lot 12~200"), ("", ""),
])
def test_ce_qui_ne_se_separe_pas(texte, attendu):
    texte, attendu = texte.replace("~", "\u00a0"), attendu.replace("~", "\u00a0")
    assert espaces_fr(texte) == attendu == espaces_fr(attendu)


def test_le_word_du_memoire_les_porte():
    contenu = {"preambule": "Nos **bennes** : vidées à 80 %.", "partie_a": {}, "partie_b": {}, "partie_c": {}}
    octets = build_memoire_docx(content_json=contenu, project_name="Rue inventée", org_name="Entreprise inventée")
    assert "Nos bennes\u00a0: vidées à 80\u00a0%." in [p.text for p in Document(io.BytesIO(octets)).paragraphs]
