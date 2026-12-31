"""
Tests C20 — rétro-planning auto (déterministe, 0 € API).

Timeline ordonnée : visite de site (si obligatoire) → date limite questions
→ dépôt recommandé (deadline − 24h) → deadline.
Aucune date inventée : étape sans date → absente. Dates passées marquées.
"""
from datetime import date, timedelta

import pytest



def _cf(remise=None, heure=None, questions=None, visite_statut=None, visite_date=None):
    """Construit un critical_fields minimal (format C5)."""
    return {
        "date_limite_remise": {
            "value": {"date": remise, "heure": heure} if remise else None,
            "source": None,
        },
        "date_limite_questions": {"value": questions, "source": None},
        "visite_site": {
            "value": {"statut": visite_statut or "non_mentionnee", "date": visite_date},
            "source": None,
        },
        "criteres": {"value": None, "source": None},
        "penalites": {"value": None, "source": None},
        "delai_execution": {"value": None, "source": None},
    }


FUTURE = (date.today() + timedelta(days=30)).isoformat()
FUTURE_Q = (date.today() + timedelta(days=20)).isoformat()
FUTURE_V = (date.today() + timedelta(days=10)).isoformat()


def test_full_timeline_ordered():
    from services.retroplanning import build_retroplanning

    steps = build_retroplanning(_cf(
        remise=FUTURE, heure="12h00", questions=FUTURE_Q,
        visite_statut="obligatoire", visite_date=FUTURE_V,
    ))
    ids = [s["id"] for s in steps]
    assert ids == ["visite", "questions", "depot_recommande", "deadline"]
    # Ordre chronologique strict
    dates = [s["date"] for s in steps]
    assert dates == sorted(dates)


@pytest.mark.parametrize("remise, depot_le", [
    ("2027-01-14", "2027-01-13"),        # un jeudi : la veille
    ("2027-01-11", "2027-01-08"),        # un lundi (vu sur un vrai marché : « dimanche 10 janvier ») : le vendredi
    ("2027-01-04", "2026-12-31"),        # après le jour de l'an
    ("2027-03-30", "2027-03-26"),        # le mardi qui suit Pâques
    ("2027-05-07", "2027-05-05"),        # le lendemain de l'Ascension
])
def test_depot_recommande_le_jour_ouvre_d_avant(remise, depot_le):
    from services.retroplanning import build_retroplanning

    steps = build_retroplanning(_cf(remise=remise, heure="12h00"))
    depot = next(s for s in steps if s["id"] == "depot_recommande")
    deadline = next(s for s in steps if s["id"] == "deadline")
    assert depot["date"] == depot_le
    assert "recommand" in depot["label"].lower()
    assert "saturent" in (depot["note"] or "")
    assert deadline["date"] == remise
    assert deadline["heure"] == "12h00"


def test_steps_without_date_are_omitted():
    from services.retroplanning import build_retroplanning

    # Pas de questions, pas de visite → seulement dépôt recommandé + deadline
    steps = build_retroplanning(_cf(remise=FUTURE))
    ids = [s["id"] for s in steps]
    assert ids == ["depot_recommande", "deadline"]


@pytest.mark.parametrize("ecarts, periode, attendu", [
    ([-3, 4, 9], False, 4), ([-9, -3], False, -3), ([2, 9], False, 2),          # le prochain jour ; tous passés : le dernier
    ([-3, 9], True, 9), ([2, 9], True, 9),                                       # une période : jusqu'à son dernier jour
])
def test_plusieurs_jours_de_visite_au_choix(ecarts, periode, attendu):
    from services.retroplanning import build_retroplanning

    dates = [(date.today() + timedelta(days=e)).isoformat() for e in ecarts]
    champs = _cf(remise=FUTURE, visite_statut="obligatoire", visite_date=dates[0])
    champs["visite_site"]["value"] |= {"jours": dates, "periode": periode}
    etape = next(s for s in build_retroplanning(champs) if s["id"] == "visite")
    assert (etape["date"], etape["passed"]) == ((date.today() + timedelta(days=attendu)).isoformat(), attendu < 0)
    assert (etape["label"].startswith("Dernier jour"), etape["note"] is None) == (periode, periode)


def test_les_limites_de_la_visite_suivent_la_remise_retenue():
    from services.retroplanning import build_retroplanning

    def etapes(statut, *limites, visite_date=None):
        champs = _cf(remise="2027-01-20", visite_statut=statut, visite_date=visite_date)
        champs["visite_site"]["value"]["limites"] = list(limites)
        return [(s["id"], s["label"], s["date"], s["note"]) for s in build_retroplanning(champs, date(2027, 1, 1)) if "visite" in s["label"].lower()]

    demande, faire = {"quoi": "demande", "delai": "8 jours", "jours": 8}, {"quoi": "visite", "date": "2027-01-15"}
    assert etapes("obligatoire", demande, faire) == [
        ("demande_limite", "Dernier jour pour demander la visite", "2027-01-12", None),
        ("visite_limite", "Dernier jour pour la visite obligatoire", "2027-01-15", None)]
    assert etapes("facultative", demande, faire) == [("demande_limite", "Dernier jour pour demander la visite", "2027-01-12", "Le règlement ne l’impose pas.")]
    assert [e[0] for e in etapes("obligatoire", faire, visite_date="2027-01-08")] == ["visite"]            # son jour est écrit
    assert etapes("obligatoire", {"quoi": "visite", "delai": "dix jours ouvrés", "jours": None}) == []      # rien ne s'invente


def test_une_visite_qui_s_annonce_a_son_dernier_jour_et_son_heure():
    from services.retroplanning import build_retroplanning

    def etapes(limite, jours=("2027-01-12", "2027-01-14"), le=date(2027, 1, 1), **plus):
        champs = _cf(remise="2027-01-27", visite_statut="obligatoire", visite_date=jours[0])
        champs["visite_site"]["value"] |= {"jours": list(jours), "limites": [limite], **plus}
        return [(s["id"], s["date"], s["heure"], s["note"]) for s in build_retroplanning(champs, le) if s["id"].startswith("visite")]

    trois, heures = {"quoi": "annonce", "delai": "3 jours", "jours": 3}, {"2027-01-12": "à 14\u00a0h", "2027-01-14": "à 10\u00a0h\u00a030"}
    prevenir, autres = "Le règlement demande de prévenir l’acheteur 3 jours avant.", "Le règlement propose d’autres jours : voir « Visite du site »."
    assert etapes(trois, heures=heures) == [("visite_annonce", "2027-01-09", None, prevenir), ("visite", "2027-01-12", "14h00", autres)]
    assert etapes(trois, heures=heures, le=date(2027, 1, 13))[0][1] == "2027-01-11"                       # le premier jour passé, ceux du suivant
    assert etapes(trois, heures=heures, le=date(2027, 1, 13))[1][1:3] == ("2027-01-14", "10h30")
    assert [e[:3] for e in etapes({"quoi": "annonce"}, heures={"2027-01-12": "de 9\u00a0h à 12\u00a0h"})] == [("visite", "2027-01-12", None)]
    assert [e[0] for e in etapes({"quoi": "annonce", "delai": "deux jours ouvrés", "jours": None})] == ["visite"]      # rien ne s'invente
    assert [e[1:3] for e in etapes(trois, periode=True, heures={"2027-01-14": "à 9\u00a0h"})] == [("2027-01-11", None), ("2027-01-14", None)]


def test_visite_facultative_not_included():
    from services.retroplanning import build_retroplanning

    steps = build_retroplanning(_cf(
        remise=FUTURE, visite_statut="facultative", visite_date=FUTURE_V,
    ))
    assert "visite" not in [s["id"] for s in steps]


def test_la_visite_que_l_acheteur_recommande_a_son_jour():
    from services.retroplanning import build_retroplanning

    def etapes(**dit):
        champs = _cf(remise="2027-01-29", visite_statut="facultative", visite_date="2027-01-04")
        champs["visite_site"]["value"] |= {"jours": ["2027-01-04", "2027-01-11"], **dit}
        return [(s["label"], s["date"]) for s in build_retroplanning(champs, date(2027, 1, 1)) if s["id"] == "visite"]

    assert etapes(conseillee=True, compte=True) == [("Visite du site, recommandée", "2027-01-04")]
    assert etapes(compte=True) == [("Visite du site, prise en compte", "2027-01-04")]


def test_visite_obligatoire_without_date_omitted():
    """Visite obligatoire mais sans date connue → pas d'étape (date jamais
    inventée) — l'info reste dans le bandeau critique."""
    from services.retroplanning import build_retroplanning

    steps = build_retroplanning(_cf(remise=FUTURE, visite_statut="obligatoire"))
    assert "visite" not in [s["id"] for s in steps]


def test_past_dates_marked():
    from services.retroplanning import build_retroplanning

    past_q = (date.today() - timedelta(days=5)).isoformat()
    steps = build_retroplanning(_cf(remise=FUTURE, questions=past_q))
    questions = next(s for s in steps if s["id"] == "questions")
    deadline = next(s for s in steps if s["id"] == "deadline")
    assert questions["passed"] is True
    assert deadline["passed"] is False


def test_no_deadline_no_timeline():
    from services.retroplanning import build_retroplanning

    assert build_retroplanning(_cf(questions=FUTURE_Q)) == [
        s for s in build_retroplanning(_cf(questions=FUTURE_Q)) if s["id"] == "questions"
    ]
    # Sans deadline il ne peut pas y avoir de dépôt recommandé
    ids = [s["id"] for s in build_retroplanning(_cf(questions=FUTURE_Q))]
    assert "depot_recommande" not in ids and "deadline" not in ids


def test_endpoint_retroplanning(client, db_session, test_org):
    from models.project import Project

    p = Project(
        id="proj-c20", organization_id=test_org.id, name="Gueux", selected_lot="lot1",
        critical_fields={"lot1": _cf(remise=FUTURE, heure="12h00", questions=FUTURE_Q)},
    )
    db_session.add(p)
    db_session.commit()

    resp = client.get("/api/projects/proj-c20/retroplanning")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ids = [s["id"] for s in body["steps"]]
    assert ids == ["questions", "depot_recommande", "deadline"]
