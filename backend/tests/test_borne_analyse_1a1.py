"""Tranche 1a-1 — coût d'une analyse en unités (`services/borne_analyse.py`) et route d'estimation
`POST /{project_id}/analyze/estimation`.

Prouvé ici :
1. la formule, sur les cas chiffrés de la décision (fonction pure, textes fabriqués) ;
2. le compte d'appels de l'estimation est ÉGAL au nombre réel d'appels du faux client du SDK, passe 1 lue ou déjà en base ;
3. la route d'estimation n'écrit rien (ni unité, ni dépense, ni statut) et n'appelle jamais le modèle ;
4. mêmes refus que le lancement (autre organisation 404, lot inconnu 422, aucun document 400) ;
5. les variables d'environnement règlent N, le coefficient et le plafond (0 coupe le plafond).
Aucun appel réel."""
from datetime import date

import pytest

from models.compliance_item import ComplianceItem
from models.depot_entreprise import CoutIA
from models.project import Project
from models.quota_consumption import QuotaConsumption
from services import borne_analyse
from services.ai import dce_analyzer
from services.pieces_lues import photo
from tests.test_couts_ia_c03_client_simule import FauxClient, _attendre, _projet, client_simule  # noqa: F401


@pytest.fixture(autouse=True)
def _reglages_par_defaut(monkeypatch):
    for nom in ("ANALYSE_TRANCHES_PAR_UNITE", "ANALYSE_COEF_RELECTURE", "ANALYSE_APPELS_MAX_PAR_LANCEMENT"):
        monkeypatch.delenv(nom, raising=False)


def _texte(k: int) -> str:
    """Un texte fabriqué qui donne exactement k appels (voir `_appels_fabriques`)."""
    return f"appels:{k}" if k else ""


@pytest.fixture
def appels_fabriques(monkeypatch):
    """`_build_call_texts` remplacé : « appels:k » donne k appels, sans texte réel à découper."""
    def faux(texte):
        return ["x"] * int(texte.split(":")[1]) if texte else []
    monkeypatch.setattr(dce_analyzer, "_build_call_texts", faux)


def _specs(n_lots: int, communs: int = 15, propres: int = 4) -> list[dict]:
    return [{"lot_id": f"lot{i}", "pass2_commun": _texte(communs), "pass2_text": _texte(propres)}
            for i in range(1, n_lots + 1)]


# ── 1. La formule ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lots,reels,pondere,unites", [
    (1, 23, 23.0, 1),
    (3, 61, 53.5, 2),
    (9, 175, 145.0, 5),
    (10, 194, 160.25, 6),
])
def test_cas_chiffres_de_la_decision(appels_fabriques, lots, reels, pondere, unites):
    e = borne_analyse.estimer(_texte(4), _specs(lots), passe1_deja_lue=False)
    assert e.appels_reels == reels
    assert e.appels_ponderes == pytest.approx(pondere)
    assert e.unites == unites
    assert e.appels_passe1 == 4
    assert [(l.lot_id, l.appels_communs, l.appels_propres) for l in e.lots][0] == ("lot1", 15, 4)


def test_coefficient_zero_dix_lots(appels_fabriques, monkeypatch):
    monkeypatch.setenv("ANALYSE_COEF_RELECTURE", "0")
    e = borne_analyse.estimer(_texte(4), _specs(10), passe1_deja_lue=False)
    assert e.appels_ponderes == pytest.approx(59)   # 4 + 15 + 0 + 40
    assert e.unites == 2


@pytest.mark.parametrize("appels,unites", [(30, 1), (31, 2), (0, 1), (60, 2), (61, 3)])
def test_un_lot_seuil_de_la_tranche(appels_fabriques, appels, unites):
    e = borne_analyse.estimer(_texte(appels), [{"lot_id": "lot1", "pass2_commun": None, "pass2_text": None}], False)
    assert e.unites == unites


def test_passe1_deja_lue_ne_compte_pas(appels_fabriques):
    e = borne_analyse.estimer(_texte(4), _specs(3), passe1_deja_lue=True)
    assert e.appels_passe1 == 0 and e.appels_reels == 57
    assert e.appels_ponderes == pytest.approx(49.5)


def test_textes_vides_ou_absents_comptent_zero(appels_fabriques):
    e = borne_analyse.estimer("", [{"lot_id": "lot1", "pass2_commun": None, "pass2_text": ""}], False)
    assert e.appels_reels == 0 and e.unites == 1 and not e.depasse_plafond_dur


def test_unites_pour_un_sous_ensemble_sans_relire_les_textes(appels_fabriques, monkeypatch):
    e = borne_analyse.estimer(_texte(4), _specs(10), passe1_deja_lue=False)

    def interdit(_):
        raise AssertionError("les textes ne doivent pas être relus")
    monkeypatch.setattr(dce_analyzer, "_build_call_texts", interdit)
    assert borne_analyse.unites_pour(e, [f"lot{i}" for i in range(1, 11)]) == 6
    assert borne_analyse.unites_pour(e, ["lot1", "lot2", "lot3"]) == 2
    assert borne_analyse.unites_pour(e, ["lot1"]) == 1
    assert borne_analyse.unites_pour(e, []) == 0
    assert borne_analyse.unites_pour(e, ["lot1", "inconnu"]) == 1   # un lot inconnu est ignoré


# ── Plafond dur et réglages ───────────────────────────────────────────────────────────────────

def test_plafond_dur_defaut_300(appels_fabriques):
    assert not borne_analyse.estimer(_texte(4), _specs(10), False).depasse_plafond_dur       # 194
    assert borne_analyse.estimer(_texte(4), _specs(16), False).depasse_plafond_dur           # 4 + 16*19 = 308


def test_plafond_dur_reglable_et_coupe_par_zero(appels_fabriques, monkeypatch):
    monkeypatch.setenv("ANALYSE_APPELS_MAX_PAR_LANCEMENT", "100")
    assert borne_analyse.estimer(_texte(4), _specs(10), False).depasse_plafond_dur
    monkeypatch.setenv("ANALYSE_APPELS_MAX_PAR_LANCEMENT", "194")
    assert not borne_analyse.estimer(_texte(4), _specs(10), False).depasse_plafond_dur      # égal : pas dépassé
    monkeypatch.setenv("ANALYSE_APPELS_MAX_PAR_LANCEMENT", "0")
    assert not borne_analyse.estimer(_texte(4), _specs(40), False).depasse_plafond_dur


def test_tranches_par_unite_reglable(appels_fabriques, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "10")
    e = borne_analyse.estimer(_texte(4), _specs(1), False)       # 23 appels
    assert e.unites == 3
    assert borne_analyse.unites_pour(e, ["lot1"]) == 3


def test_coefficient_borne_entre_0_et_1(appels_fabriques, monkeypatch):
    monkeypatch.setenv("ANALYSE_COEF_RELECTURE", "5")
    haut = borne_analyse.estimer(_texte(4), _specs(10), False)
    assert haut.appels_ponderes == pytest.approx(194)            # borné à 1 : tous les appels comptent
    monkeypatch.setenv("ANALYSE_COEF_RELECTURE", "-2")
    bas = borne_analyse.estimer(_texte(4), _specs(10), False)
    assert bas.appels_ponderes == pytest.approx(59)              # négatif : borné à 0
    monkeypatch.setenv("ANALYSE_COEF_RELECTURE", "abc")
    assert borne_analyse.estimer(_texte(4), _specs(10), False).appels_ponderes == pytest.approx(160.25)


def test_reglages_illisibles_gardent_le_defaut(appels_fabriques, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "zéro")
    monkeypatch.setenv("ANALYSE_APPELS_MAX_PAR_LANCEMENT", "")
    e = borne_analyse.estimer(_texte(4), _specs(10), False)
    assert e.unites == 6 and not e.depasse_plafond_dur
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "0")        # 0 tranche par unité n'a pas de sens : défaut
    assert borne_analyse.estimer(_texte(4), _specs(10), False).unites == 6


# ── 2. Égalité avec le nombre réel d'appels du faux client ────────────────────────────────────

def _estimer_route(client, pid, corps=None):
    return client.post(f"/api/projects/{pid}/analyze/estimation", json=corps)


def test_appels_estimes_egaux_aux_appels_reels_deux_lots(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-reel")
    est = _estimer_route(client, "p-reel", {"lots": ["lot1", "lot2"]})
    assert est.status_code == 200, est.text

    r = client.post("/api/projects/p-reel/analyze", json={"lots": ["lot1", "lot2"]})
    assert r.status_code in (200, 202), r.text
    _attendre()
    assert len(client_simule.appels) == 9
    assert est.json()["appels"] == len(client_simule.appels)
    assert [l["appels"] for l in est.json()["lots"]] == [3, 3]


def test_appels_estimes_egaux_aux_appels_reels_passe1_deja_en_base(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-deux")
    db_session.add(ComplianceItem(project_id="p-deux", exigence_text="exigence commune", lot="_commun"))
    projet = db_session.get(Project, "p-deux")
    projet.lectures = photo(projet, projet.documents, [])
    db_session.commit()
    est = _estimer_route(client, "p-deux", {"lots": ["lot1", "lot2"]})
    assert est.status_code == 200, est.text

    r = client.post("/api/projects/p-deux/analyze", json={"lots": ["lot1", "lot2"]})
    assert r.status_code in (200, 202), r.text
    _attendre()
    assert len(client_simule.appels) == 6            # la passe 1 (3 appels) n'est pas relue
    assert est.json()["appels"] == 6


def test_reponse_de_la_route(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-rep")
    r = _estimer_route(client, "p-rep", {"lots": ["lot1", "lot2"]})
    assert r.status_code == 200
    corps = r.json()
    assert set(corps) == {"lots", "appels", "unites", "solde", "limite", "offre", "confirmation_requise",
                          "suffisant", "depasse_plafond_dur"}
    assert corps["lots"] == [{"lot_id": "lot1", "appels": 3}, {"lot_id": "lot2", "appels": 3}]
    assert corps["unites"] == 1 and corps["confirmation_requise"] is False
    assert corps["offre"] == "pro" and corps["limite"] == 30 and corps["solde"] == 30
    assert corps["suffisant"] is True and corps["depasse_plafond_dur"] is False
    assert "rc.pdf" not in r.text and "Règlement" not in r.text


def test_confirmation_requise_et_solde_insuffisant(client, db_session, test_org, client_simule, monkeypatch):
    _projet(db_session, test_org.id, "p-conf")
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")        # 9 appels / 4 -> 3 unités
    for i in range(29):
        db_session.add(QuotaConsumption(organization_id=test_org.id, kind="analysis", project_id="p-conf",
                                        lot=f"l{i}"))
    db_session.commit()
    corps = _estimer_route(client, "p-conf", {"lots": ["lot1", "lot2"]}).json()
    assert corps["unites"] == 3 and corps["confirmation_requise"] is True
    assert corps["solde"] == 1 and corps["suffisant"] is False


# ── 3. La route n'écrit rien ──────────────────────────────────────────────────────────────────

def test_l_estimation_n_ecrit_rien_et_n_appelle_pas_le_modele(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-muet")
    db_session.expire_all()
    avant = (db_session.query(QuotaConsumption).count(), db_session.query(CoutIA).count(),
             db_session.get(Project, "p-muet").processing_status)
    for _ in range(3):
        assert _estimer_route(client, "p-muet", {"lots": ["lot1", "lot2"]}).status_code == 200
    assert _estimer_route(client, "p-muet").status_code == 200       # corps absent : le lot sélectionné
    db_session.expire_all()
    apres = (db_session.query(QuotaConsumption).count(), db_session.query(CoutIA).count(),
             db_session.get(Project, "p-muet").processing_status)
    assert apres == avant
    assert client_simule.appels == []


def test_l_estimation_ne_compte_pas_dans_le_plafond_de_lancements(client, db_session, test_org, client_simule):
    from services import plafonds_ia
    _projet(db_session, test_org.id, "p-plaf")
    appels = []
    original = plafonds_ia.compter_lancement
    plafonds_ia.compter_lancement = lambda *a, **kw: appels.append(a) or original(*a, **kw)
    try:
        assert _estimer_route(client, "p-plaf", {"lots": ["lot1"]}).status_code == 200
    finally:
        plafonds_ia.compter_lancement = original
    assert appels == []


# ── 4. Mêmes refus que le lancement ───────────────────────────────────────────────────────────

def test_projet_d_une_autre_organisation_404(client, db_session, test_org, client_simule):
    from models.organization import Organization
    db_session.add(Organization(id="org-autre", name="Autre"))
    db_session.commit()
    _projet(db_session, "org-autre", "p-autre")
    assert _estimer_route(client, "p-autre", {"lots": ["lot1"]}).status_code == 404
    assert client.post("/api/projects/p-autre/analyze", json={"lots": ["lot1"]}).status_code == 404


def test_projet_inexistant_404(client, client_simule):
    assert _estimer_route(client, "p-nulle-part").status_code == 404


def test_lot_inconnu_422_meme_message_que_le_lancement(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-inconnu")
    est = _estimer_route(client, "p-inconnu", {"lots": ["lot99"]})
    reel = client.post("/api/projects/p-inconnu/analyze", json={"lots": ["lot99"]})
    assert est.status_code == 422 and reel.status_code == 422
    assert est.json()["detail"] == reel.json()["detail"]


def test_aucun_document_400_meme_message_que_le_lancement(client, db_session, test_org, client_simule):
    db_session.add(Project(id="p-vide", organization_id=test_org.id, name="X", deadline=date.today()))
    db_session.commit()
    est = _estimer_route(client, "p-vide")
    reel = client.post("/api/projects/p-vide/analyze")
    assert est.status_code == 400 and reel.status_code == 400
    assert est.json()["detail"] == reel.json()["detail"]


def test_corps_invalide_422(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-corps")
    assert _estimer_route(client, "p-corps", {"lots": "lot1"}).status_code == 422
    assert _estimer_route(client, "p-corps", {"lots": ["lot1", "lot1"]}).status_code == 422


def test_la_route_d_estimation_n_est_pas_une_route_d_ia():
    """Aucun appel au modèle : pas de `exiger_budget_ia`, la liste fermée de test_budget_ia_s01 reste inchangée."""
    from services import budget_ia
    from tests.test_budget_ia_s01 import _routes
    trouvees = [c for c in _routes() if c.path.endswith("/analyze/estimation")]
    assert len(trouvees) == 1
    dependant = getattr(trouvees[0], "dependant", None) or getattr(trouvees[0].route, "dependant", None)
    assert not any(d.call is budget_ia.exiger_budget_ia for d in dependant.dependencies)
