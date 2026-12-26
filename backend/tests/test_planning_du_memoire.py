"""Le planning des travaux que le mémoire dessine : ses phases se chevauchent, et il se pose, se change ou se retire une fois le mémoire rédigé.

Les phases se suivaient toujours bout à bout, et un mémoire rédigé sans planning n'en recevait plus, même quand le règlement le note."""
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

import routers.memoire as routes
from models.memoire import MemoireTechnique
from models.organization import Organization
from models.project import Project
from schemas.memoire import MemoireGenerateRequest
from services.ai.memoire_entreprise import chantier_dit
from services.visuels import assemblage, limites
from services.visuels.couleurs import Theme
from services.visuels.gantt import gantt_svg, phases_valides
from tests.test_informations_memoire import _projet
from tests.test_memoire_par_lot import _joindre, ao, ia, lot1_redige  # noqa: F401

PHASES = [
    {"nom": "Terrassements", "duree_semaines": 4, "debut_semaine": 1},
    {"nom": "Réseaux", "duree_semaines": 3, "debut_semaine": 3},
    {"nom": "Revêtements", "duree_semaines": 2},                     # sans début : à la suite de la précédente
]


def test_les_phases_se_chevauchent_et_la_duree_est_celle_du_chantier():
    assert [(p["debut"], p["fin"]) for p in phases_valides(PHASES)] == [(1, 4), (3, 5), (6, 7)]
    dessous = [*PHASES, {"nom": "Contrôles", "duree_semaines": 1, "debut_semaine": 2}]      # la dernière écrite n'est pas la dernière finie
    svg, alt, paysage, _ = gantt_svg(dessous, Theme("#1E40AF"))
    assert "Durée totale du planning : 7 semaines" in svg and not paysage
    assert "Réseaux (S3 à S5, 3 sem.)" in alt and "Durée totale : 7 semaines" in alt
    barres = [(float(r.get("x")), float(r.get("width"))) for r in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}rect") if r.get("class") == "gantt-bar"]
    assert barres[0][0] < barres[1][0] < barres[0][0] + barres[0][1], "le réseau commence avant la fin des terrassements"
    assert chantier_dit({"gantt_phases": PHASES})["phases du chantier"][1] == "S3 à S5 : Réseaux (3 semaines)"


def test_une_semaine_de_debut_illisible_laisse_la_phase_a_la_suite():
    for debut in (0, -3, "x", None):
        assert phases_valides([PHASES[0], {"nom": "Pose", "duree_semaines": 1, "debut_semaine": debut}])[1]["debut"] == 5


@pytest.mark.parametrize("phases, accepte", [
    ([{"nom": "Pose", "duree_semaines": 260, "debut_semaine": 261}], True),
    ([{"nom": "Pose", "duree_semaines": 260, "debut_semaine": 262}], False),
    ([{"nom": f"P{i}", "duree_semaines": 100, "debut_semaine": 1} for i in range(50)], True),                  # ensemble, pas bout à bout
    ([{"nom": "Pose", "duree_semaines": 1, "debut_semaine": 520}, {"nom": "Repli", "duree_semaines": 1}], False),
    ([{"nom": "Pose", "duree_semaines": 1, "debut_semaine": 0}], False),
])
def test_dix_ans_au_plus_chevauchement_compris(phases, accepte):
    if accepte:
        assert len(MemoireGenerateRequest(gantt_phases=phases).gantt_phases) == len(phases)
        assert phases_valides(phases)
    else:
        with pytest.raises(ValidationError):
            MemoireGenerateRequest(gantt_phases=phases)


def test_l_ecran_le_place_ou_le_word_le_dessine():
    source = (Path(__file__).parents[2] / "frontend/src/lib/planningTravaux.ts").read_text(encoding="utf-8")
    hotes = re.search(r"HOTES_PLANNING = \[(.*?)\]", source).group(1)
    assert tuple(re.findall(r"'([a-z_.]+)'", hotes)) == assemblage._HOTES["gantt"]
    assert [int(re.search(rf"{nom} = (\d+)", source).group(1)) for nom in ("PHASES_MAX", "DUREE_MAX", "TOTAL_MAX")] == [
        limites.GANTT_MAX_PHASES, limites.GANTT_DUREE_MAX, limites.GANTT_TOTAL_MAX]


# ── Le mémoire est rédigé ─────────────────────────────────────────────────────

def _planning(client, chemin, phases, lot="lot1"):
    return client.put(f"{chemin}/planning?lot={lot}", json={"phases": phases})


def test_un_memoire_redige_recoit_un_planning_que_le_word_dessine_puis_le_perd(client, db_session, test_org):
    chemin = _projet(db_session, test_org.id, contenu={"preambule": "P.", "partie_c": {"delai": "Neuf semaines."}}, variables={"delai": "9 semaines"})

    def dessine():
        recu = client.get(f"{chemin}/export-docx?lot=lot1")
        assert recu.status_code == 200, recu.text
        return "Planning prévisionnel des travaux" in zipfile.ZipFile(io.BytesIO(recu.content)).read("word/document.xml").decode()

    assert not dessine()
    assert _planning(client, chemin, PHASES).json() == {"phases": 3}
    assert client.get(chemin).json()["variables"] == {"delai": "9 semaines", "gantt_phases": PHASES}
    assert dessine()
    assert _planning(client, chemin, []).json() == {"phases": 0}
    assert client.get(chemin).json()["variables"] == {"delai": "9 semaines"}
    assert not dessine()


def test_il_ne_se_pose_ni_ailleurs_ni_hors_bornes(client, db_session, test_org):
    db_session.add(Organization(id="org-autre-plan", name="Autre"))
    db_session.commit()
    chemin, d_autrui = _projet(db_session, test_org.id), _projet(db_session, "org-autre-plan", "p-autrui")
    assert _planning(client, d_autrui, PHASES).status_code == 404
    assert _planning(client, chemin, PHASES, lot="").status_code == 404                  # ce lot n'a pas de mémoire
    assert _planning(client, chemin, PHASES * 20).status_code == 422
    assert client.put(f"{chemin}/planning?lot=lot1", json={"phases": PHASES, "autre": 1}).status_code == 422
    db_session.expire_all()
    assert [m.variables for m in db_session.query(MemoireTechnique)] == [None, None]


def test_chaque_lot_garde_le_sien(client, db_session, test_org):
    chemin = _projet(db_session, test_org.id)
    db_session.add(MemoireTechnique(project_id="p-info", lot="lot2", content_json={}))
    db_session.commit()
    assert _planning(client, chemin, PHASES, lot="lot2").status_code == 200            # l'écran montrait ce lot, un autre est ouvert depuis
    db_session.expire_all()
    assert {m.lot: bool(m.variables) for m in db_session.query(MemoireTechnique)} == {"lot1": False, "lot2": True}


@pytest.mark.parametrize("pose", [PHASES, []])
def test_change_pendant_qu_une_partie_se_refait_il_reste(client, ia, lot1_redige, monkeypatch, pose):  # noqa: F811
    db = lot1_redige
    db.query(MemoireTechnique).one().variables = {"nb_ouvriers": 4, "gantt_phases": [{"nom": "Avant", "duree_semaines": 1}]}
    db.commit()
    chemin = f"/api/projects/{db.query(Project).one().id}/memoire"

    async def refaire(self, *a, **demande):
        assert demande["variables"]["gantt_phases"][0]["nom"] == "Avant"
        assert _planning(client, chemin, pose).status_code == 200                       # le client le change pendant l'appel au modèle
        return "Refaite.", {}

    monkeypatch.setattr(routes.MemoireGenerator, "refaire_section", refaire)
    assert client.post(f"{chemin}/sections/partie_b/dechets/refaire?lot=lot1").status_code == 200
    _joindre()
    db.expire_all()
    memoire = db.query(MemoireTechnique).one()
    assert memoire.content_json["partie_b"]["dechets"] == "Refaite."
    assert memoire.variables.get("gantt_phases") == (pose or None) and memoire.variables["nb_ouvriers"] == 4
