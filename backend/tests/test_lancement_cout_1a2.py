"""Tranche 1a-2 — le lancement d'une analyse décompte le coût calculé (`services/borne_analyse.py`), confirmé par le
client (`cout_confirme`) et recalculé par le serveur.

Prouvé ici :
1. devis : `cout_confirme` faux, ou absent au-delà d'une unité → 412, rien de décompté, statut inchangé, aucun appel ;
   absent à une unité → lancé ; juste → lancé, exactement `unites` lignes décomptées, `unites` dans la réponse ;
2. solde : offre payante insuffisante → 402 qui dit ce qui manque ; offre gratuite : un seul lot, une seule unité ;
3. plafond dur → 422, rien de décompté ; `ANALYSE_APPELS_MAX_PAR_LANCEMENT=0` le coupe ;
4. remboursement : tout échoue → tout rendu ; 10 lots / 6 unités / 1 lot en panne → 1 unité rendue ; échec de
   finalisation → seuls les lots non livrés rendus, selon la formule ; réconciliation au démarrage : tout rendu ;
5. concurrence : le recontrôle sous le verrou de l'organisation refuse ; deux lancements simultanés ne dépassent jamais
   le quota ;
6. la route d'estimation et le lancement donnent le même nombre d'unités ; l'estimation est calculée hors de la boucle
   d'événements, et une pièce commune à N lots n'est découpée qu'une fois.
Aucun appel réel (faux client du SDK, tests/test_couts_ia_c03_client_simule.py)."""
import asyncio
import json
import threading
from datetime import date

import pytest

from models.organization import Organization
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import borne_analyse, quota
from services.ai import dce_analyzer
from services.pieces_lues import photo
from tests.test_couts_ia_c03_client_simule import FauxClient, _attendre, _projet, client_simule  # noqa: F401

DEUX_LOTS = ["lot1", "lot2"]
MSG_PLAFOND_DUR = ("Ce dossier est trop volumineux pour une seule analyse. Analysez-le lot par lot, "
                   "ou retirez les pièces en double.")


@pytest.fixture(autouse=True)
def _reglages_par_defaut(monkeypatch):
    for nom in ("ANALYSE_TRANCHES_PAR_UNITE", "ANALYSE_COEF_RELECTURE", "ANALYSE_APPELS_MAX_PAR_LANCEMENT",
                "ESSAI_EXIGE_SIRET"):
        monkeypatch.delenv(nom, raising=False)


def _lancer(client, pid, lots=None, cout=None):
    corps = {}
    if lots is not None:
        corps["lots"] = lots
    if cout is not None:
        corps["cout_confirme"] = cout
    return client.post(f"/api/projects/{pid}/analyze", json=corps or None)


def _lignes(db, org_id, pid=None):
    db.expire_all()
    q = db.query(QuotaConsumption).filter(QuotaConsumption.organization_id == org_id,
                                          QuotaConsumption.kind == "analysis")
    if pid is not None:
        q = q.filter(QuotaConsumption.project_id == pid)
    return q.all()


def _deja_consomme(db, org_id, n):
    for i in range(n):
        db.add(QuotaConsumption(organization_id=org_id, kind="analysis", project_id="p-ancien", lot=f"l{i}"))
    db.commit()


def _offre(db, org_id, plan):
    org = db.get(Organization, org_id)
    org.plan = plan
    org.siret_verified = True      # l'AO offert exige un SIRET vérifié (audit 2a, allumé par défaut)
    db.commit()


def _statut(db, pid):
    db.expire_all()
    return db.get(Project, pid).processing_status


# Projet à deux lots du faux client : passe 1 = 3 appels, chaque lot = 3 appels (9 en tout, 6 pour un lot seul).
# ANALYSE_TRANCHES_PAR_UNITE=4 : deux lots → 3 unités, un lot → 2 ; =5 : deux lots → 2 unités, un lot → 2.


# ── 1. Devis ──────────────────────────────────────────────────────────────────────────────────

def test_cout_confirme_faux_412_rien_ne_bouge(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-faux")
    r = _lancer(client, "p-faux", DEUX_LOTS, cout=2)
    assert r.status_code == 412, r.text
    assert r.json()["detail"] == ("Le dossier a changé depuis le devis : ce lancement compte maintenant "
                                  "pour 3 analyses.")
    assert _lignes(db_session, test_org.id) == []
    assert _statut(db_session, "p-faux") is None
    assert client_simule.appels == []


def test_cout_confirme_superieur_aussi_refuse(client, db_session, test_org, client_simule):
    """Le serveur ne fait jamais confiance au chiffre du client, même s'il propose de payer plus."""
    _projet(db_session, test_org.id, "p-plus")
    r = _lancer(client, "p-plus", DEUX_LOTS, cout=4)
    assert r.status_code == 412, r.text
    assert r.json()["detail"] == ("Le dossier a changé depuis le devis : ce lancement compte maintenant "
                                  "pour 1 analyse.")
    assert _lignes(db_session, test_org.id) == []


def test_cout_absent_au_dela_d_une_unite_412(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-absent")
    r = _lancer(client, "p-absent", DEUX_LOTS)
    assert r.status_code == 412, r.text
    assert r.json()["detail"] == "Ce lancement compte pour 3 analyses : confirmez-le avant de lancer."
    assert _lignes(db_session, test_org.id) == []
    assert _statut(db_session, "p-absent") is None
    assert client_simule.appels == []


def test_cout_absent_a_une_unite_lance(client, db_session, test_org, client_simule):
    """Compatibilité avec la relance existante : une seule unité, aucune confirmation demandée."""
    _projet(db_session, test_org.id, "p-une")
    r = _lancer(client, "p-une", DEUX_LOTS)
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == 1
    _attendre()
    lignes = _lignes(db_session, test_org.id)
    assert len(lignes) == 1
    assert lignes[0].project_id == "p-une" and lignes[0].lot is None     # plusieurs lots : l'unité est au lancement


def test_cout_juste_lance_et_decompte_les_unites(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-juste")
    r = _lancer(client, "p-juste", DEUX_LOTS, cout=3)
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == 3 and r.json()["lots"] == DEUX_LOTS
    _attendre()
    assert len(client_simule.appels) == 9
    lignes = _lignes(db_session, test_org.id)
    assert len(lignes) == 3                                   # aucune exigence rendue : l'IA a tourné, c'est dû
    assert {l.project_id for l in lignes} == {"p-juste"} and {l.lot for l in lignes} == {None}


def test_un_seul_lot_la_colonne_lot_garde_le_lot(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-seul")
    r = _lancer(client, "p-seul", ["lot1"], cout=2)
    assert r.status_code == 200, r.text
    _attendre()
    assert [l.lot for l in _lignes(db_session, test_org.id)] == ["lot1", "lot1"]


def test_cout_confirme_valide(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-corps")
    for corps in ({"cout_confirme": 0}, {"cout_confirme": -1}, {"cout_confirme": "trois"},
                  {"cout_confirme": 1, "autre": 1}):
        assert client.post("/api/projects/p-corps/analyze", json=corps).status_code == 422, corps
    assert _lignes(db_session, test_org.id) == []


# ── 2. Solde ──────────────────────────────────────────────────────────────────────────────────

def test_solde_payant_insuffisant_402_dit_ce_qui_manque(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _deja_consomme(db_session, test_org.id, 28)
    _projet(db_session, test_org.id, "p-solde")
    r = _lancer(client, "p-solde", DEUX_LOTS, cout=3)
    assert r.status_code == 402, r.text
    detail = r.json()["detail"]
    assert detail.startswith("Ce lancement compte pour 3 analyses, il vous en reste 2 ce mois : il en manque 1. ")
    assert "Business" in detail and "renouvellement" in detail       # suite_quota_atteint (Pro)
    assert "(s)" not in detail
    assert len(_lignes(db_session, test_org.id)) == 28
    assert _statut(db_session, "p-solde") is None
    assert client_simule.appels == []


def test_solde_insuffisant_passe_avant_le_devis(client, db_session, test_org, client_simule, monkeypatch):
    """Sans confirmation et sans solde : la grille des offres (402), pas un devis à confirmer (412)."""
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "5")
    _deja_consomme(db_session, test_org.id, 29)
    _projet(db_session, test_org.id, "p-ordre")
    r = _lancer(client, "p-ordre", DEUX_LOTS)
    assert r.status_code == 402, r.text
    assert r.json()["detail"].startswith(
        "Ce lancement compte pour 2 analyses, il vous en reste 1 ce mois : il en manque 1. ")


def test_offre_gratuite_deux_lots_402_un_seul_lot(client, db_session, test_org, client_simule):
    _offre(db_session, test_org.id, "free")
    _projet(db_session, test_org.id, "p-free2")
    r = _lancer(client, "p-free2", DEUX_LOTS)       # 9 appels : une seule unité, mais deux lots
    assert r.status_code == 402, r.text
    assert r.json()["detail"] == ("Votre AO offert couvre 1 analyse, soit un seul lot. Ce lancement en compte 2. "
                                  "Analysez un seul lot, ou choisissez une offre.")
    assert _lignes(db_session, test_org.id) == []
    assert client_simule.appels == []


def test_offre_gratuite_un_lot_a_deux_unites_402_pieces_en_double(client, db_session, test_org, client_simule,
                                                                   monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _offre(db_session, test_org.id, "free")
    _projet(db_session, test_org.id, "p-free-gros")
    r = _lancer(client, "p-free-gros", ["lot1"], cout=2)
    assert r.status_code == 402, r.text
    assert r.json()["detail"] == ("Votre AO offert couvre 1 analyse, soit un seul lot. Ce dossier en compte 2. "
                                  "Retirez les pièces en double, ou choisissez une offre.")
    assert _lignes(db_session, test_org.id) == []


def test_offre_gratuite_un_lot_a_une_unite_lance(client, db_session, test_org, client_simule):
    _offre(db_session, test_org.id, "free")
    _projet(db_session, test_org.id, "p-free1")
    r = _lancer(client, "p-free1", ["lot1"])
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == 1
    _attendre()
    assert [l.lot for l in _lignes(db_session, test_org.id)] == ["lot1"]


def test_offre_gratuite_essai_deja_utilise_garde_le_message_existant(client, db_session, test_org, client_simule):
    _offre(db_session, test_org.id, "free")
    _deja_consomme(db_session, test_org.id, 1)
    _projet(db_session, test_org.id, "p-free-use")
    r = _lancer(client, "p-free-use", DEUX_LOTS)
    assert r.status_code == 402, r.text
    assert r.json()["detail"].startswith("Votre AO d'essai gratuit est utilisé. ")


# ── 3. Plafond dur ────────────────────────────────────────────────────────────────────────────

def test_plafond_dur_422_rien_de_decompte(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_APPELS_MAX_PAR_LANCEMENT", "8")        # 9 appels > 8
    _projet(db_session, test_org.id, "p-plafond")
    r = _lancer(client, "p-plafond", DEUX_LOTS, cout=1)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == MSG_PLAFOND_DUR
    assert _lignes(db_session, test_org.id) == []
    assert _statut(db_session, "p-plafond") is None
    assert client_simule.appels == []


def test_plafond_dur_coupe_par_zero(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_APPELS_MAX_PAR_LANCEMENT", "0")
    _projet(db_session, test_org.id, "p-sans-plafond")
    r = _lancer(client, "p-sans-plafond", DEUX_LOTS, cout=1)
    assert r.status_code == 200, r.text
    _attendre()


# ── 4. Remboursement ──────────────────────────────────────────────────────────────────────────

def test_echec_complet_toutes_les_unites_rendues(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")

    def panne(**params):
        raise RuntimeError("panne simulée")
    client_simule.messages.stream = panne
    _projet(db_session, test_org.id, "p-panne")
    r = _lancer(client, "p-panne", DEUX_LOTS, cout=3)
    assert r.status_code == 200, r.text
    _attendre()
    assert _lignes(db_session, test_org.id) == []
    assert _statut(db_session, "p-panne") == "error"


def _projet_dix_lots(db, org_id, pid):
    """Passe 1 = 4 appels, pièces communes = 15 appels par lot, pièces propres = 4 appels par lot (marques lues par le
    faux découpage `_dix_lots`)."""
    db.add(Project(id=pid, organization_id=org_id, name="X", deadline=date.today(),
                   lots_detectes=[{"id": f"lot{n}", "nom": f"Lot {n:02d}"} for n in range(1, 11)]))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="rc.pdf",
                           extracted_text="Règlement inventé MARQUE-PASSE1. " * 20))
    db.add(ProjectDocument(project_id=pid, type="cctp", file_url="x", file_name="cctp generalites.pdf",
                           extracted_text="Généralités inventées MARQUE-COMMUNE. " * 20, related_lots=["all"]))
    for n in range(1, 11):
        db.add(ProjectDocument(project_id=pid, type="cctp", file_url="x", file_name=f"cctp lot {n:02d}.pdf",
                               extracted_text=f"CCTP inventé MARQUE-PROPRE-{n:02d}. " * 20, related_lots=[str(n)]))
    db.commit()


@pytest.fixture
def dix_lots(monkeypatch, client_simule):
    def decoupe(texte):
        k = 4 if "MARQUE-PASSE1" in texte else 15 if "MARQUE-COMMUNE" in texte else 4
        return [f"{texte} [{i}]" for i in range(k)]
    monkeypatch.setattr(dce_analyzer, "_build_call_texts", decoupe)
    return client_simule


def test_exemple_impose_dix_lots_un_en_panne_une_unite_rendue(client, db_session, test_org, dix_lots):
    lots = [f"lot{n}" for n in range(1, 11)]
    _projet_dix_lots(db_session, test_org.id, "p-dix")
    est = client.post("/api/projects/p-dix/analyze/estimation", json={"lots": lots}).json()
    assert est["appels"] == 194 and est["unites"] == 6

    reel = dix_lots._stream

    def panne_lot7(**params):
        if "MARQUE-PROPRE-07" in json.dumps(params, ensure_ascii=False):
            raise RuntimeError("panne simulée sur le lot 7")
        return reel(**params)
    dix_lots.messages.stream = panne_lot7

    r = _lancer(client, "p-dix", lots, cout=6)
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == 6
    _attendre()
    # Les 9 lots livrés valent 5 unités (4 + 15 + 0,75 × 8 × 15 + 9 × 4 = 145 appels pondérés) : 1 rendue, 5 restent.
    assert len(_lignes(db_session, test_org.id)) == 5


def test_registre_rend_la_difference_de_facon_idempotente(db_session, test_org, monkeypatch):
    """Même exemple au niveau du registre du run : rendre deux fois pour les mêmes lots ne rend qu'une fois."""
    from routers import analysis
    monkeypatch.setattr(borne_analyse, "_appels", lambda t: int(t.split(":")[1]) if t else 0)
    specs = [{"lot_id": f"lot{n}", "pass2_commun": "appels:15", "pass2_text": "appels:4"} for n in range(1, 11)]
    estimation = borne_analyse.estimer("appels:4", specs, passe1_deja_lue=False)
    rows = quota.consume_n(db_session, test_org, "analysis", estimation.unites, project_id="p-reg")
    db_session.commit()
    registre = analysis.UnitesDuRun([r.id for r in rows], estimation)
    assert len(registre.ids) == 6

    tous = [s["lot_id"] for s in specs]
    sans_lot7 = [l for l in tous if l != "lot7"]
    analysis._rendre_unites(db_session, registre, sans_lot7)
    assert len(_lignes(db_session, test_org.id)) == 5 and len(registre.ids) == 5
    analysis._rendre_unites(db_session, registre, sans_lot7)          # idempotent
    assert len(_lignes(db_session, test_org.id)) == 5
    analysis._rendre_unites(db_session, registre, ["lot1", "lot2", "lot3"])   # 2 unités encore dues
    assert len(_lignes(db_session, test_org.id)) == 2
    analysis._rendre_unites(db_session, registre, [])                 # tout échoue : tout rendu
    assert _lignes(db_session, test_org.id) == [] and registre.ids == []


def test_registre_ne_rend_jamais_l_unite_d_un_autre_run(db_session, test_org, monkeypatch):
    from routers import analysis
    monkeypatch.setattr(borne_analyse, "_appels", lambda t: int(t.split(":")[1]) if t else 0)
    ancienne = quota.consume(db_session, test_org, "analysis", project_id="p-r6", lot="lot1")
    db_session.commit()
    ancienne_id = ancienne.id
    estimation = borne_analyse.estimer("appels:40", [{"lot_id": "lot1", "pass2_text": "appels:30"}], False)
    rows = quota.consume_n(db_session, test_org, "analysis", estimation.unites, project_id="p-r6", lot="lot1")
    db_session.commit()
    registre = analysis.UnitesDuRun([r.id for r in rows], estimation)
    analysis._rendre_unites(db_session, registre, [])
    assert [l.id for l in _lignes(db_session, test_org.id)] == [ancienne_id]


def test_echec_de_finalisation_seuls_les_non_livres_rendus(client, db_session, test_org, client_simule,
                                                           monkeypatch):
    """3 unités pour deux lots ; le lot 2 ne s'enregistre pas : le lot 1 livré vaut 2 unités, 1 seule est rendue."""
    from routers import analysis
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    vrai = analysis._persist_scope

    def persist(db, project_id, requirements, lot, also_null=False):
        if lot == "lot2":
            raise RuntimeError("base indisponible (simulée)")
        return vrai(db, project_id, requirements, lot, also_null)
    monkeypatch.setattr(analysis, "_persist_scope", persist)
    _projet(db_session, test_org.id, "p-final")
    r = _lancer(client, "p-final", DEUX_LOTS, cout=3)
    assert r.status_code == 200, r.text
    _attendre()
    assert len(_lignes(db_session, test_org.id)) == 2
    assert _statut(db_session, "p-final") == "error"


def test_reconciliation_rend_toutes_les_unites_du_run_orphelin(client, db_session, test_org, client_simule,
                                                               monkeypatch):
    """Le processus meurt avant le fil du run : la trace porte les 3 ids, la réconciliation au démarrage les rend."""
    from routers import analysis
    from services.run_reconciliation import reconcile_orphan_runs

    monkeypatch.setattr(analysis, "_run_analysis_job", lambda *a, **kw: None)   # le fil meurt sans rien faire
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-orphelin")
    r = _lancer(client, "p-orphelin", DEUX_LOTS, cout=3)
    assert r.status_code == 200, r.text
    db_session.expire_all()
    projet = db_session.get(Project, "p-orphelin")
    assert projet.processing_status == "analyzing"
    trace = json.loads(projet.active_run_consumptions)
    assert sorted(trace) == sorted(l.id for l in _lignes(db_session, test_org.id)) and len(trace) == 3

    assert reconcile_orphan_runs(db_session) == 1
    assert _lignes(db_session, test_org.id) == []
    assert _statut(db_session, "p-orphelin") == "error"


# ── 5. Concurrence ────────────────────────────────────────────────────────────────────────────

def test_recontrole_sous_le_verrou_refuse(client, db_session, test_org, client_simule, monkeypatch):
    """Un autre lancement de l'organisation décompte entre le premier contrôle et la prise du verrou : le recontrôle,
    dans la même transaction, refuse ; rien n'est décompté, le créneau est rendu."""
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "5")
    _deja_consomme(db_session, test_org.id, 28)
    vrai_verrou = quota.advisory_org_lock

    def verrou_apres_un_concurrent(db, org_id):
        vrai_verrou(db, org_id)
        # Ce que le concurrent a validé juste avant que ce lancement obtienne le verrou (même session : SQLite tient
        # déjà le verrou d'écriture de ce lancement depuis la prise du créneau).
        db.add(QuotaConsumption(id="concurrent", organization_id=org_id, kind="analysis", project_id="p-concurrent"))
        db.flush()
    monkeypatch.setattr(quota, "advisory_org_lock", verrou_apres_un_concurrent)
    _projet(db_session, test_org.id, "p-course")
    r = _lancer(client, "p-course", DEUX_LOTS, cout=2)
    assert r.status_code == 402, r.text
    assert "il vous en reste 1 ce mois : il en manque 1" in r.json()["detail"]
    assert _lignes(db_session, test_org.id, "p-course") == []
    assert _statut(db_session, "p-course") is None
    assert client_simule.appels == []


def test_deux_lancements_simultanes_ne_depassent_pas_le_quota(client, db_session, test_org, test_user, client_simule,
                                                               monkeypatch):
    """Pro à 27/30, deux projets de la même organisation lancent 2 unités chacun en même temps : un seul passe."""
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "5")
    _deja_consomme(db_session, test_org.id, 27)
    _projet(db_session, test_org.id, "p-a")
    _projet(db_session, test_org.id, "p-b")
    # L'utilisateur simulé (conftest) est partagé par les deux requêtes : chargé ici, aucun des deux fils ne le relit
    # dans la session du test (SQLAlchemy refuse deux lectures simultanées sur une même session).
    db_session.refresh(test_user)
    depart = threading.Barrier(2)
    codes = {}

    def lancer(pid):
        depart.wait(10)
        codes[pid] = _lancer(client, pid, DEUX_LOTS, cout=2).status_code
    fils = [threading.Thread(target=lancer, args=(pid,)) for pid in ("p-a", "p-b")]
    for f in fils:
        f.start()
    for f in fils:
        f.join(60)
    _attendre()
    assert sorted(codes.values()) == [200, 402], codes
    assert len(_lignes(db_session, test_org.id)) == 29


# ── 6. Estimation = lancement ; hors de la boucle d'événements ; découpage mémorisé ─────────

def test_estimation_et_lancement_meme_nombre_d_unites(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-egal")
    est = client.post("/api/projects/p-egal/analyze/estimation", json={"lots": DEUX_LOTS}).json()
    r = _lancer(client, "p-egal", DEUX_LOTS, cout=est["unites"])
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == est["unites"] == 3
    _attendre()
    assert len(_lignes(db_session, test_org.id)) == 3


def test_estimation_et_lancement_egaux_passe1_deja_en_base(client, db_session, test_org, client_simule,
                                                           monkeypatch):
    from models.compliance_item import ComplianceItem
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "4")
    _projet(db_session, test_org.id, "p-egal2")
    db_session.add(ComplianceItem(project_id="p-egal2", exigence_text="exigence commune", lot="_commun"))
    projet = db_session.get(Project, "p-egal2")
    projet.lectures = photo(projet, projet.documents, [])
    db_session.commit()
    est = client.post("/api/projects/p-egal2/analyze/estimation", json={"lots": DEUX_LOTS}).json()
    assert est["unites"] == 2                                  # 6 appels / 4 : la passe 1 n'est pas relue
    r = _lancer(client, "p-egal2", DEUX_LOTS, cout=2)
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == 2


def test_estimer_tourne_hors_de_la_boucle_d_evenements(client, db_session, test_org, client_simule, monkeypatch):
    vrai = borne_analyse.estimer
    boucles = []

    def espion(*a, **kw):
        try:
            asyncio.get_running_loop()
            boucles.append("dans la boucle")
        except RuntimeError:
            boucles.append("hors de la boucle")
        return vrai(*a, **kw)
    monkeypatch.setattr(borne_analyse, "estimer", espion)
    _projet(db_session, test_org.id, "p-fil")
    assert client.post("/api/projects/p-fil/analyze/estimation", json={"lots": DEUX_LOTS}).status_code == 200
    assert _lancer(client, "p-fil", DEUX_LOTS).status_code == 200
    _attendre()
    assert boucles == ["hors de la boucle", "hors de la boucle"]


def test_une_piece_commune_a_n_lots_n_est_decoupee_qu_une_fois(monkeypatch):
    vus = []

    def decoupe(texte):
        vus.append(texte)
        return ["x"] * 3
    monkeypatch.setattr(dce_analyzer, "_build_call_texts", decoupe)
    specs = [{"lot_id": f"lot{n}", "pass2_commun": "Généralités communes", "pass2_text": f"CCTP du lot {n}"}
             for n in range(1, 11)]
    e = borne_analyse.estimer("Règlement", specs, passe1_deja_lue=False)
    assert vus.count("Généralités communes") == 1
    assert len(vus) == 12                                       # passe 1 + commune + 10 pièces propres
    assert e.appels_reels == 3 + 10 * (3 + 3)
    assert borne_analyse.estimer("Règlement", specs, False).appels_reels == e.appels_reels   # aucun cache global
    assert vus.count("Généralités communes") == 2
