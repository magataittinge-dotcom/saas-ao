"""Un règlement liste les lots de toute l'opération et n'en attribue ici qu'une partie : les autres sont marqués, jamais retirés. Textes inventés, à la forme
d'une dizaine de règlements réels."""
from types import SimpleNamespace

import pytest

from models.project import Project, ProjectDocument
from services import lots_consultes as lc

TOUS = [str(n) for n in range(1, 13)]
TABLE = "\n".join(f"Lot n° {n:02d} : Ouvrage inventé {n}" for n in range(1, 13))


def _dits(texte, detectes=TOUS):
    lus = lc.lots_consultes([texte], detectes)
    return lus and set(lus.lots)


@pytest.mark.parametrize("phrase, lots", [
    ("Seuls les lots 2, 6, 9 et 12 définis à l’article 1.1 font l’objet de la présente consultation.", {"2", "6", "9", "12"}),
    ("Seusl les lots 2, 6, 9 et 12 font l’objet de la présente consultation.", {"2", "6", "9", "12"}),        # la faute de frappe d'un vrai règlement
    ("Le lot n°05 fait l'objet de cette consultation.", {"5"}),
    ("Le présent contrat a pour objet le lot n°6 menuiseries extérieures et intérieures\ndes travaux d'extension de la piscine.", {"6"}),
    ("La consultation a pour objet les lots 6 et 11 de l'opération.", {"6", "11"}),
    ("Les lots 3 à 5 font l'objet de la consultation.", {"3", "4", "5"}),
    ("La présente consultation concerne uniquement le lot 11 - Peinture.", {"11"}),
    ("La consultation ne porte que sur le lot n° 7.", {"7"}),
    ("La présente consultation concerne la relance des lots suivants :\n- Lot n° 6 : Menuiseries\n- Lot n° 11 : Peinture\n3. Durée", {"6", "11"}),
    ("Les 3 lots suivants sont concernés par la présente consultation :\n2 Charpente bois\n4 Couverture\n9 Plomberie", {"2", "4", "9"}),
    ("RELANCE LOTS 6 et 11", {"6", "11"}),
    ("Objet : relance du lot 8 - 15 logements", {"8"}),
    ("Relance des lots infructueux 1 et 3", {"1", "3"}),
    ("Le lot 1 CURAGE ne fait donc pas partie de la présente consultation.", set(TOUS) - {"1"}),
    ("Les lots 1 et 12 ne sont pas concernés par cette consultation.", set(TOUS) - {"1", "12"}),
])
def test_les_lots_de_cette_consultation(phrase, lots):
    assert _dits(f"1.1 Allotissement\n{TABLE}\n1.2 Étendue\n{phrase}\n") == lots


@pytest.mark.parametrize("texte", [
    TABLE,
    f"{TABLE}\nLes lots 1 à 12 font l’objet de la présente consultation.",                       # tous : rien à écarter
    f"{TABLE}\nEn cas de relance du lot 2, le délai est réduit.",
    f"{TABLE}\nL'acheteur pourra procéder à la relance du lot 2.",
    f"{TABLE}\nSeul le lot 15 fait l’objet de la présente consultation.",                        # le dossier ne l'a pas
    f"{TABLE}\nLa présente consultation concerne des travaux de peinture (lot 11) et de sols.",    # rien ne dit « seulement »
    f"{TABLE}\nLa présente consultation concerne uniquement des travaux de rénovation.",
    "La relance du chauffage est faite par le lot 4.",
    f"{TABLE}\nLes percements du lot 3 ne font pas partie de la présente consultation.",
    f"{TABLE}\nLe lot 15 ne fait pas partie de la présente consultation.",
])
def test_dans_le_doute_tous_les_lots_restent(texte):
    assert _dits(texte) is None


def test_la_phrase_de_l_acheteur_et_un_sous_lot():
    lus = lc.lots_consultes([f"{TABLE}\nPréambule. Seul le lot 4b fait l’objet de la\n présente consultation. La suite."], [*TOUS, "4b"])
    assert lus == ({"4b"}, "Seul le lot 4b fait l’objet de la présente consultation")


def _piece(type_, texte):
    return SimpleNamespace(type=type_, extracted_text=texte)


def test_les_autres_lots_sont_marques_jamais_retires():
    lots = [{"id": f"lot{n}", "nom": f"Lot {n}"} for n in (1, 2, 3)]
    assert lc.marquer([_piece("ccap", "RELANCE DU LOT 1"), _piece("rc", None), _piece("pieces_reunies", "RELANCE DU LOT 2")], lots) == {"phrase": "RELANCE DU LOT 2"}
    assert [l.get("hors_consultation") for l in lots] == [True, None, True]
    seuls = [{"id": "lot1"}, {"id": "lot2"}]
    assert lc.marquer([_piece("ccap", "RELANCE DU LOT 1")], seuls) is None and seuls == [{"id": "lot1"}, {"id": "lot2"}]


@pytest.mark.parametrize("nom, dit", [
    ("Lot 00 — Désamiantage – Curage (hors présente consultation)", True),
    ("Lot 1 — Démolition (marché déjà attribué)", True),
    ("Lot 2 — Espaces verts – hors marché", True),
    ("Lot 3 — Mobilier [non concerné par la présente consultation]", True),
    ("Lot 1 — CURAGE – ne fait pas partie de la présente consultation", True),
    ("Lot 4 — Gros œuvre hors d'eau hors d'air", False),
    ("Lot 5 — Ravalement (hors marchés subséquents)", False),
    ("Lot 6 — Marché de maintenance (hors pièces)", False),
    (None, False),
])
def test_l_intitule_dit_lui_meme_que_le_lot_est_ailleurs(nom, dit):
    assert lc.se_dit_hors_consultation(nom) is dit


def test_un_lot_que_son_intitule_ecarte():
    def lots():
        return [{"id": "lot0", "nom": "Lot 00 — Curage (hors présente consultation)"}, {"id": "lot1", "nom": "Lot 01 — Voirie"}, {"id": "lot2", "nom": "Lot 02 — Gros œuvre"}]
    seul = lots()
    assert lc.marquer([_piece("rc", "Les prestations sont réparties en 2 lots")], seul) == {"phrase": "Lot 00 — Curage (hors présente consultation)"}
    assert [l.get("hors_consultation") for l in seul] == [True, None, None]
    avec_phrase = lots()
    assert lc.marquer([_piece("rc", "La présente consultation concerne uniquement les lots 0 et 2.")], avec_phrase)["phrase"].startswith("La présente")
    assert [l.get("hors_consultation") for l in avec_phrase] == [True, True, None]
    tous = lots()[:1]
    assert lc.marquer([_piece("rc", "")], tous) is None and "hors_consultation" not in tous[0]       # jamais une liste vide


def test_le_compte_annonce_ne_paie_pas_un_appel_pour_le_lot_d_ailleurs():
    from services.ai.lot_fallback import should_trigger
    lots = [{"id": "lot0", "nom": "Lot 00 — Curage (hors présente consultation)"}, {"id": "lot1", "nom": "Lot 01 — Voirie"}, {"id": "lot2", "nom": "Lot 02 — Gros œuvre"}]
    assert [should_trigger(lots, annonce, True)[0] for annonce in (1, 2, 3, 4)] == [True, False, False, True]


def test_l_ecran_des_lots_le_recoit(client, db_session, test_org, monkeypatch):
    import routers.projects as projects_mod
    db_session.add(Project(id="p-relance", organization_id=test_org.id, name="AO"))
    doc = {"id": "rc", "file_name": "RC.pdf", "file_url": "/uploads/projects/p-relance/RC.pdf", "type": "rc", "related_lots": None,
           "extracted_text": f"{TABLE}\nSeuls les lots 2 et 3 font l’objet de la présente consultation."}
    db_session.add(ProjectDocument(project_id="p-relance", **doc))
    db_session.commit()
    monkeypatch.setattr(projects_mod.lot_detector, "detect",
                        lambda *a, **k: [{"id": f"lot{n}", "nom": f"Lot {n} — Ouvrage inventé {n}", "confidence": 100, "sources": ["rc_table"]} for n in range(1, 13)])
    projects_mod._run_lot_detection_background("p-relance", [doc], projects_mod.UPLOADS_ROOT, sans_ia=False)
    recu = client.get("/api/projects/p-relance/lots").json()
    assert [l["id"] for l in recu["lots"] if not l.get("hors_consultation")] == ["lot2", "lot3"] and len(recu["lots"]) == 12
    assert recu["ecartes"]["autre_consultation"] == {"phrase": "Seuls les lots 2 et 3 font l’objet de la présente consultation"}
    assert sum(1 for l in client.get("/api/projects/p-relance").json()["lots_detectes"] if l.get("hors_consultation")) == 10


def test_mes_ao_sait_aussi_quels_lots_sont_proposes(client, db_session, test_org):
    db_session.add(Project(id="p-liste", organization_id=test_org.id, name="AO", lots_detectes=[
        {"id": "lot1", "nom": "Lot 1", "sources": ["rc_table"]}, {"id": "lot2", "nom": "Lot 2", "hors_consultation": True}]))
    db_session.commit()
    [ao] = [p for p in client.get("/api/projects").json() if p["id"] == "p-liste"]
    assert ao["lots_detectes"] == [{"id": "lot1", "nom": "Lot 1"}, {"id": "lot2", "nom": "Lot 2", "hors_consultation": True}]


def test_une_rangee_de_croix_n_est_pas_un_lot():
    """« … propres à chaque lot X X X » d'un tableau des limites de prestations devenait le lot 24 ; « Lot X : » est un blanc à remplir."""
    from services.lot_detector import _detect_lots_from_rc_text
    lus = _detect_lots_from_rc_text("Règlement de la consultation\nLot A : Voirie\nLot B : Peinture\nCH-03 Repli propre à chaque lot X X X X X\nLot X : désignation", "rc")
    assert [(l.id, l.nom) for l in lus] == [("lot1", "Lot A — Voirie"), ("lot2", "Lot B — Peinture")]
