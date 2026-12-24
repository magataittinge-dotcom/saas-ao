"""Audit de décembre, point 17 (défaut 3) — la suppression d'un compte relisait la demande du client AVANT d'interroger le
fournisseur de paiement, puis effaçait. « Annuler la suppression » pendant cet échange répondait « annulée », et tout
partait quand même. Relue maintenant sous un verrou gardé jusqu'à l'effacement ; l'annulation prend le même.

Aussi : une page de paiement encore ouverte est fermée avant d'effacer, et une ligne ajoutée pendant la suppression
(analyse en cours) ne la fait plus échouer. SQLite puis PostgreSQL ; fournisseur, Clerk et e-mails faux."""
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from models.audit_log import AuditLog
from models.compliance_item import ComplianceItem
from models.organization import Organization
from models.project import Project
from routers.users import cancel_account_deletion, delete_my_account
from services import alertes_exploitant, journal_effacements, resiliation_compte
from tests.test_comptes_inactifs import monde  # noqa: F401
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite puis PostgreSQL, clés contrôlées
from tests.test_suppression_programmee_d23 import FauxFournisseur, _webhook, poser  # noqa: F401

ECHUE = datetime(2024, 3, 14)
FINI = {"id": "sub_a", "status": "canceled"}


class Fournisseur(FauxFournisseur):
    """`pendant` : ce que le client fait dans un autre onglet pendant que le fournisseur répond."""
    def __init__(self, abonnements=(), pendant=lambda: None):
        super().__init__(abonnements)
        self.pendant, self.gestes = pendant, []

    def list_subscriptions(self, customer_id):
        self.gestes.append("liste")
        abonnements = super().list_subscriptions(customer_id)
        self.pendant()
        return abonnements

    def cancel_subscription(self, subscription_id, at_period_end=True):
        self.gestes.append(f"arrêt {subscription_id}")
        super().cancel_subscription(subscription_id, at_period_end)

    def expire_open_checkout_sessions(self, customer_id):
        self._verifier()
        self.gestes.append("pages de paiement fermées")
        return 1


@pytest.fixture
def compte(monde):  # noqa: F811
    """L'entreprise « a » : abonnement terminé, suppression demandée et échue, un AO."""
    monde.compte("a", stripe_customer_id="cus_a", stripe_subscription_id="sub_a", suppression_prevue_le=ECHUE)
    monde.db.add(Project(id="ao", organization_id="a", name="AO"))
    monde.db.commit()
    monde.fournisseur = Fournisseur([FINI])
    return monde


def _admin():
    return SimpleNamespace(id="a-0", organization_id="a", role="admin", name="Nom Prénom")


def _annuler(monde):  # noqa: F811
    with monde.fabrique() as db:
        return cancel_account_deletion.__wrapped__(None, user=_admin(), db=db)      # sans la limite de débit


def _gestes_au_journal():
    fichier = journal_effacements.chemin()
    return fichier.read_text(encoding="utf-8") if fichier.exists() else ""


PAR_LE_FILET = lambda m: resiliation_compte.executer_suppressions_echues(m.db)  # noqa: E731
PAR_LE_WEBHOOK = lambda m: resiliation_compte.supprimer_si_demande(m.db, m.db.get(Organization, "a"))  # noqa: E731


# ─── « Annuler la suppression » l'emporte, ou le dit ─────────────────────────

@pytest.mark.parametrize("executer", [PAR_LE_FILET, PAR_LE_WEBHOOK], ids=["filet", "webhook"])
def test_annulee_pendant_l_echange_avec_le_fournisseur_rien_n_est_efface(compte, executer):
    vraie, faites = compte.fournisseur, []

    def pendant():
        if not faites:                       # l'annulation interroge elle aussi le fournisseur
            faites.append(True)
            assert _annuler(compte)["suppression_prevue_le"] is None
    vraie.pendant = pendant
    assert not executer(compte)
    assert not compte.db.in_transaction()                 # le verrou est rendu tout de suite
    org = compte.lire("a")
    assert org is not None and org.suppression_prevue_le is None
    with compte.fabrique() as db:
        assert db.get(Project, "ao") is not None
    assert compte.clerk_supprimes == [] and journal_effacements.COMPTE_SUPPRIME not in _gestes_au_journal()


def test_annulee_trop_tard_le_client_l_apprend(compte, moteur):  # noqa: F811
    """L'annulation arrive pendant l'effacement : elle attend sa fin, et ne répond pas « annulée »."""
    if moteur.dialect.name != "postgresql":
        pytest.skip("SQLite n'a pas de verrou de ligne")
    reponses, attente = [], []

    def annuler():
        try:
            reponses.append(_annuler(compte))
        except HTTPException as refus:
            reponses.append((refus.status_code, refus.detail))

    def pendant_l_effacement(connexion, curseur, requete, *_):
        if requete.startswith("DELETE FROM projects") and not attente:
            attente.append(threading.Thread(target=annuler))
            attente[0].start()
            attente[0].join(0.5)
            assert attente[0].is_alive()     # retenue par le verrou
    event.listen(moteur, "before_cursor_execute", pendant_l_effacement)
    assert PAR_LE_FILET(compte) == 1
    attente[0].join(10)
    assert reponses == [(409, "L’annulation est arrivée trop tard : le compte vient d’être supprimé.")]
    assert compte.lire("a") is None


def test_le_filet_et_le_webhook_au_meme_instant(compte):
    faites = []

    def pendant():
        if not faites:
            faites.append(True)
            with compte.fabrique() as db:
                assert resiliation_compte.supprimer_si_demande(db, db.get(Organization, "a"))
    compte.fournisseur.pendant = pendant
    assert PAR_LE_WEBHOOK(compte) is True                 # plus rien à faire : le webhook répond 200
    assert compte.lire("a") is None and compte.clerk_supprimes == ["clerk-a-0"]
    assert _gestes_au_journal().count(journal_effacements.COMPTE_SUPPRIME) == 1


# ─── Plus rien ne peut être payé après ───────────────────────────────────────

def test_les_pages_de_paiement_ouvertes_sont_fermees_avant_de_lire_les_abonnements(compte):
    """Payée après la suppression, une page ouverte la veille prélèverait chaque mois un compte qui n'existe plus."""
    compte.fournisseur.abonnements.append({"id": "sub_impaye", "status": "unpaid"})
    assert PAR_LE_FILET(compte) == 1
    assert compte.fournisseur.gestes[-3:] == ["pages de paiement fermées", "liste", "arrêt sub_impaye"]
    assert compte.fournisseur.resilies == [("sub_impaye", False)] and compte.lire("a") is None


def test_suppression_immediate_les_pages_de_paiement_aussi(compte):
    with compte.fabrique() as db:
        db.get(Organization, "a").suppression_prevue_le = None
        db.commit()
        assert delete_my_account.__wrapped__(None, user=_admin(), db=db)["deleted"] is True
    assert compte.fournisseur.gestes == ["pages de paiement fermées", "liste"] and compte.lire("a") is None


# ─── Une analyse tourne pendant la suppression ───────────────────────────────

def test_une_ligne_ajoutee_pendant_la_suppression_ne_la_fait_pas_echouer(compte, moteur):  # noqa: F811
    if moteur.dialect.name != "postgresql":
        pytest.skip("SQLite n'a qu'un écrivain à la fois")
    ajouts, erreurs = [], []

    def ajouter():
        with compte.fabrique() as db:
            db.add(ComplianceItem(id="exigence", project_id="ao", exigence_text="Fournir un planning"))
            try:
                db.commit()
            except IntegrityError as exc:
                erreurs.append(exc)

    def apres_les_exigences(connexion, curseur, requete, *_):
        if requete.startswith("DELETE FROM compliance_items") and not ajouts:
            ajouts.append(threading.Thread(target=ajouter))
            ajouts[0].start()
            ajouts[0].join(0.5)
    event.listen(moteur, "after_cursor_execute", apres_les_exigences)
    assert PAR_LE_FILET(compte) == 1
    ajouts[0].join(10)
    assert len(erreurs) == 1 and compte.lire("a") is None
    with compte.fabrique() as db:
        assert db.execute(text("SELECT count(*) FROM compliance_items")).scalar() == 0
        assert db.query(AuditLog).filter(AuditLog.organization_id == "a").count() == 0


# ─── Payé à l'instant où le compte était supprimé ────────────────────────────

@pytest.mark.parametrize("session, prevenu", [
    ({"metadata": {"organization_id": "partie"}, "subscription": "sub_x"}, True),
    ({"client_reference_id": "partie", "subscription": "sub_x"}, True),
    ({"metadata": {"organization_id": "partie"}, "subscription": None}, False),        # rien ne sera prélevé
    ({"subscription": "sub_x"}, False),                                                # une vente étrangère à Synorix
], ids=["métadonnées", "référence", "sans abonnement", "autre vente"])
def test_un_abonnement_paye_sans_compte_est_signale(client, poser, monkeypatch, caplog, session, prevenu):  # noqa: F811
    poser(FauxFournisseur(panne=True))                    # rien n'est lu ni résilié chez le fournisseur
    messages = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: messages.append(corps) or True)
    assert _webhook(client, "checkout.session.completed", {"customer": "cus_x", **session}).status_code == 200
    assert bool(messages) is prevenu
    assert any(r.levelname == "ERROR" and "sub_x" in r.getMessage() for r in caplog.records) is prevenu
    if prevenu:
        assert "sub_x" in messages[0] and "partie" in messages[0] and "résilier" in messages[0]
