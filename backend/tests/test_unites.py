"""Les unités s'écrivent pareil dans tout le mémoire : un même mémoire disait « m3 » et « m³ », « 20x50 » et « 20 × 50 »."""
import pytest

from services.unites import ecrites


@pytest.mark.parametrize("ecrit, voulu", [
    ("53 m3 de fouilles, 120m2 de dalle", "53 m³ de fouilles, 120m² de dalle"),
    ("350 kg/m3, 15 kg/m², 2 kN/m2 et 4 cm2", "350 kg/m³, 15 kg/m², 2 kN/m² et 4 cm²"),
    ("| Dallage (m2) | 40 |", "| Dallage (m²) | 40 |"),
    ("briques de 20x50 et 20 x 20x50 cm", "briques de 20 × 50 et 20 × 20 × 50 cm"),
    ("semelles 0,60 X 0,40 m", "semelles 0,60 × 0,40 m"),
    ("déjà 20 × 50 cm, 12 m³", "déjà 20 × 50 cm, 12 m³"),
    ("camion 6x4 et chargeuse 4x4", "camion 6x4 et chargeuse 4x4"),
    ("dalle de 24x4 cm", "dalle de 24 × 4 cm"),
    ("lot AM2, repère Fm3, m25, m2000, 3 x par jour", "lot AM2, repère Fm3, m25, m2000, 3 x par jour"),
])
def test_une_seule_ecriture(ecrit, voulu):
    assert ecrites(ecrit) == voulu == ecrites(voulu)
