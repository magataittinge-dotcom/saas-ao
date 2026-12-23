"""Comptes que personne n'a ouverts depuis 24 mois (services/comptes_inactifs.py). Avant : la politique de
confidentialité annonçait la suppression d'un compte 30 jours après sa résiliation, et rien n'était jamais supprimé.
Clerk, fournisseur de paiement et envoi d'e-mails sont faux ; la base est SQLite puis PostgreSQL, clés contrôlées."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from models.audit_log import AuditLog
from models.document import Document
from models.organization import Organization
from models.project import Project
from models.user import User
from services import alertes_exploitant, comptes_inactifs, file_storage, notifications, resiliation_compte
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite puis PostgreSQL, clés contrôlées
from tests.test_suppression_programmee_d23 import FauxFournisseur

VISITE = datetime(2023, 3, 6, 9, 0, 0)            # assez loin pour que tout le calendrier soit déjà passé
BACKEND = Path(__file__).resolve().parents[1]
FAITS = ("prevenus", "rappeles", "supprimes", "revenus", "a_regarder", "erreurs")


class Monde:
    def __init__(self, fabrique, racine):
        self.fabrique, self.db, self.racine = fabrique, fabrique(), racine
        self.clerk: dict = {}                 # identifiant → réponse, statut, (statut, réponse) ou panne
        self.clerk_supprimes: list[str] = []
        self.envoyes: list[tuple] = []
        self.smtp_en_panne = False
        self.fournisseur = FauxFournisseur()
        self.pendant = lambda: None           # ce qui arrive pendant un appel au réseau

    def compte(self, ident, *, visite=VISITE, personnes=1, **colonnes):
        self.db.add(Organization(id=ident, name=f"Entreprise {ident}", siret_verified=True, derniere_visite_le=visite,
                                 **colonnes))
        self.db.flush()
        for i in range(personnes):
            self.db.add(User(id=f"{ident}-{i}", clerk_id=f"clerk-{ident}-{i}", email=f"{ident}{i}@example.invalid",
                             name="Nom Prénom", organization_id=ident))
            self.clerk[f"clerk-{ident}-{i}"] = vu(visite)
        self.db.commit()
        return ident

    def passer(self, jour, **reglages):
        reglages.setdefault("active", True)
        return comptes_inactifs.passer(self.db, maintenant=VISITE + timedelta(days=jour, hours=1), **reglages)

    def lire(self, ident):
        with self.fabrique() as autre:
            return autre.get(Organization, ident)

    def _clerk(self, url, headers=None, timeout=None):
        assert headers == {"Authorization": "Bearer test-clerk-secret"} and timeout
        assert not self.db.in_transaction()                   # jamais une connexion à la base gardée pendant l'attente
        self.pendant()
        rendu = self.clerk[url.removeprefix("https://api.clerk.com/v1/users/")]
        if isinstance(rendu, Exception):
            raise rendu
        statut, corps = (rendu, {}) if isinstance(rendu, int) else rendu if isinstance(rendu, tuple) else (200, rendu)
        return httpx.Response(statut, json=corps, request=httpx.Request("GET", url))

    def _envoyer(self, adresses, sujet, corps):
        assert not self.db.in_transaction()
        if self.smtp_en_panne:
            raise OSError("serveur d'envoi injoignable")
        self.envoyes.append((adresses, sujet, corps))


def vu(quand, *, active=None):
    ms = lambda d: None if d is None else int(d.replace(tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    return {"id": "x", "last_sign_in_at": ms(quand), "last_active_at": ms(active or quand)}


@pytest.fixture
def monde(moteur, tmp_path, monkeypatch):  # noqa: F811
    m = Monde(sessionmaker(bind=moteur), tmp_path / "uploads")
    monkeypatch.setattr(httpx, "get", m._clerk)
    monkeypatch.setattr(httpx, "delete", lambda url, **_: (m.clerk_supprimes.append(url.rsplit("/", 1)[1]),
                                                           SimpleNamespace(status_code=200))[1])
    monkeypatch.setattr(notifications, "_send_email", m._envoyer)
    monkeypatch.setattr(resiliation_compte, "_fournisseur", lambda: m.fournisseur)
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", m.racine)
    try:
        yield m
    finally:
        m.db.close()


def _faits(bilan):
    return {nom: valeur for nom in FAITS if (valeur := getattr(bilan, nom))}


# ─── Du premier message à la suppression ─────────────────────────────────────

def test_deux_messages_puis_la_suppression_a_la_date_annoncee(monde):
    monde.compte("a", personnes=2)
    monde.compte("voisin", visite=VISITE + timedelta(days=300))
    dossier = monde.racine / "organizations" / "a"
    dossier.mkdir(parents=True)
    (dossier / "kbis.pdf").write_bytes(b"%PDF")
    monde.db.add_all([Document(id="d", organization_id="a", type="kbis", file_name="kbis.pdf",
                               file_url="/uploads/organizations/a/kbis.pdf"),
                      Project(id="ao", organization_id="a", name="AO"),
                      Project(id="ao-voisin", organization_id="voisin", name="AO")])
    monde.db.commit()

    faits = {jour: f for jour in range(690, 740) if (f := _faits(monde.passer(jour)))}
    assert faits == {700: {"prevenus": ["a"]}, 723: {"rappeles": ["a"]}, 730: {"supprimes": ["a"]}}

    (a1, sujet1, corps1), (a2, sujet2, corps2) = monde.envoyes
    assert sorted(a1) == sorted(a2) == ["a0@example.invalid", "a1@example.invalid"]
    assert sujet1 == "Votre compte Synorix sera supprimé le 05/03/2025"
    assert sujet2 == "Dernier rappel : votre compte Synorix sera supprimé le 05/03/2025"
    assert (VISITE + timedelta(days=730)).date().isoformat() == "2025-03-05"
    for corps in (corps1, corps2):
        assert "Chez Entreprise a, personne n’a ouvert Synorix depuis le 06/03/2023." in corps
        assert "connectez-vous une fois avant le 05/03/2025 : http://localhost:3000" in corps
        assert "« Exporter mes données »" in corps and "!" not in corps and "'" not in corps

    assert monde.lire("a") is None and monde.lire("voisin") is not None
    with monde.fabrique() as autre:
        assert [p.id for p in autre.query(Project)] == ["ao-voisin"]
        assert autre.query(Document).count() == 0 and {u.id for u in autre.query(User)} == {"voisin-0"}
    assert not dossier.exists()
    assert sorted(monde.clerk_supprimes) == ["clerk-a-0", "clerk-a-1"]
    from services import journal_effacements
    lignes, _ = journal_effacements.lire()
    assert [(l["evenement"], l["organisation"]) for l in lignes] == [(journal_effacements.COMPTE_SUPPRIME, "a")]


def test_ouvrir_l_appli_une_fois_remet_tout_a_zero(monde):
    monde.compte("a")
    assert _faits(monde.passer(700)) == {"prevenus": ["a"]} and _faits(monde.passer(723)) == {"rappeles": ["a"]}
    org = monde.db.get(Organization, "a")
    comptes_inactifs.noter_la_visite(monde.db, org)
    apres = monde.lire("a")
    assert abs(apres.derniere_visite_le - datetime.utcnow()) < timedelta(minutes=1)
    assert apres.inactivite_prevenue_le is None and apres.inactivite_rappelee_le is None


def test_les_messages_partis_en_retard_repoussent_la_suppression(monde):
    """Serveur d'envoi en panne jusqu'au jour 800 : la suppression garde ses 30 jours de préavis et ses 7 de rappel."""
    monde.compte("a")
    monde.smtp_en_panne = True
    assert all(_faits(monde.passer(j)) == {"erreurs": ["a"]} for j in range(700, 800))
    monde.smtp_en_panne = False
    assert _faits(monde.passer(800)) == {"prevenus": ["a"]}
    monde.smtp_en_panne = True
    assert all(not _faits(monde.passer(j)) for j in range(801, 823))
    assert all(_faits(monde.passer(j)) == {"erreurs": ["a"]} for j in range(823, 840))
    monde.smtp_en_panne = False
    assert _faits(monde.passer(840)) == {"rappeles": ["a"]}
    dates = [sujet.rsplit(" ", 1)[1] for _, sujet, _ in monde.envoyes]
    assert dates == [(VISITE + timedelta(days=830)).strftime("%d/%m/%Y"), (VISITE + timedelta(days=847)).strftime("%d/%m/%Y")]
    assert all(not _faits(monde.passer(j)) for j in range(841, 847))
    assert _faits(monde.passer(847)) == {"supprimes": ["a"]}


def test_jamais_avant_la_date_annoncee_quel_que_soit_le_calendrier():
    """2 000 calendriers tirés au sort : passages manqués, heures variables, messages qui ne partent pas."""
    hasard = random.Random(20230306)
    for _ in range(2_000):
        compte = SimpleNamespace(derniere_visite_le=VISITE, inactivite_prevenue_le=None, inactivite_rappelee_le=None)
        maintenant, annonces = VISITE + timedelta(days=hasard.uniform(0, 900)), []
        fiabilite = hasard.choice((0.1, 0.5, 1.0))
        while True:
            due = comptes_inactifs.etape(compte, maintenant)
            if due == comptes_inactifs.SUPPRIMER:
                break
            if due and hasard.random() < fiabilite:
                if due == comptes_inactifs.PREVENIR:
                    annonces.append(comptes_inactifs._echeance(compte, maintenant))
                    compte.inactivite_prevenue_le = maintenant
                else:
                    annonces.append(comptes_inactifs._echeance(compte, compte.inactivite_prevenue_le, maintenant))
                    compte.inactivite_rappelee_le = maintenant
            maintenant += timedelta(days=hasard.choice((0.9, 1, 1.1, 3, 20)))
        assert len(annonces) == 2 and maintenant >= max(annonces) and annonces[0] <= annonces[1]
        assert maintenant - VISITE >= timedelta(days=730)
        assert maintenant - compte.inactivite_prevenue_le >= timedelta(days=30)
        assert maintenant - compte.inactivite_rappelee_le >= timedelta(days=7)


# ─── Qui n'est jamais concerné ───────────────────────────────────────────────

def test_une_offre_payante_et_une_suppression_programmee_ne_sont_pas_touchees(monde):
    monde.compte("pro", plan="pro")
    monde.compte("programmee", suppression_prevue_le=datetime(2030, 1, 1))
    monde.compte("recente", visite=VISITE + timedelta(days=1))
    assert _faits(monde.passer(700)) == {} and monde.envoyes == []
    assert _faits(monde.passer(2_000)) == {"prevenus": ["recente"]}


def test_un_compte_sans_date_de_visite_attend_d_en_avoir_une(monde):
    monde.compte("a")
    monde.db.query(Organization).update({"derniere_visite_le": None})
    monde.db.commit()
    assert _faits(monde.passer(5_000)) == {}


@pytest.mark.parametrize("statut", ["active", "trialing", "past_due"])
def test_un_abonnement_vivant_protege_le_compte_a_chaque_etape(monde, statut):
    monde.compte("a", stripe_customer_id="cus_a")
    vivant = [{"id": "sub_a", "status": statut}]
    monde.fournisseur.abonnements = vivant
    assert _faits(monde.passer(700)) == {"a_regarder": ["a"]} and monde.envoyes == []
    monde.fournisseur.abonnements = []
    assert _faits(monde.passer(701)) == {"prevenus": ["a"]}
    assert _faits(monde.passer(724)) == {"rappeles": ["a"]}
    monde.fournisseur.abonnements = vivant
    assert _faits(monde.passer(731)) == {"a_regarder": ["a"]}
    assert monde.lire("a") is not None and monde.fournisseur.resilies == []         # l'abonnement n'est pas touché


def test_les_abonnements_jamais_payes_sont_resilies_avant_la_suppression(monde):
    monde.compte("a", stripe_customer_id="cus_a")
    monde.fournisseur.abonnements = [{"id": "sub_1", "status": "incomplete"}, {"id": "sub_2", "status": "unpaid"},
                                     {"id": "sub_3", "status": "canceled"}]
    monde.passer(700), monde.passer(723)
    assert monde.fournisseur.resilies == []
    assert _faits(monde.passer(730)) == {"supprimes": ["a"]}
    assert monde.fournisseur.resilies == [("sub_1", False), ("sub_2", False)]


def test_un_compte_sans_personne_est_dit_a_l_exploitant(monde):
    monde.compte("a", personnes=0)
    assert _faits(monde.passer(700)) == {"a_regarder": ["a"]} and monde.envoyes == []


# ─── Rien sur la seule foi de notre base ─────────────────────────────────────

@pytest.mark.parametrize("jour", [700, 723, 730])
def test_une_visite_connue_de_clerk_seul_arrete_tout(monde, jour):
    """Base restaurée : la visite du jour 699 n'y est plus, les messages déjà partis y sont encore."""
    monde.compte("a", personnes=2)
    for avant in (700, 723):
        if avant < jour:
            monde.passer(avant)
    partis = len(monde.envoyes)
    vue = VISITE + timedelta(days=699, hours=5)
    monde.clerk["clerk-a-1"] = vu(VISITE, active=vue)                # une seule des deux personnes, sans nouvelle connexion
    assert _faits(monde.passer(jour)) == {"revenus": ["a"]}
    org = monde.lire("a")
    assert (org.derniere_visite_le, org.inactivite_prevenue_le, org.inactivite_rappelee_le) == (vue, None, None)
    assert len(monde.envoyes) == partis and _faits(monde.passer(jour + 1)) == {}


def test_une_seance_plus_longue_que_notre_note_ne_boucle_pas(monde):
    """Clerk voit presque toujours la personne un peu plus tard que l'ouverture notée : un jour de plus, puis tout suit."""
    monde.compte("a")
    monde.clerk["clerk-a-0"] = vu(VISITE, active=VISITE + timedelta(minutes=40))
    faits = {jour: f for jour in range(699, 740) if (f := _faits(monde.passer(jour)))}
    assert faits == {700: {"revenus": ["a"]}, 701: {"prevenus": ["a"]}, 724: {"rappeles": ["a"]}, 731: {"supprimes": ["a"]}}


@pytest.mark.parametrize("rendu", [
    httpx.ConnectTimeout("clerk"), 500, 401, 429, (503, {"last_active_at": 1_600_000_000_000}), {}, {"id": "x"}, {"last_sign_in_at": "hier"}, {"last_active_at": []}])
def test_clerk_muet_ou_illisible_le_compte_attend(monde, rendu):
    monde.compte("a")
    monde.passer(700), monde.passer(723)
    monde.clerk["clerk-a-0"] = rendu
    assert _faits(monde.passer(730)) == {"erreurs": ["a"]} and monde.lire("a") is not None
    monde.clerk["clerk-a-0"] = vu(VISITE)
    assert _faits(monde.passer(731)) == {"supprimes": ["a"]}


@pytest.mark.parametrize("rendu", [404, {"last_sign_in_at": None, "last_active_at": None}, {"last_sign_in_at": None}])
def test_clerk_sans_trace_de_la_personne_ne_protege_pas(monde, rendu):
    monde.compte("a")
    monde.clerk["clerk-a-0"] = rendu
    assert _faits(monde.passer(700)) == {"prevenus": ["a"]}


def test_une_date_de_clerk_en_secondes_est_comprise():
    """Prise pour des millisecondes, elle dirait 1970 : personne n'aurait jamais été vu."""
    quand = datetime(2028, 6, 1, 8, 0, tzinfo=timezone.utc)
    for valeur in (int(quand.timestamp()), int(quand.timestamp() * 1000)):
        reponse = httpx.Response(200, json={"last_active_at": valeur}, request=httpx.Request("GET", "https://x"))
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(httpx, "get", lambda *a, **k: reponse)
            assert comptes_inactifs._vus_par_clerk(["c"]) == quand.replace(tzinfo=None)


def test_le_fournisseur_de_paiement_muet_le_compte_attend(monde):
    monde.compte("a", stripe_customer_id="cus_a")
    monde.fournisseur.panne = True
    assert _faits(monde.passer(700)) == {"erreurs": ["a"]} and monde.envoyes == []
    monde.fournisseur.panne = False
    monde.passer(701), monde.passer(724)
    monde.fournisseur.panne = True
    assert _faits(monde.passer(731)) == {"erreurs": ["a"]} and monde.lire("a") is not None


# ─── Revenu pendant le passage ───────────────────────────────────────────────

def _revenir(monde, ident, quand):
    with monde.fabrique() as autre:
        comptes_inactifs._poser_la_visite(autre, ident, quand)


def test_revenu_pendant_l_envoi_du_message(monde):
    monde.compte("a")
    quand = VISITE + timedelta(days=700)
    envoyer = notifications._send_email

    def pendant(*args):
        envoyer(*args)
        _revenir(monde, "a", quand)
    notifications._send_email = pendant          # rendu par monkeypatch à la fin du test
    monde.passer(700)
    org = monde.lire("a")
    assert (org.derniere_visite_le, org.inactivite_prevenue_le) == (quand, None)


def test_revenu_pendant_que_clerk_repond(monde):
    """Clerk rend une date plus ancienne que la visite d'à l'instant : elle ne la recule pas."""
    monde.compte("a")
    quand = VISITE + timedelta(days=700)
    monde.clerk["clerk-a-0"] = vu(VISITE + timedelta(days=100))
    monde.pendant = lambda: _revenir(monde, "a", quand)
    assert _faits(monde.passer(700)) == {"revenus": ["a"]}
    assert monde.lire("a").derniere_visite_le == quand


@pytest.mark.parametrize("retour", ["visite", "abonnement", "demande"])
def test_revenu_juste_avant_la_suppression(monde, retour):
    monde.compte("a")
    monde.passer(700), monde.passer(723)

    def pendant():
        with monde.fabrique() as autre:
            org = autre.get(Organization, "a")
            if retour == "abonnement":
                org.plan = "pro"
            elif retour == "demande":
                org.suppression_prevue_le = datetime(2025, 4, 1)
            else:
                org.derniere_visite_le = VISITE + timedelta(days=729)
            autre.commit()
    monde.pendant = pendant
    assert _faits(monde.passer(730)) == {"revenus": ["a"]}
    assert monde.lire("a") is not None and monde.clerk_supprimes == []


def test_la_suppression_garde_son_verrou_jusqu_au_bout(monde, moteur, monkeypatch):  # noqa: F811
    monde.compte("a")
    monde.passer(700), monde.passer(723)
    requetes = []
    event.listen(moteur, "before_cursor_execute", lambda c, k, sql, p, x, m: requetes.append(sql))
    event.listen(moteur, "commit", lambda c: requetes.append("COMMIT"))
    monde.passer(730)
    if moteur.dialect.name == "postgresql":
        verrou = next(i for i, r in enumerate(requetes) if "FOR UPDATE" in r and "FROM organizations" in r)
        efface = next(i for i, r in enumerate(requetes) if r.startswith("DELETE FROM organizations"))
        assert verrou < efface and "COMMIT" not in requetes[verrou:efface]


# ─── Un passage ne s'arrête pas à un compte, ni n'écrit à tout le monde ──────

def test_un_compte_en_echec_n_arrete_pas_les_suivants(monde, caplog):
    monde.compte("a"), monde.compte("b"), monde.compte("c")
    monde.clerk["clerk-b-0"] = httpx.ConnectTimeout("https://api.clerk.com/v1/users/clerk-b-0")
    assert _faits(monde.passer(700)) == {"prevenus": ["a", "c"], "erreurs": ["b"]}
    assert "org=b" in caplog.text and "clerk-b-0" not in caplog.text and "example.invalid" not in caplog.text
    monde.clerk["clerk-b-0"] = vu(VISITE)
    assert _faits(monde.passer(701)) == {"prevenus": ["b"]}


def test_un_refus_de_la_base_n_arrete_pas_les_suivants(monde, monkeypatch, caplog):
    """PostgreSQL refuse tout après une erreur, tant que la transaction n'est pas annulée."""
    monde.compte("a"), monde.compte("b")
    vrai = comptes_inactifs.raison_sociale_de

    def refus(org, db):
        if org.id == "a":
            db.execute(text("SELECT secret FROM nulle_part"))
        return vrai(org, db)
    monkeypatch.setattr(comptes_inactifs, "raison_sociale_de", refus)
    assert _faits(monde.passer(700)) == {"erreurs": ["a"], "prevenus": ["b"]}
    assert "org=a" in caplog.text and "secret" not in caplog.text


def test_un_passage_est_plafonne_et_le_reste_suit_le_lendemain(monde):
    for i in range(comptes_inactifs.PAR_PASSAGE + 3):
        monde.compte(f"o{i:02d}", visite=VISITE - timedelta(minutes=60 - i))
    bilan = monde.passer(700)
    assert len(bilan.prevenus) == 50 and bilan.en_attente == 3 and bilan.prevenus[0] == "o00"     # le plus ancien d'abord
    assert monde.passer(701).prevenus == ["o50", "o51", "o52"]


# ─── Simulation, et messages à l'exploitant ──────────────────────────────────

@pytest.fixture
def courrier(monkeypatch):
    recus = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: recus.append((sujet, corps)) or True)
    return recus


def test_en_simulation_rien_ne_part_et_rien_ne_change(monde, courrier, monkeypatch):
    monkeypatch.delenv("SYNORIX_PURGE_AO_ACTIVE", raising=False)
    monde.compte("a", inactivite_prevenue_le=VISITE + timedelta(days=700),
                 inactivite_rappelee_le=VISITE + timedelta(days=723))
    monde.compte("b")
    monde.clerk.clear()                                            # aucun appel : un appel échouerait
    bilan = monde.passer(740, active=None)
    assert not bilan.active and bilan.en_attente == 2 and _faits(bilan) == {}
    assert monde.envoyes == [] and monde.lire("a") is not None
    lundi, mardi = datetime(2025, 3, 17, 4), datetime(2025, 3, 18, 4)
    assert not comptes_inactifs.signaler_a_l_exploitant(bilan, mardi) and courrier == []
    assert comptes_inactifs.signaler_a_l_exploitant(bilan, lundi)
    assert "2 en attente" in courrier[0][0] and "SYNORIX_PURGE_AO_ACTIVE=1" in courrier[0][1]
    monkeypatch.setenv("SYNORIX_PURGE_AO_ACTIVE", "1")
    monde.clerk.update({"clerk-a-0": vu(VISITE), "clerk-b-0": vu(VISITE)})
    assert _faits(monde.passer(740, active=None)) == {"prevenus": ["b"], "supprimes": ["a"]}


def test_l_exploitant_sait_ce_qui_a_ete_fait_sans_nom_ni_adresse(monde, courrier):
    monde.compte("a"), monde.compte("b"), monde.compte("c", personnes=0)
    monde.clerk["clerk-b-0"] = 500
    assert comptes_inactifs.signaler_a_l_exploitant(monde.passer(700))
    (sujet, corps), = courrier
    assert "Prévenus, suppression dans 30 jours sans visite (1) : a" in corps
    assert "En échec" in corps and "(1) : b" in corps and "À regarder" in corps and "(1) : c" in corps
    assert "Entreprise" not in sujet + corps and "example.invalid" not in corps and "Nom Prénom" not in corps
    monde.clerk["clerk-b-0"] = vu(VISITE + timedelta(days=600))
    monde.db.delete(monde.db.get(Organization, "c")), monde.db.commit()
    assert not comptes_inactifs.signaler_a_l_exploitant(monde.passer(701)) and len(courrier) == 1      # rien à dire


def test_un_message_a_l_exploitant_non_parti_laisse_une_trace(caplog, monkeypatch):
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: False)
    bilan = comptes_inactifs.Bilan(active=True, supprimes=["a"], en_attente=4)
    assert not comptes_inactifs.signaler_a_l_exploitant(bilan)
    assert "message à l'exploitant non parti" in caplog.text


# ─── La visite, notée à l'ouverture de l'appli ───────────────────────────────

def _il_y_a(db, org_id, **duree):
    db.query(Organization).filter(Organization.id == org_id).update({
        "derniere_visite_le": datetime.utcnow() - timedelta(**duree), "inactivite_prevenue_le": datetime.utcnow(),
        "inactivite_rappelee_le": datetime.utcnow()})
    db.commit()


def test_ouvrir_l_appli_note_la_visite_de_son_entreprise_seule(client, db_session, test_org):
    db_session.add(Organization(id="autre", name="Autre"))
    db_session.commit()
    _il_y_a(db_session, test_org.id, days=705), _il_y_a(db_session, "autre", days=705)
    assert client.get("/api/auth/me").status_code == 200
    db_session.expire_all()
    la_mienne, autre = db_session.get(Organization, test_org.id), db_session.get(Organization, "autre")
    assert datetime.utcnow() - la_mienne.derniere_visite_le < timedelta(minutes=1)
    assert la_mienne.inactivite_prevenue_le is None and la_mienne.inactivite_rappelee_le is None
    assert datetime.utcnow() - autre.derniere_visite_le > timedelta(days=704) and autre.inactivite_prevenue_le


def test_une_seule_ecriture_par_jour(client, db_session, test_org):
    for duree, change in (({"hours": 23}, False), ({"hours": 25}, True)):
        _il_y_a(db_session, test_org.id, **duree)
        db_session.expire_all()
        avant = db_session.get(Organization, test_org.id).derniere_visite_le
        db_session.rollback()
        client.get("/api/auth/me")
        db_session.expire_all()
        assert (db_session.get(Organization, test_org.id).derniere_visite_le != avant) is change


def test_un_compte_neuf_part_du_jour_de_sa_creation_et_une_date_vide_se_remplit(client, db_session, test_org):
    assert datetime.utcnow() - test_org.derniere_visite_le < timedelta(minutes=1)
    db_session.query(Organization).update({"derniere_visite_le": None})
    db_session.commit()
    client.get("/api/auth/me")
    db_session.expire_all()
    assert db_session.get(Organization, test_org.id).derniere_visite_le is not None


def test_une_visite_impossible_a_noter_n_empeche_pas_d_ouvrir_l_appli(client, db_session, test_org, monkeypatch, caplog):
    _il_y_a(db_session, test_org.id, days=3)

    def refus(*_):
        raise RuntimeError("UPDATE organizations SET secret")
    monkeypatch.setattr(comptes_inactifs, "_poser_la_visite", refus)
    r = client.get("/api/auth/me")
    assert r.status_code == 200 and r.json()["organization"]["id"] == test_org.id
    assert "Visite non notée" in caplog.text and "secret" not in caplog.text


def test_l_appli_appelle_bien_cette_route_a_chaque_ouverture():
    """Perdue dans une refonte du front, plus aucune visite ne serait notée."""
    front = BACKEND.parent / "frontend/src"
    assert "authService.me()" in (front / "hooks/useAuth.ts").read_text(encoding="utf-8")
    assert "api.get('/auth/me')" in (front / "services/auth.ts").read_text(encoding="utf-8")


# ─── Avec le reste ───────────────────────────────────────────────────────────

def test_la_tache_quotidienne_s_en_charge(db_session, test_org, test_user, tmp_path, monkeypatch):
    from services import cache_apercus, fiches_rendu, purge_ao
    from tasks import celery_app
    monkeypatch.setattr(purge_ao, "_racine_uploads", lambda: tmp_path)
    monkeypatch.setattr(cache_apercus, "_defaut", cache_apercus.CacheApercus(tmp_path / "dce", 10_000))
    monkeypatch.setattr(fiches_rendu, "_cache", cache_apercus.CacheApercus(tmp_path / "fiches", 10_000))
    monkeypatch.setenv("SYNORIX_PURGE_AO_ACTIVE", "1")
    envoyes = []
    monkeypatch.setattr(notifications, "_send_email", lambda *a: envoyes.append(a))
    db_session.query(Organization).update({"derniere_visite_le": datetime.utcnow() - timedelta(days=701)})
    db_session.commit()
    resultat = celery_app.tasks["tasks.conservation.appliquer_les_durees"]()
    assert resultat["comptes_inactifs"]["prevenus"] == 1 and len(envoyes) == 1
    assert envoyes[0][0] == ["test@example.com"]


def test_les_durees_annoncees():
    assert comptes_inactifs.SANS_VISITE.days == 2 * 365
    assert (comptes_inactifs.PREAVIS.days, comptes_inactifs.RAPPEL.days) == (30, 7)


def test_les_traces_automatiques_ne_comptent_pas_pour_une_visite(monde):
    """Une ligne du journal d'audit écrite par une tâche n'est pas quelqu'un qui revient."""
    monde.compte("a")
    monde.db.add(AuditLog(organization_id="a", action="tache", created_at=VISITE + timedelta(days=690)))
    monde.db.commit()
    assert _faits(monde.passer(700)) == {"prevenus": ["a"]}


def test_un_compte_sans_nom_recoit_un_message_qui_se_lit(monde):
    monde.compte("a")
    monde.db.query(Organization).update({"name": "", "siret_verified": False})
    monde.db.commit()
    monde.passer(700)
    assert "Personne n’a ouvert ce compte Synorix depuis le 06/03/2023." in monde.envoyes[0][2]


# ─── La migration ────────────────────────────────────────────────────────────

def test_la_migration_0040_date_les_comptes_deja_la_et_se_defait(moteur):  # noqa: F811
    import importlib.util

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location("m0040", BACKEND / "alembic/versions/0040_derniere_visite.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def lire():
        with moteur.begin() as c:
            return dict(c.execute(sa.text("SELECT * FROM organizations")).mappings().one())
    jouer(m.downgrade), jouer(m.downgrade)                       # idempotent
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, "
                          "trial_granted) VALUES ('o', 'Déjà là', 'free', 'stripe', 'FR', false, true)"))
    avant = lire()
    assert not set(m.COLONNES) & set(avant)
    jouer(m.upgrade)
    apres = lire()
    visite = datetime.fromisoformat(str(apres["derniere_visite_le"]))
    assert abs(datetime.utcnow() - visite) < timedelta(minutes=1)
    assert apres["inactivite_prevenue_le"] is None and apres["inactivite_rappelee_le"] is None
    jouer(m.upgrade)
    assert lire() == apres                                       # un second passage ne redate rien
    jouer(m.downgrade)
    assert lire() == avant
