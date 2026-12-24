"""La date de remise se corrige : un acheteur reporte sa remise, ou le règlement ne la donne pas.

Avant : rien dans le produit ne permettait de la changer. La date saisie passe avant celle du dossier partout où l'échéance
sert (écrans, score, rétro-planning, questions, alertes). Dates passées, pendule réglée : la vraie date ne cache rien."""
from datetime import date, datetime, timezone

import pytest

from models.audit_log import AuditLog
from models.notification import Notification
from models.organization import Organization
from models.project import Project, ProjectDocument
from services import notifications
from services.heure_paris import PARIS
from tests.test_heure_paris import a, serveur_en_temps_universel  # noqa: F401 — la pendule, et le serveur comme en production

REGLEMENT = {"date": "2026-03-20", "heure": "12h00"}
RC = ("Les offres doivent parvenir au plus tard le 20/03/2026 à 12h00. Les questions parviennent à l'acheteur au plus tard "
      "10 jours avant la date limite de dépôt des plis.")


@pytest.fixture
def ao(a, db_session, test_org):  # noqa: F811
    """Un AO analysé, le 2 mars 2026 ; le règlement donne le 20 mars à 12 h."""
    a(datetime(2026, 3, 2, 9, tzinfo=timezone.utc))

    def creer(pid="ao", remise=REGLEMENT, rc=RC, questions="2026-03-10", **champs):
        ranges = {"_all": {"date_limite_remise": {"value": remise, "source": remise and {"document": "RC.pdf", "excerpt": RC}},
                           "date_limite_questions": {"value": remise and questions, "source": None}}}
        db_session.add(Project(id=pid, organization_id=test_org.id, name="École",
                               **{"status": "analyzed", "critical_fields": ranges, **champs}))
        db_session.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="RC.pdf", extracted_text=rc))
        db_session.commit()
        return pid
    return creer


def _corriger(client, jour, heure=None, pid="ao"):
    r = client.patch(f"/api/projects/{pid}", json={"deadline": jour, "deadline_heure": heure})
    assert r.status_code == 200, r.text
    return r.json()


def _calculs(client, pid="ao") -> dict:
    """Ce que disent le score, le rétro-planning et la carte des questions."""
    score = client.get(f"/api/projects/{pid}/synorix-score").json()
    delai = next(c for c in score["composantes"] if c["id"] == "delai")
    etapes = {e["id"]: (e["date"], e["heure"]) for e in client.get(f"/api/projects/{pid}/retroplanning").json()["steps"]}
    return {"delai": delai["explication"], "source": bool(delai["source"]), "remise": etapes.get("deadline"),
            "questions": etapes.get("questions", (None,))[0],
            "carte": client.get(f"/api/projects/{pid}/date-limite-questions").json()["date"]}


def test_la_remise_reportee_vaut_partout_et_le_reglement_reste_rappele(client, ao):
    ao()
    assert _calculs(client) == {"delai": "Il reste 18 jours pour préparer la réponse.", "source": True, "questions": "2026-03-10",
                                "remise": ("2026-03-20", "12h00"), "carte": "2026-03-10"}
    corps = _corriger(client, "2026-04-03", "16:30")
    assert corps["echeance"] == {"date": "2026-04-03", "heure": "16h30"} and corps["echeance_dossier"] == REGLEMENT
    # dix jours avant la nouvelle date ; plus de source : le règlement ne la dit pas
    assert _calculs(client) == {"delai": "Il reste 32 jours pour préparer la réponse.", "source": False, "questions": "2026-03-24",
                                "remise": ("2026-04-03", "16h30"), "carte": "2026-03-24"}
    # les faits lus dans le règlement, eux, ne changent pas
    assert client.get("/api/projects/ao/critical-fields").json()["fields"]["date_limite_remise"]["value"] == REGLEMENT


def test_un_dernier_jour_des_questions_ecrit_en_date_ne_bouge_pas(client, ao, db_session):
    """Le calendrier garde la date relevée par l'analyse, la carte celle du règlement (qui passe avant le CCAP)."""
    db_session.add(ProjectDocument(project_id="ao", type="ccap", file_url="x", file_name="CCAP.pdf",
                                   extracted_text="Les questions sont posées avant le 05/03/2026."))
    ao(rc="Remise le 20/03/2026 à 12h00. Les questions sont posées avant le 10/03/2026.", questions="2026-03-12")
    _corriger(client, "2026-04-03")
    calculs = _calculs(client)
    assert (calculs["questions"], calculs["carte"], calculs["remise"]) == ("2026-03-12", "2026-03-10", ("2026-04-03", None))


@pytest.mark.parametrize("retour", [("2026-03-20", "12h00"), ("2026-03-20", None), (None, None)])
def test_revenir_a_la_date_du_dossier_lui_rend_la_main(client, ao, db_session, retour):
    ao()
    _corriger(client, "2026-04-03", "16h30")
    corps = _corriger(client, *retour)
    assert corps["echeance"] == REGLEMENT and corps["echeance_dossier"] is None
    assert corps["deadline"] is None and corps["deadline_heure"] is None
    projet = db_session.get(Project, "ao")
    # une nouvelle analyse lit un règlement modifié : sa date est suivie
    projet.critical_fields = {"_all": {"date_limite_remise": {"value": {"date": "2026-03-27", "heure": "12h00"}, "source": None}}}
    db_session.commit()
    assert client.get("/api/projects/ao").json()["echeance"]["date"] == "2026-03-27"


def test_seule_l_heure_change(client, ao):
    ao()
    corps = _corriger(client, "2026-03-20", "17h00")
    assert corps["echeance"] == {"date": "2026-03-20", "heure": "17h00"} and corps["echeance_dossier"] == REGLEMENT
    assert _calculs(client)["remise"] == ("2026-03-20", "17h00")


@pytest.mark.parametrize("remise", [None, {"date": "courant mars", "heure": None}])
def test_un_reglement_sans_date_lisible_recoit_celle_du_client(client, ao, remise):
    ao(remise=remise, rc=RC.replace("20/03/2026", "20 courant"))
    assert client.get("/api/projects/ao").json()["echeance"] is None
    corps = _corriger(client, "2026-03-20", "12 h")
    assert corps["echeance"] == REGLEMENT and corps["echeance_dossier"] is None
    assert _calculs(client) == {"delai": "Il reste 18 jours pour préparer la réponse.", "source": False, "questions": "2026-03-10",
                                "remise": ("2026-03-20", "12h00"), "carte": "2026-03-10"}


def test_la_date_d_un_avis_garde_l_heure_du_reglement(client, ao):
    """Un AO créé depuis la veille porte la date de l'avis : le règlement qui donne le même jour garde sa source et son heure,
    même quand l'analyse n'a pas rangé ses champs (calculés à la lecture)."""
    ao(deadline=date(2026, 3, 20))
    ao("ancien", deadline=date(2026, 3, 20), critical_fields=None)
    for pid in ("ao", "ancien"):
        assert _calculs(client, pid) == {"delai": "Il reste 18 jours pour préparer la réponse.", "source": True,
                                         "questions": "2026-03-10", "remise": ("2026-03-20", "12h00"), "carte": "2026-03-10"}
    ao("autre", deadline=date(2026, 3, 27))                     # l'avis et le règlement ne disent pas la même chose : dit
    assert client.get("/api/projects/autre").json()["echeance_dossier"] == REGLEMENT


def test_un_lot_ajoute_garde_la_date_et_l_heure_du_reglement(client, ao, db_session):
    """Le règlement vaut pour tous les lots. Pendant l'analyse d'un second lot, l'heure disparaissait de l'écran, et l'alerte
    croyait la remise ouverte jusqu'à minuit."""
    reporte = {"date": "2026-03-24", "heure": "17h00"}
    lus = {lot: {"date_limite_remise": {"value": valeur, "source": None}} for lot, valeur in (("lot1", REGLEMENT), ("lot2", reporte))}

    def echeance(lot, releve, *analyses):
        projet = db_session.get(Project, "ao")
        projet.selected_lot, projet.infos_marche = lot, {"date_limite_reponse": releve}
        projet.critical_fields = {cle: lus[cle] for cle in analyses}
        db_session.commit()
        return client.get("/api/projects/ao").json()["echeance"]
    ao()
    assert echeance("lot2", "2026-03-20", "lot1") == REGLEMENT
    # Un nouveau règlement a reporté la remise entre deux analyses : un troisième lot suit la dernière, et le lot 1 ce qu'il a lu.
    assert echeance("lot3", "2026-03-24", "lot1", "lot2") == reporte and echeance("lot1", "2026-03-24", "lot1", "lot2") == REGLEMENT
    # Personne ne donne d'heure pour ce jour-là : la date seule, jamais l'heure d'un autre jour.
    assert echeance("lot3", "2026-03-27", "lot1", "lot2") == {"date": "2026-03-27", "heure": None}
    assert echeance("lot3", "courant mars", "lot1") == REGLEMENT and echeance("lot3", "courant mars") is None


def test_un_changement_de_statut_ne_touche_pas_a_la_date(client, ao, db_session):
    ao()
    _corriger(client, "2026-04-03", "16h30")
    assert client.patch("/api/projects/ao", json={"status": "soumis"}).json()["echeance"] == {"date": "2026-04-03", "heure": "16h30"}


def test_chaque_changement_est_journalise_une_fois(client, ao, db_session, test_org):
    ao()
    _corriger(client, "2026-04-03", "16h30")
    _corriger(client, "2026-04-03", "16h30")                    # rien ne change : rien au journal
    _corriger(client, None)
    lignes = db_session.query(AuditLog).filter_by(action="project.deadline", target_id="ao").order_by(AuditLog.created_at).all()
    nouvelle = {"date": "2026-04-03", "heure": "16h30"}
    assert [(l.extra["de"], l.extra["vers"]) for l in lignes] == [(REGLEMENT, nouvelle), (nouvelle, REGLEMENT)]
    assert {l.organization_id for l in lignes} == {test_org.id}


@pytest.mark.parametrize("corps", [
    {"deadline_heure": "12h00"}, {"deadline": None, "deadline_heure": "12h00"}, {"deadline": "2026-04-03", "deadline_heure": "25h00"},
    {"deadline": "2026-04-03", "deadline_heure": "vers midi"}, {"deadline": "2026-04-03", "deadline_heure": "1" * 500},
    {"deadline": "1026-04-03"}, {"deadline": "9999-12-31"}, {"deadline": "03/04/2026"}, {"deadline": "2026-02-30"},
])
def test_une_date_ou_une_heure_impossible_est_refusee(client, ao, corps):
    ao()
    assert client.patch("/api/projects/ao", json=corps).status_code == 422
    assert client.get("/api/projects/ao").json()["echeance"] == REGLEMENT


def test_l_ao_d_une_autre_entreprise_ne_se_corrige_pas(client, ao, db_session):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.add(Project(id="voisin", organization_id="org-voisine", name="AO voisin", deadline=date(2026, 3, 20)))
    db_session.commit()
    assert client.patch("/api/projects/voisin", json={"deadline": "2026-04-03"}).status_code == 404
    db_session.expire_all()
    assert db_session.get(Project, "voisin").deadline == date(2026, 3, 20)


def test_les_alertes_suivent_la_date_et_l_heure_saisies(client, ao, db_session):
    for pid in ("reportee", "avancee", "passee"):
        ao(pid)
    _corriger(client, "2026-04-03", "16h30", "reportee")
    _corriger(client, "2026-03-18", "9h00", "avancee")
    _corriger(client, "2026-03-17", "5h30", "passee")
    assert notifications.run_daily_scan(db_session, datetime(2026, 3, 17, 6, tzinfo=PARIS)) == 1
    alerte = db_session.query(Notification).one()
    assert alerte.project_id == "avancee" and "est demain (18/03/2026 à 9h00)" in alerte.corps


def test_le_score_du_dossier_lit_la_meme_date(client, ao):
    ao()
    assert client.get("/api/projects/ao/go-no-go").json()["breakdown"]["temps"]["message"] == "Confortable : 18 jours"
