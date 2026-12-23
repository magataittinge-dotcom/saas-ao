"""Chaque geste d'effacement laisse sa ligne au journal hors base, et seulement une fois que la base l'a validé
(audit de décembre, point 20). Faux fournisseur de paiement et faux Clerk : aucun appel réel."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest

from models.document import Document
from models.organization import Organization
from models.project import Project
from models.qualification import Qualification
from models.reference import Reference
from services import journal_effacements as je
from tests.test_suppression_programmee_d23 import ACTIF, FauxFournisseur, _webhook, abonne, poser  # noqa: F401

BACKEND = Path(__file__).resolve().parents[1]


def _gestes() -> list[tuple]:
    lignes, illisibles = je.lire()
    assert illisibles == 0
    return [(ligne["evenement"], ligne["organisation"], ligne.get("type"), ligne.get("objet")) for ligne in lignes]


# ── La corbeille : AO, pièce du coffre-fort, référence, qualification ─────────────────────────────────────────────

def _semer(db, org_id):
    db.add_all([
        Project(id="p-1", organization_id=org_id, name="AO"),
        Document(id="d-1", organization_id=org_id, type="urssaf", file_url="x", file_name="x.pdf", status="valid"),
        Reference(id="r-1", organization_id=org_id, intitule="Chantier"),
        Qualification(id="q-1", organization_id=org_id, famille="qualification", intitule="Qualibat 2111"),
    ])
    db.commit()


def test_chaque_mise_a_la_corbeille_et_chaque_sortie_laissent_une_ligne(client, db_session, test_org):
    _semer(db_session, test_org.id)
    for route in ("projects/p-1", "documents/d-1", "references/r-1", "qualifications/q-1"):
        assert client.delete(f"/api/{route}").status_code == 204, route
    for route in ("projects/p-1", "documents/d-1", "references/r-1"):
        assert client.post(f"/api/{route}/restore").status_code == 200, route
    org = test_org.id
    assert _gestes() == [
        ("objet.supprime", org, "projet", "p-1"), ("objet.supprime", org, "document", "d-1"),
        ("objet.supprime", org, "reference", "r-1"), ("objet.supprime", org, "qualification", "q-1"),
        ("objet.restaure", org, "projet", "p-1"), ("objet.restaure", org, "document", "d-1"),
        ("objet.restaure", org, "reference", "r-1"),
    ]


def test_la_date_de_la_ligne_est_celle_de_la_base_a_la_seconde(client, db_session, test_org):
    _semer(db_session, test_org.id)
    client.delete("/api/projects/p-1")
    db_session.expire_all()
    en_base = db_session.get(Project, "p-1").deleted_at
    assert je.lire_date(je.lire()[0][0]["quand"]) == en_base.replace(microsecond=0)


def test_un_geste_refuse_ne_laisse_aucune_ligne(client, db_session, test_org):
    """Objet d'une autre organisation, objet inconnu, sortie de corbeille d'un objet qui n'y est pas : rien."""
    db_session.add(Organization(id="org-autre", name="Autre"))
    db_session.commit()
    _semer(db_session, "org-autre")
    for route in ("projects/p-1", "documents/d-1", "references/r-1", "qualifications/q-1", "projects/inconnu"):
        assert client.delete(f"/api/{route}").status_code == 404, route
    db_session.add(Project(id="p-vivant", organization_id=test_org.id, name="AO"))
    db_session.commit()
    assert client.post("/api/projects/p-vivant/restore").status_code == 400
    assert client.post("/api/projects/p-1/restore").status_code == 404
    assert _gestes() == []


def test_aucun_nom_ni_titre_n_entre_dans_le_journal(client, db_session, test_org):
    db_session.add_all([
        Project(id="p-n", organization_id=test_org.id, name="Réhabilitation du groupe scolaire Jean Moulin"),
        Reference(id="r-n", organization_id=test_org.id, intitule="Chantier de la mairie de Gueux"),
    ])
    db_session.commit()
    client.delete("/api/projects/p-n")
    client.delete("/api/references/r-n")
    texte = je.chemin().read_text()
    for interdit in ("Moulin", "Gueux", "scolaire", "mairie", "Synorix Test BTP", "test@example.com"):
        assert interdit not in texte


def test_retirer_une_personne_de_l_equipe_laisse_une_ligne_sans_son_nom(client, db_session, test_org):
    from models.team_member import TeamMember
    db_session.add_all([TeamMember(id="m-1", organization_id=test_org.id, name="Karim Benali", role="Conducteur"),
                        Organization(id="org-autre", name="Autre")])
    db_session.commit()
    db_session.add(TeamMember(id="m-autre", organization_id="org-autre", name="Paul Martin", role="Chef"))
    db_session.commit()
    assert client.delete("/api/users/team/m-autre").status_code == 404       # d'une autre entreprise : rien
    assert client.delete("/api/users/team/inconnu").status_code == 404
    assert _gestes() == []
    assert client.delete("/api/users/team/m-1").status_code == 204
    assert _gestes() == [("objet.efface", test_org.id, "membre", "m-1")]
    assert "Benali" not in je.chemin().read_text() and "Conducteur" not in je.chemin().read_text()


# ── Le compte : suppression immédiate, programmée, retirée ────────────────────────────────────────────────────────

def test_suppression_immediate_du_compte(client, test_user, poser, db_session):
    poser(FauxFournisseur())
    assert client.delete("/api/users/me").json()["deleted"] is True
    assert _gestes() == [("compte.supprime", "org-test-1", None, None)]


def test_suppression_programmee_puis_annulee_par_le_client(client, abonne, poser, db_session):
    poser(FauxFournisseur([ACTIF]))
    assert client.delete("/api/users/me").json()["deleted"] is False
    lignes, _ = je.lire()
    assert [ligne["evenement"] for ligne in lignes] == ["compte.demande"]
    assert lignes[0]["organisation"] == "org-test-1"
    assert lignes[0]["echeance"] == "2030-03-14T10:00:00Z"             # fin de la période payée
    assert lignes[0]["abonnements"] == ["sub_invente"]                # ce que la demande a mis en arrêt
    assert client.delete("/api/users/me").json()["deleted"] is False  # redemandée : même réponse, pas de 2e ligne
    assert len(je.lire()[0]) == 1
    assert client.post("/api/users/me/annuler-suppression").status_code == 200
    assert [g[0] for g in _gestes()] == ["compte.demande", "compte.demande_retiree"]


def test_echec_du_fournisseur_rien_au_journal(client, abonne, poser, db_session):
    poser(FauxFournisseur([ACTIF], panne=True))
    assert client.delete("/api/users/me").status_code == 502
    assert _gestes() == []


def test_demande_retiree_par_une_reprise_dans_le_portail(client, abonne, poser, db_session):
    f = FauxFournisseur([ACTIF])
    poser(f)
    client.delete("/api/users/me")
    f.abonnements = [dict(ACTIF, cancel_at_period_end=False)]
    _webhook(client, "customer.subscription.updated",
             {"id": "sub_invente", "customer": "cus_invente", "status": "active", "cancel_at_period_end": False})
    assert [g[0] for g in _gestes()] == ["compte.demande", "compte.demande_retiree"]


def test_echeance_au_webhook_le_compte_est_supprime(client, abonne, poser, db_session):
    f = FauxFournisseur([ACTIF])
    poser(f)
    client.delete("/api/users/me")
    f.abonnements = [dict(ACTIF, status="canceled")]
    _webhook(client, "customer.subscription.deleted", {"id": "sub_invente", "customer": "cus_invente"})
    assert [g[0] for g in _gestes()] == ["compte.demande", "compte.supprime"]
    _webhook(client, "customer.subscription.deleted", {"id": "sub_invente", "customer": "cus_invente"})   # rejoué
    assert len(_gestes()) == 2


def test_filet_quotidien_supprime_ou_retire_et_le_dit_au_journal(client, abonne, poser, db_session):
    from services import resiliation_compte
    f = FauxFournisseur([ACTIF])
    poser(f)
    client.delete("/api/users/me")
    # L'abonnement renouvelle de nouveau (reprise dont l'événement s'est perdu) : la demande échue est retirée.
    f.abonnements = [dict(ACTIF, cancel_at_period_end=False)]
    assert resiliation_compte.executer_suppressions_echues(db_session, maintenant=datetime(2030, 3, 15)) == 0
    assert [g[0] for g in _gestes()] == ["compte.demande", "compte.demande_retiree"]
    # Nouvelle demande, puis l'échéance passe sans webhook : le filet supprime.
    f.abonnements = [dict(ACTIF)]
    client.delete("/api/users/me")
    f.abonnements = [dict(ACTIF, status="canceled")]
    assert resiliation_compte.executer_suppressions_echues(db_session, maintenant=datetime(2030, 3, 15)) == 1
    assert [g[0] for g in _gestes()] == ["compte.demande", "compte.demande_retiree", "compte.demande",
                                         "compte.supprime"]


def test_la_base_refuse_la_suppression_rien_au_journal(client, test_user, poser, db_session, monkeypatch):
    from services import suppression_compte

    def refus(db, org_id):
        raise RuntimeError("la base refuse")
    poser(FauxFournisseur())
    monkeypatch.setattr(suppression_compte, "supprimer_organisation", refus)
    assert client.delete("/api/users/me").status_code == 500
    assert _gestes() == []
    assert db_session.get(Organization, "org-test-1") is not None


def test_la_ligne_est_ecrite_avant_les_fichiers_et_avant_clerk(client, test_user, poser, db_session, monkeypatch):
    """Si la purge des fichiers ou Clerk casse après le commit, la suppression est acquise : la ligne doit déjà être
    sur le disque."""
    from services import suppression_compte
    vues = []
    poser(FauxFournisseur())
    monkeypatch.setattr(suppression_compte, "purger_fichiers", lambda *a, **k: vues.append(list(_gestes())))
    client.delete("/api/users/me")
    assert vues == [[("compte.supprime", "org-test-1", None, None)]]


# ── Garde : un nouvel endroit qui efface doit passer par le journal ───────────────────────────────────────────────

def test_tout_fichier_qui_met_a_la_corbeille_ou_touche_a_la_demande_ecrit_au_journal():
    """Liste fermée, lue dans le code : un nouveau fichier qui pose `deleted_at`, pose ou retire
    `suppression_prevue_le`, ou supprime une organisation, sans écrire au journal des effacements, fait échouer ce
    test. Y ajouter le fichier ici seulement s'il n'efface rien (dire pourquoi)."""
    motif = re.compile(r"\.deleted_at\s*=[^=]|suppression_prevue_le\s*=[^=]|supprimer_organisation\(db")
    sans_journal = {
        "services/suppression_compte.py",        # définit supprimer_organisation ; l'appelant écrit la ligne
        "services/rejeu_effacements.py",         # écrit ses lignes par l'alias `je.inscrire` (test_rejeu_effacements)
    }
    fautifs = []
    for dossier in ("routers", "services", "tasks"):
        for fichier in sorted((BACKEND / dossier).rglob("*.py")):
            relatif = fichier.relative_to(BACKEND).as_posix()
            texte = fichier.read_text(encoding="utf-8")
            if motif.search(texte) and relatif not in sans_journal and "journal_effacements.inscrire(" not in texte:
                fautifs.append(relatif)
    assert fautifs == []


@pytest.mark.parametrize("fichier, appels", [
    ("routers/projects.py", 2), ("routers/documents.py", 2), ("routers/references.py", 2),
    ("routers/qualifications.py", 1), ("routers/users.py", 3), ("routers/stripe_billing.py", 1),
    ("services/resiliation_compte.py", 2),
])
def test_nombre_d_ecritures_au_journal_par_fichier(fichier, appels):
    """Autant d'écritures que de gestes dans le fichier (relu le 20/12/2026) : en retirer une se voit ici."""
    assert (BACKEND / fichier).read_text(encoding="utf-8").count("journal_effacements.inscrire(") == appels
