"""Tranche 1c — une analyse s'arrête d'elle-même quand son coût réel dépasse son plafond, et chaque lancement laisse une
ligne de calibrage.

Plafond du run = `ANALYSE_COUT_MAX_EUR` (8 € par défaut ; 0 coupe la garde) × unités décomptées AU LANCEMENT. La garde
(`services/garde_cout.py`) lit le coût cumulé de la collecte des jetons du run ; `dce_analyzer._sync_call` la vérifie
AVANT chaque appel au modèle (chaque tranche, chaque tentative), hors de sa boucle de réessai.

Prouvé ici :
1. arrêt pendant la passe 1, puis pendant la phase des lots (un lot déjà fini n'est pas livré) : strictement moins
   d'appels que prévu, dossier en erreur avec la phrase exacte, toutes les unités rendues, trace du run vidée, coût
   dépensé inscrit dans `couts_ia`, plus aucune réservation, aucun lot rangé comme analysé ;
2. l'exception dédiée n'est ni réessayée ni transformée (au niveau de `_sync_call` et de `_run_pass_chunked`) ;
3. usage normal : mêmes appels, analyse livrée ; `ANALYSE_COUT_MAX_EUR=0` coupe la garde ; plafond = 8 € × unités ;
4. hors analyse (aucun plafond posé), la vérification ne fait rien ;
5. ligne de calibrage : format exact, au journal pour une réussite, un échec technique, un arrêt de coût et un
   lancement partiel ; ni nom de fichier ni texte des pièces.
Aucun appel réel (faux client du SDK de tests/test_couts_ia_c03_client_simule.py, usage réglable)."""
import itertools
import json
import logging
import re
import threading
from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import pytest
from services.ai import modeles

from models.compliance_item import ComplianceItem
from models.depot_entreprise import CoutIA
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import borne_analyse, couts_ia, garde_cout, jetons
from services.ai import appels, dce_analyzer
from tests.test_couts_ia_c03_client_simule import FauxClient, _attendre, _projet, client_simule  # noqa: F401

DEUX_LOTS = ["lot1", "lot2"]
MSG_ARRET = ("L'analyse a été arrêtée, ce dossier dépasse ce qu'une analyse peut lire. "
             "Elle ne vous est pas décomptée.")


def _jetons_pour(euros: float) -> int:
    """Les jetons de sortie qui coûtent `euros` au modèle d'analyse, quel que soit son tarif (COUT_USD_EUR=1)."""
    return round(euros * 1_000_000 / modeles.tarif(modeles.modele_pour("MODELE_ANALYSE_FIN")).sortie)


SORTIE_PETITE = _jetons_pour(0.03)
SORTIE_1_5 = _jetons_pour(1.5)
SORTIE_3 = _jetons_pour(3)
SORTIE_9 = _jetons_pour(9)
SORTIE_10_5 = _jetons_pour(10.5)
SORTIE_0_75 = _jetons_pour(0.75)
_NUMEROS = itertools.count(1)


@pytest.fixture(autouse=True)
def _reglages_par_defaut(monkeypatch):
    for nom in ("ANALYSE_TRANCHES_PAR_UNITE", "ANALYSE_COEF_RELECTURE", "ANALYSE_APPELS_MAX_PAR_LANCEMENT",
                "ANALYSE_COUT_MAX_EUR", "BUDGET_IA_COUT_APPEL_ANALYSE_EUR", "BUDGET_IA_FORFAIT_ANALYSE_EUR",
                "BUDGET_IA_JOUR_EUR"):
        monkeypatch.delenv(nom, raising=False)
    monkeypatch.setenv("COUT_USD_EUR", "1")
    # Les deux passes au même tarif : `_jetons_pour` donne alors le coût de n'importe quel appel.
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", modeles.modele_pour("MODELE_ANALYSE_FIN"))


class _FluxTarife:
    """Un flux du SDK : une exigence inventée (numérotée, jamais dédupliquée) et un usage réglé par l'appel."""

    def __init__(self, sortie: int):
        exigence = {"exigence": f"Exigence inventée numéro {next(_NUMEROS)} pour le test.", "category": "technique",
                    "priority": "obligatoire"}
        self.text_stream = iter([json.dumps({"requirements": [exigence], "criteres_jugement": [],
                                             "infos_marche": {}})])
        self._usage = SimpleNamespace(input_tokens=0, output_tokens=sortie, cache_read_input_tokens=0,
                                      cache_creation_input_tokens=0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return SimpleNamespace(stop_reason="end_turn", usage=self._usage)


def _tarifer(faux: FauxClient, sortie_de, avant=None):
    """Le faux client rend, pour chaque appel, l'usage `sortie_de(paramètres en JSON)` ; `avant` s'exécute avant."""
    def stream(**params):
        texte = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
        with faux._garde:
            faux.appels.append(texte)
        if avant is not None:
            avant(texte)
        return _FluxTarife(sortie_de(texte))
    faux.messages.stream = stream


def _lancer(client, pid, lots=DEUX_LOTS, cout=None):
    corps = {"lots": lots}
    if cout is not None:
        corps["cout_confirme"] = cout
    return client.post(f"/api/projects/{pid}/analyze", json=corps)


def _appels_prevus(client, pid, lots=DEUX_LOTS):
    return client.post(f"/api/projects/{pid}/analyze/estimation", json={"lots": lots}).json()["appels"]


def _verifier_arret(db, org_id, pid, cout_eur):
    """Tout ce qu'un arrêt de coût laisse derrière lui."""
    db.expire_all()
    projet = db.get(Project, pid)
    assert projet.processing_status == "error"
    assert projet.processing_detail == MSG_ARRET
    assert projet.active_run_consumptions is None
    assert db.query(QuotaConsumption).filter(QuotaConsumption.project_id == pid).count() == 0
    lignes = db.query(CoutIA).filter(CoutIA.organization_id == org_id).all()
    assert [lg.usage for lg in lignes] == ["analyse"]                     # dépense inscrite, réservation réglée
    assert lignes[0].reference == pid
    assert lignes[0].cout_eur == pytest.approx(cout_eur, abs=1e-4)
    lots = {c.lot for c in db.query(ComplianceItem).filter(ComplianceItem.project_id == pid)}
    assert not (lots & set(DEUX_LOTS)), lots                              # aucun lot livré par ce run
    assert not (projet.critical_fields or {})                             # aucun lot rangé comme analysé


# ── 1. Arrêt pendant la passe 1, puis pendant la phase des lots ─────────────────────────────────

def test_arret_pendant_la_passe_1(client, db_session, test_org, client_simule):
    """9 € par appel, plafond 8 € (une unité) : la 1re tranche de la passe 1 dépasse ; ses deux voisines ne partent
    pas, aucun lot ne part. 1 appel sur 9 prévus, et pas de tentative de plus."""
    _tarifer(client_simule, lambda t: SORTIE_9)
    _projet(db_session, test_org.id, "p-arret1")
    prevus = _appels_prevus(client, "p-arret1")
    assert prevus == 9
    r = _lancer(client, "p-arret1")
    assert r.status_code == 200, r.text
    assert r.json()["unites"] == 1
    _attendre()
    assert len(client_simule.appels) == 1 < prevus
    _verifier_arret(db_session, test_org.id, "p-arret1", 9.0)


def _projet_marque(db, org_id, pid):
    """Passe 1 = 1 appel, lot 1 = 1 appel, lot 2 = 3 appels (marques lues par le faux découpage `_decoupe_marques`)."""
    db.add(Project(id=pid, organization_id=org_id, name="X", deadline=date.today(),
                   lots_detectes=[{"id": "lot1", "nom": "Lot 01"}, {"id": "lot2", "nom": "Lot 02"}]))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="rc-secret.pdf",
                           extracted_text="Règlement inventé MARQUE-P1 pour le test. " * 40))
    for n in ("1", "2"):
        db.add(ProjectDocument(project_id=pid, type="cctp", file_url="x", file_name=f"cctp-secret-0{n}.pdf",
                               extracted_text=f"CCTP inventé MARQUE-LOT{n} pour le test. " * 40, related_lots=[n]))
    db.commit()


def _decoupe_marques(texte):
    k = 3 if "MARQUE-LOT2" in texte else 1
    return [f"{texte} <<T{i}>>" for i in range(k)]


def test_arret_pendant_les_lots_un_lot_fini_n_est_pas_livre(client, db_session, test_org, client_simule,
                                                            monkeypatch):
    """Passe 1 (0,75 €) et lot 1 (0,75 €) passent ; la 1re tranche du lot 2 (lancée avant la fin du lot 1, rendue
    après) coûte 10,50 € : cumul 12 € > 8 €. Les deux tranches suivantes du lot 2 ne partent pas ; le lot 1, fini,
    n'est pas livré par ce run. 3 appels sur 5 prévus."""
    from routers import analysis

    monkeypatch.setattr(dce_analyzer, "_build_call_texts", _decoupe_marques)
    lot1_fini = threading.Event()
    vrai_chrono = analysis.chrono

    @contextmanager
    def chrono_espion(etape, projet=None, lot=None):
        try:
            with vrai_chrono(etape, projet, lot):
                yield
        finally:
            if etape == "analyse_lot" and lot == "lot1":
                lot1_fini.set()
    monkeypatch.setattr(analysis, "chrono", chrono_espion)

    def avant(texte):
        if "MARQUE-LOT2" in texte and "<<T0>>" in texte:
            assert lot1_fini.wait(20), "le lot 1 n'a jamais fini"

    _tarifer(client_simule, lambda t: SORTIE_10_5 if ("MARQUE-LOT2" in t and "<<T0>>" in t) else SORTIE_0_75, avant)
    _projet_marque(db_session, test_org.id, "p-arret2")
    prevus = _appels_prevus(client, "p-arret2")
    assert prevus == 5
    r = _lancer(client, "p-arret2")
    assert r.status_code == 200, r.text
    _attendre()
    assert lot1_fini.is_set()
    assert len(client_simule.appels) == 3 < prevus
    assert sum("MARQUE-LOT2" in a for a in client_simule.appels) == 1
    _verifier_arret(db_session, test_org.id, "p-arret2", 12.0)
    # Les exigences communes de la passe 1 restent (elles resserviront au prochain lancement).
    assert db_session.query(ComplianceItem).filter(ComplianceItem.project_id == "p-arret2",
                                                   ComplianceItem.lot == "_commun").count() == 1


def test_arret_sur_un_lot_suivant_de_la_passe_1_deja_finie(client, db_session, test_org, client_simule):
    """3 € par appel : les trois tranches de la passe 1 partent (9 €), puis plus rien ; aucun lot ne part."""
    _tarifer(client_simule, lambda t: SORTIE_3)
    _projet(db_session, test_org.id, "p-arret3")
    r = _lancer(client, "p-arret3")
    assert r.status_code == 200, r.text
    _attendre()
    assert len(client_simule.appels) == 3
    assert not any("CCTP inventé" in a for a in client_simule.appels)
    _verifier_arret(db_session, test_org.id, "p-arret3", 9.0)


# ── 2. Jamais réessayée, jamais transformée ─────────────────────────────────────────────────────

def test_sync_call_ne_reessaie_jamais_l_arret(client_simule, monkeypatch):
    """La vérification lève une seule fois : si la boucle de réessai l'avalait, la tentative suivante appellerait le
    client. Aucune tentative de plus, et l'exception remonte telle quelle."""
    monkeypatch.setattr(appels.time, "sleep", lambda s: None)
    verifications = []

    def une_fois():
        verifications.append(1)
        if len(verifications) == 1:
            raise garde_cout.CoutMaxDepasse(9.0, 8.0)
    monkeypatch.setattr(garde_cout, "verifier", une_fois)
    with pytest.raises(garde_cout.CoutMaxDepasse):
        dce_analyzer.DCEAnalyzer()._sync_call("Texte inventé.", "Système inventé.", "essai")
    assert client_simule.appels == []
    assert verifications == [1]


def test_run_pass_chunked_laisse_remonter_l_arret_des_tranches_paralleles(client_simule):
    """Une passe de trois tranches à 9 € : la 1re part seule, les deux suivantes (en parallèle) sont refusées et
    l'exception dédiée remonte de la passe."""
    _tarifer(client_simule, lambda t: SORTIE_9)
    with jetons.collecter() as collecte, garde_cout.plafonner(8.0):
        with pytest.raises(garde_cout.CoutMaxDepasse) as exc:
            dce_analyzer.DCEAnalyzer()._run_pass_chunked("Texte inventé.", "Système inventé.", "essai")
    assert len(client_simule.appels) == 1 and len(collecte) == 1
    assert exc.value.cout_eur == pytest.approx(9.0) and exc.value.plafond_eur == 8.0


# ── 3. Usage normal, garde coupée, plafond = 8 € × unités ───────────────────────────────────────

def test_usage_normal_memes_appels_et_analyse_livree(client, db_session, test_org, client_simule, monkeypatch):
    _tarifer(client_simule, lambda t: SORTIE_PETITE)
    _projet(db_session, test_org.id, "p-garde")
    assert _lancer(client, "p-garde").status_code == 200
    _attendre()
    avec_garde = sorted(client_simule.appels)
    assert len(avec_garde) == 9

    client_simule.appels.clear()
    monkeypatch.setenv("ANALYSE_COUT_MAX_EUR", "0")
    _projet(db_session, test_org.id, "p-sans-garde")
    assert _lancer(client, "p-sans-garde").status_code == 200
    _attendre()
    assert sorted(client_simule.appels) == avec_garde

    db_session.expire_all()
    for pid in ("p-garde", "p-sans-garde"):
        projet = db_session.get(Project, pid)
        assert projet.processing_status == "ready", (pid, projet.processing_detail)
        assert projet.lots_detectes and sorted(projet.critical_fields) == DEUX_LOTS
        assert db_session.query(QuotaConsumption).filter(QuotaConsumption.project_id == pid).count() == 1


def test_garde_coupee_par_zero(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("ANALYSE_COUT_MAX_EUR", "0")
    _tarifer(client_simule, lambda t: SORTIE_9)
    _projet(db_session, test_org.id, "p-zero")
    assert _lancer(client, "p-zero").status_code == 200
    _attendre()
    assert len(client_simule.appels) == 9
    db_session.expire_all()
    assert db_session.get(Project, "p-zero").processing_status == "ready"


def test_plafond_8_euros_par_unite_decomptee(client, db_session, test_org, client_simule, monkeypatch):
    """9 appels à 1,50 € = 13,50 € : arrêté à une unité (8 €), livré à deux unités (16 €)."""
    _tarifer(client_simule, lambda t: SORTIE_1_5)
    _projet(db_session, test_org.id, "p-une-unite")
    assert _lancer(client, "p-une-unite").json()["unites"] == 1
    _attendre()
    assert len(client_simule.appels) < 9
    db_session.expire_all()
    assert db_session.get(Project, "p-une-unite").processing_detail == MSG_ARRET

    client_simule.appels.clear()
    db_session.query(CoutIA).delete()
    db_session.commit()
    monkeypatch.setenv("ANALYSE_TRANCHES_PAR_UNITE", "5")            # 9 appels pondérés / 5 → 2 unités
    _projet(db_session, test_org.id, "p-deux-unites")
    r = _lancer(client, "p-deux-unites", cout=2)
    assert r.status_code == 200 and r.json()["unites"] == 2, r.text
    _attendre()
    assert len(client_simule.appels) == 9
    db_session.expire_all()
    assert db_session.get(Project, "p-deux-unites").processing_status == "ready"
    assert db_session.query(QuotaConsumption).filter(QuotaConsumption.project_id == "p-deux-unites").count() == 2
    ligne = db_session.query(CoutIA).filter(CoutIA.usage == "analyse").one()
    assert ligne.cout_eur == pytest.approx(13.5, abs=1e-4)


@pytest.mark.parametrize("brut, attendu", [(None, 8.0), ("12.5", 12.5), ("0", 0.0), ("-3", 8.0), ("abc", 8.0)])
def test_reglage_cout_max(monkeypatch, brut, attendu):
    if brut is not None:
        monkeypatch.setenv("ANALYSE_COUT_MAX_EUR", brut)
    assert borne_analyse.cout_max_eur() == attendu


# ── 4. Hors analyse : rien ──────────────────────────────────────────────────────────────────────

def test_hors_analyse_la_verification_ne_fait_rien():
    with jetons.collecter():
        jetons.ligne_jetons("essai", modeles.modele_pour("MODELE_ANALYSE_FIN"), {"output_tokens": 10_000_000})   # 150 €
        garde_cout.verifier()                                   # aucun plafond posé
        with garde_cout.plafonner(0):
            garde_cout.verifier()                               # plafond 0 : garde coupée
    garde_cout.verifier()                                       # ni collecte ni plafond


def test_verifier_leve_strictement_au_dela_du_plafond():
    usage = {"output_tokens": 100_000}
    _, un_appel = couts_ia.calculer(modeles.modele_pour("MODELE_ANALYSE_FIN"), usage)
    with jetons.collecter():
        jetons.ligne_jetons("essai", modeles.modele_pour("MODELE_ANALYSE_FIN"), usage)
        assert garde_cout.cout_cumule_eur() == pytest.approx(un_appel)
        with garde_cout.plafonner(un_appel):
            garde_cout.verifier()                               # égal au plafond : toléré
        with garde_cout.plafonner(un_appel - 0.001):
            with pytest.raises(garde_cout.CoutMaxDepasse):
                garde_cout.verifier()


def test_le_plafond_suit_les_fils_transmis():
    """Le plafond et la collecte suivent un fil de `ThreadPoolExecutor` par `jetons.transmettre`."""
    from concurrent.futures import ThreadPoolExecutor
    with jetons.collecter():
        jetons.ligne_jetons("essai", modeles.modele_pour("MODELE_ANALYSE_FIN"), {"output_tokens": 1_000_000})
        with garde_cout.plafonner(1.0), ThreadPoolExecutor(max_workers=1) as pool:
            with pytest.raises(garde_cout.CoutMaxDepasse):
                pool.submit(jetons.transmettre(garde_cout.verifier)).result()


# ── 5. Ligne de calibrage ───────────────────────────────────────────────────────────────────────

def _estimation_deux_lots():
    return borne_analyse.Estimation(
        appels_passe1=3, lots=(borne_analyse.LotEstime("lot1", 2, 3), borne_analyse.LotEstime("lot2", 2, 3)),
        tranches_par_unite=30, coef_relecture=0.75, appels_max=300)


def test_ligne_de_calibrage_format_exact():
    ligne = borne_analyse.ligne_calibrage(
        _estimation_deux_lots(), appels_reels=7, unites=1, unites_rendues=1, cout_eur=0.123456, plafond_eur=8.0,
        issue="arret_cout", projet="p-format")
    assert ligne == ("calibrage analyse lots=2 appels_prevus=13 appels_ponderes=12.50 appels_reels=7 unites=1 "
                     "unites_rendues=1 cout_eur=0.1235 plafond_eur=8.00 issue=arret_cout projet=p-format")
    with pytest.raises(ValueError):
        borne_analyse.ligne_calibrage(_estimation_deux_lots(), appels_reels=0, unites=1, unites_rendues=0,
                                      cout_eur=0, plafond_eur=8, issue="autre chose")


_FORMAT = re.compile(
    r"^calibrage analyse lots=(\d+) appels_prevus=(\d+) appels_ponderes=(\d+\.\d{2}) appels_reels=(\d+) "
    r"unites=(\d+) unites_rendues=(\d+) cout_eur=(\d+\.\d{4}) plafond_eur=(\d+\.\d{2}) "
    r"issue=(livre|partiel|echec|arret_cout) projet=([A-Za-z0-9_.+-]+)$")


def _lignes_calibrage(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("calibrage ")]


def _champs(ligne):
    m = _FORMAT.match(ligne)
    assert m, ligne
    cles = ("lots", "appels_prevus", "appels_ponderes", "appels_reels", "unites", "unites_rendues", "cout_eur",
            "plafond_eur", "issue", "projet")
    return dict(zip(cles, m.groups()))


def test_calibrage_au_journal_reussite_echec_arret_partiel(client, db_session, test_org, client_simule, caplog):
    caplog.set_level(logging.INFO, logger="routers.analysis")

    # Réussite.
    _tarifer(client_simule, lambda t: SORTIE_PETITE)
    _projet(db_session, test_org.id, "p-cal-ok")
    _lancer(client, "p-cal-ok")
    _attendre()
    # Échec technique : le client tombe à chaque appel.
    def panne(**params):
        raise RuntimeError("panne simulée")
    client_simule.messages.stream = panne
    _projet(db_session, test_org.id, "p-cal-ko")
    _lancer(client, "p-cal-ko")
    _attendre()
    # Arrêt de coût.
    _tarifer(client_simule, lambda t: SORTIE_9)
    _projet(db_session, test_org.id, "p-cal-cout")
    _lancer(client, "p-cal-cout")
    _attendre()
    # Partiel : le lot 2 tombe, le lot 1 est livré.
    def panne_lot2(texte):
        if "lot 2" in texte:
            raise RuntimeError("panne simulée sur le lot 2")
    _tarifer(client_simule, lambda t: SORTIE_PETITE, panne_lot2)
    _projet(db_session, test_org.id, "p-cal-partiel")
    _lancer(client, "p-cal-partiel")
    _attendre()

    par_projet = {}
    for ligne in _lignes_calibrage(caplog):
        champs = _champs(ligne)
        assert champs["projet"] not in par_projet, "une seule ligne par lancement"
        par_projet[champs["projet"]] = champs
    assert set(par_projet) == {"p-cal-ok", "p-cal-ko", "p-cal-cout", "p-cal-partiel"}

    commun = {"lots": "2", "appels_prevus": "9", "appels_ponderes": "9.00", "unites": "1", "plafond_eur": "8.00"}
    ok, ko, cout, partiel = (par_projet[p] for p in ("p-cal-ok", "p-cal-ko", "p-cal-cout", "p-cal-partiel"))
    assert ok == {**commun, "appels_reels": "9", "unites_rendues": "0", "cout_eur": "0.2700", "issue": "livre",
                  "projet": "p-cal-ok"}
    assert ko == {**commun, "appels_reels": "0", "unites_rendues": "1", "cout_eur": "0.0000", "issue": "echec",
                  "projet": "p-cal-ko"}
    assert cout == {**commun, "appels_reels": "1", "unites_rendues": "1", "cout_eur": "9.0000",
                    "issue": "arret_cout", "projet": "p-cal-cout"}
    assert partiel["issue"] == "partiel" and partiel["appels_reels"] == "6"


def test_calibrage_sans_nom_de_fichier_ni_texte_des_pieces(client, db_session, test_org, client_simule, caplog,
                                                           monkeypatch):
    caplog.set_level(logging.INFO, logger="routers.analysis")
    monkeypatch.setattr(dce_analyzer, "_build_call_texts", _decoupe_marques)
    _tarifer(client_simule, lambda t: SORTIE_PETITE)
    _projet_marque(db_session, test_org.id, "p-cal-sobre")
    _lancer(client, "p-cal-sobre")
    _attendre()
    lignes = _lignes_calibrage(caplog)
    assert len(lignes) == 1
    ligne = lignes[0]
    _champs(ligne)
    for interdit in ("secret", ".pdf", "rc-", "cctp", "MARQUE", "Règlement", "inventé", "lot1", "lot2", "Lot 0",
                     "X "):
        assert interdit not in ligne, (interdit, ligne)
