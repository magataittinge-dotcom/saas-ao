"""Après une restauration, le rejeu refait les effacements notés au journal hors base (audit de décembre, point 20).

« Restaurer », ici : remettre à la main la base dans l'état d'avant le geste (le compte recréé, la date retirée, la
corbeille vidée…), comme le ferait une sauvegarde plus ancienne que lui. Le vrai aller-retour `pg_dump` puis
`pg_restore` est dans tests/test_rejeu_effacements_postgres.py. Faux fournisseur de paiement et faux Clerk : aucun
appel réel."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event

from models.audit_log import AuditLog
from models.document import Document
from models.organization import Organization
from models.project import Project
from models.qualification import Qualification
from models.reference import Reference
from models.team_member import TeamMember
from models.user import User
from services import journal_effacements as je
from services import rejeu_effacements, resiliation_compte
from tests.test_suppression_programmee_d23 import ACTIF, FauxClerk, FauxFournisseur, _webhook, abonne, poser  # noqa: F401

BACKEND = Path(__file__).resolve().parents[1]
ORG = "org-test-1"


def _evenements() -> list[str]:
    lignes, illisibles = je.lire()
    assert illisibles == 0
    return [ligne["evenement"] for ligne in lignes]


def _compte(db, org_id, *, clerk=None, cree=datetime(2026, 1, 5, 9, 0), prevue=None):
    """Un compte avec une personne nommée et un AO au titre parlant : rien de cela ne doit sortir du rejeu."""
    db.add(Organization(id=org_id, name="Maçonnerie Dupont et Fils", created_at=cree, suppression_prevue_le=prevue))
    db.commit()
    db.add_all([User(id=f"u-{org_id}", email=f"jean.dupont@{org_id}.invalid", name="Jean Dupont",
                     organization_id=org_id, clerk_id=clerk),
                Project(id=f"p-{org_id}", organization_id=org_id, name="Groupe scolaire Jules Ferry",
                        created_at=cree)])
    db.commit()


def _fichiers(racine: Path, org_id: str) -> list[Path]:
    chemins = [racine / "organizations" / org_id / "kbis.pdf", racine / "projects" / f"p-{org_id}" / "dce.pdf"]
    for chemin in chemins:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(b"%PDF")
    return chemins


# ── Un compte supprimé, revenu avec la sauvegarde ─────────────────────────────────────────────────────────────────

def test_compte_supprime_revenu_simulation_puis_rejeu(client, test_user, poser, db_session, tmp_path, monkeypatch):
    import routers.users as ru
    racine = tmp_path / "uploads"
    monkeypatch.setattr(ru, "UPLOADS_ROOT", racine)
    clerk = poser(FauxFournisseur())
    db_session.get(User, test_user.id).clerk_id = "user_clerk_invente"
    db_session.add(Project(id=f"p-{ORG}", organization_id=ORG, name="Groupe scolaire Jules Ferry"))
    db_session.commit()
    _fichiers(racine, ORG)
    assert client.delete("/api/users/me").json()["deleted"] is True
    assert _evenements() == ["compte.supprime"] and len(clerk.appels) == 1
    db_session.expire_all()
    assert db_session.get(Organization, ORG) is None

    # La sauvegarde, plus ancienne que la suppression, est restaurée : le compte, ses lignes et ses fichiers reviennent.
    _compte(db_session, ORG, clerk="user_clerk_invente")
    fichiers = _fichiers(racine, ORG)

    bilan = rejeu_effacements.rejouer(db_session)                      # simulation
    assert bilan.applique is False and bilan.comptes_a_supprimer == [ORG] and bilan.a_faire == 1
    db_session.expire_all()
    assert db_session.get(Organization, ORG) is not None and all(f.exists() for f in fichiers)
    assert _evenements() == ["compte.supprime"] and len(clerk.appels) == 1

    bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=racine)
    assert bilan.applique is True and bilan.comptes_a_supprimer == [ORG] and bilan.erreurs == []
    db_session.expire_all()
    assert db_session.get(Organization, ORG) is None
    assert db_session.query(User).count() == 0 and db_session.query(Project).count() == 0
    assert not any(f.exists() for f in fichiers)
    assert clerk.appels[-1].endswith("/users/user_clerk_invente") and len(clerk.appels) == 2
    assert _evenements() == ["compte.supprime", "compte.supprime"]     # la ligne neuve, datée du rejeu

    assert rejeu_effacements.rejouer(db_session, appliquer=True, racine=racine).a_faire == 0     # rien au 2e passage
    assert len(_evenements()) == 2


def test_un_compte_supprime_emporte_ses_objets_ils_ne_sont_pas_comptes_a_part(db_session, tmp_path):
    _compte(db_session, "org-a")
    db_session.add(TeamMember(id="m-org-a", organization_id="org-a", name="Karim Benali", role="Conducteur"))
    db_session.commit()
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-org-a", quand=datetime(2026, 6, 1))
    je.inscrire(je.OBJET_EFFACE, "org-a", type_objet="membre", objet="m-org-a", quand=datetime(2026, 6, 1))
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 6, 2))
    for appliquer in (False, True):                                     # en simulation aussi : un seul geste annoncé
        bilan = rejeu_effacements.rejouer(db_session, appliquer=appliquer, racine=tmp_path)
        assert bilan.comptes_a_supprimer == ["org-a"] and bilan.a_faire == 1 and bilan.erreurs == []
        assert bilan.a_remettre_a_la_corbeille == [] and bilan.a_effacer_de_nouveau == []
    assert db_session.query(Project).count() == 0 and db_session.query(TeamMember).count() == 0


def test_un_compte_cree_apres_sa_suppression_au_journal_n_est_jamais_supprime(db_session, tmp_path):
    _compte(db_session, "org-a", cree=datetime(2026, 7, 1))
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 6, 1))
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path)
    assert bilan.comptes_a_supprimer == [] and bilan.a_faire == 0
    assert bilan.a_regarder == ["compte org-a créé après sa suppression au journal"]
    assert db_session.get(Organization, "org-a") is not None and db_session.query(Project).count() == 1


def test_un_compte_supprime_dans_la_seconde_de_sa_creation_est_supprime_de_nouveau(db_session, tmp_path):
    """Le journal note à la seconde, la base à la microseconde : ce compte n'est pas « créé après sa suppression »."""
    _compte(db_session, "org-a", cree=datetime(2026, 6, 1, 10, 0, 0, 700_000))
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 6, 1, 10, 0, 0, 900_000))
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path)
    assert bilan.comptes_a_supprimer == ["org-a"] and bilan.a_regarder == [] and bilan.erreurs == []
    db_session.expire_all()
    assert db_session.get(Organization, "org-a") is None


AVANT, SUPPRIME_LE, APRES = datetime(2026, 5, 20, 9, 0), datetime(2026, 6, 1, 10, 0), datetime(2026, 6, 2, 9, 0)


@pytest.mark.parametrize("trace,garde", [
    (lambda: AuditLog(user_id="u-org-a", organization_id="org-a", action="document.upload", created_at=APRES), True),
    (lambda: AuditLog(user_id="u-org-a", organization_id="org-a", action="compte.relie", created_at=APRES), True),
    (lambda: Project(id="p-neuf", organization_id="org-a", name="AO", created_at=APRES), True),
    (lambda: AuditLog(user_id="u-org-a", organization_id="org-a", action="document.upload", created_at=AVANT), False),
    (lambda: AuditLog(user_id="u-org-a", organization_id="org-a", action="document.upload",
                      created_at=SUPPRIME_LE.replace(microsecond=400_000)), False),
    (lambda: AuditLog(user_id=None, organization_id="org-a", action="tache", created_at=APRES), False),
    (lambda: AuditLog(user_id="u-org-b", organization_id="org-b", action="document.upload", created_at=APRES), False),
], ids=["geste d'une personne après", "reconnexion après", "AO créé après", "geste d'avant, revenu avec la sauvegarde",
        "geste dans la seconde de la suppression", "tâche automatique après", "geste dans un autre compte"])
def test_un_compte_revenu_ou_quelqu_un_a_travaille_depuis_n_est_pas_supprime(db_session, tmp_path, trace, garde):
    """Service rouvert avant le rejeu : la personne, réinscrite avec la même adresse, a retrouvé son ancien compte et
    y travaille. Le supprimer effacerait son travail : à l'exploitant de voir avec elle."""
    _compte(db_session, "org-a", cree=AVANT)
    _compte(db_session, "org-b", cree=AVANT)
    db_session.add(trace())
    db_session.commit()
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=SUPPRIME_LE)
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path)
    attendu = ["compte org-a utilisé depuis sa suppression au journal"] if garde else []
    assert bilan.a_regarder == attendu and bilan.erreurs == []
    assert bilan.comptes_a_supprimer == ([] if garde else ["org-a"])
    db_session.expire_all()
    assert (db_session.get(Organization, "org-a") is not None) is garde
    assert db_session.get(Organization, "org-b") is not None


@pytest.mark.parametrize("prevue", [None, datetime(2026, 5, 31)], ids=["sans demande", "demande encore en base"])
def test_un_compte_que_son_client_garde_n_est_plus_signale_ni_efface(db_session, tmp_path, prevue):
    """L'exploitant a vu avec la personne : elle garde son compte. La demande de suppression encore en base part aussi,
    sinon la tâche quotidienne effacerait le compte à sa place."""
    _compte(db_session, "org-a", cree=AVANT, prevue=prevue)
    db_session.add(AuditLog(user_id="u-org-a", organization_id="org-a", action="compte.relie", created_at=APRES))
    db_session.commit()
    je.inscrire(je.COMPTE_DEMANDE, "org-a", echeance=datetime(2026, 5, 31), quand=datetime(2026, 5, 25))
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=SUPPRIME_LE)
    assert rejeu_effacements.garder(db_session, "org-a") is True
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path)
    assert bilan.a_regarder == [] and bilan.comptes_a_supprimer == [] and bilan.demandes_a_reposer == []
    assert bilan.demandes_a_retirer == (["org-a"] if prevue else [])
    db_session.expire_all()
    assert db_session.get(Organization, "org-a").suppression_prevue_le is None
    assert rejeu_effacements.rejouer(db_session).a_faire == 0


def test_garder_un_compte_inconnu_n_ecrit_rien(db_session):
    assert rejeu_effacements.garder(db_session, "org-inconnue") is False
    assert je.lire() == ([], 0)


def test_un_compte_absent_de_la_base_ne_demande_rien(db_session):
    je.inscrire(je.COMPTE_SUPPRIME, "org-partie", quand=datetime(2026, 6, 1))
    je.inscrire(je.OBJET_SUPPRIME, "org-partie", type_objet="projet", objet="p-parti", quand=datetime(2026, 5, 1))
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_faire == 0 and bilan.a_regarder == [] and bilan.lignes == 2


# ── La suppression programmée ─────────────────────────────────────────────────────────────────────────────────────

def test_demande_revenue_absente_reposee_avec_son_echeance_et_ses_abonnements(client, abonne, poser, db_session):
    f = FauxFournisseur([ACTIF])
    poser(f)
    assert client.delete("/api/users/me").json()["deleted"] is False
    db_session.expire_all()
    org = db_session.get(Organization, ORG)
    echeance = org.suppression_prevue_le
    assert echeance is not None

    # Sauvegarde d'avant la demande : ni la date, ni la trace de ce que la demande avait arrêté.
    org.suppression_prevue_le = None
    db_session.query(AuditLog).delete()
    db_session.commit()

    assert rejeu_effacements.rejouer(db_session).demandes_a_reposer == [ORG]
    db_session.expire_all()
    assert db_session.get(Organization, ORG).suppression_prevue_le is None                       # simulation
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.demandes_a_reposer == [ORG] and bilan.erreurs == []
    db_session.expire_all()
    org = db_session.get(Organization, ORG)
    assert org.suppression_prevue_le == echeance
    assert resiliation_compte.abonnements_arretes_par_la_demande(db_session, org) == ["sub_invente"]
    assert f.resilies == [("sub_invente", True)]                      # rien redemandé au fournisseur de paiement
    assert _evenements() == ["compte.demande", "compte.demande"]
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_faire == 0

    # « Annuler la suppression » reprend bien l'abonnement que la demande avait arrêté.
    assert client.post("/api/users/me/annuler-suppression").json()["abonnement_repris"] is True
    assert f.repris == ["sub_invente"]


def test_demande_revenue_a_une_autre_date_reposee_a_la_bonne(db_session):
    """Demandée, annulée, redemandée après la sauvegarde : la base restaurée porte la première date."""
    premiere, seconde = datetime(2027, 1, 10, 8, 0), datetime(2027, 2, 10, 8, 0)
    _compte(db_session, "org-a", prevue=premiere)
    je.inscrire(je.COMPTE_DEMANDE, "org-a", echeance=premiere, abonnements=["sub_1"], quand=datetime(2026, 12, 1))
    je.inscrire(je.COMPTE_DEMANDE_RETIREE, "org-a", quand=datetime(2026, 12, 5))
    je.inscrire(je.COMPTE_DEMANDE, "org-a", echeance=seconde, abonnements=["sub_2"], quand=datetime(2026, 12, 9))
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.demandes_a_reposer == ["org-a"] and bilan.demandes_a_retirer == []
    db_session.expire_all()
    org = db_session.get(Organization, "org-a")
    assert org.suppression_prevue_le == seconde
    assert resiliation_compte.abonnements_arretes_par_la_demande(db_session, org) == ["sub_2"]
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_faire == 0


def test_demande_a_la_bonne_date_rien_a_faire_meme_avec_des_microsecondes_en_base(db_session):
    """Le journal est à la seconde ; la date de repli de la base (« dans 31 jours ») porte des microsecondes."""
    _compte(db_session, "org-a", prevue=datetime(2027, 1, 10, 8, 0, 0, 123456))
    je.inscrire(je.COMPTE_DEMANDE, "org-a", echeance=datetime(2027, 1, 10, 8, 0, 0, 123456), abonnements=[])
    assert rejeu_effacements.rejouer(db_session).a_faire == 0


def test_demande_sans_echeance_lisible_a_regarder(db_session):
    _compte(db_session, "org-a")
    je.chemin().parent.mkdir(parents=True, exist_ok=True)
    je.chemin().write_text(json.dumps({"v": 1, "quand": "2026-12-01T08:00:00Z", "evenement": "compte.demande",
                                       "organisation": "org-a", "echeance": None, "abonnements": []}) + "\n")
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_faire == 0 and bilan.a_regarder == ["compte org-a : suppression programmée sans échéance lisible"]
    assert db_session.get(Organization, "org-a").suppression_prevue_le is None


def _demande_annulee_puis_sauvegarde_d_avant_l_annulation(client, db_session, f):
    """Le client demande la suppression, puis l'annule ; la sauvegarde restaurée date d'entre les deux."""
    assert client.delete("/api/users/me").json()["deleted"] is False
    db_session.expire_all()
    echeance = db_session.get(Organization, ORG).suppression_prevue_le
    assert client.post("/api/users/me/annuler-suppression").status_code == 200
    db_session.expire_all()
    org = db_session.get(Organization, ORG)
    assert org.suppression_prevue_le is None
    org.suppression_prevue_le = echeance                                # la sauvegarde : demande encore posée
    db_session.query(AuditLog).filter(AuditLog.action == resiliation_compte.ACTION_RETRAIT).delete()
    db_session.commit()
    f.abonnements = [dict(ACTIF, status="canceled")]                    # des mois plus tard, l'abonnement s'arrête


def test_temoin_sans_rejeu_une_demande_annulee_revenue_efface_le_compte(client, abonne, poser, db_session):
    """Le danger que le rejeu ferme : la demande annulée revient avec la sauvegarde, et la fin de l'abonnement
    efface le compte d'un client qui avait changé d'avis."""
    f = FauxFournisseur([ACTIF])
    poser(f)
    _demande_annulee_puis_sauvegarde_d_avant_l_annulation(client, db_session, f)
    _webhook(client, "customer.subscription.deleted", {"id": "sub_invente", "customer": "cus_invente"})
    db_session.expire_all()
    assert db_session.get(Organization, ORG) is None


def test_demande_annulee_revenue_retiree_le_compte_survit_a_la_fin_de_l_abonnement(client, abonne, poser, db_session):
    f = FauxFournisseur([ACTIF])
    poser(f)
    _demande_annulee_puis_sauvegarde_d_avant_l_annulation(client, db_session, f)
    assert rejeu_effacements.rejouer(db_session).demandes_a_retirer == [ORG]
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.demandes_a_retirer == [ORG] and bilan.erreurs == []
    db_session.expire_all()
    assert db_session.get(Organization, ORG).suppression_prevue_le is None
    retrait = db_session.query(AuditLog).filter(AuditLog.action == resiliation_compte.ACTION_RETRAIT).one()
    assert retrait.extra == {"raison": "rejeu"}
    assert _evenements() == ["compte.demande", "compte.demande_retiree", "compte.demande_retiree"]
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_faire == 0                    # rien au 2e passage

    _webhook(client, "customer.subscription.deleted", {"id": "sub_invente", "customer": "cus_invente"})
    db_session.expire_all()
    assert db_session.get(Organization, ORG) is not None                # le compte est toujours là
    assert db_session.get(Project, "p-d23") is not None


# ── La corbeille et l'équipe ──────────────────────────────────────────────────────────────────────────────────────

def _semer_objets(db, org_id):
    db.add_all([
        Project(id="p-1", organization_id=org_id, name="Groupe scolaire Jules Ferry"),
        Document(id="d-1", organization_id=org_id, type="urssaf", file_url="x", file_name="x.pdf", status="valid"),
        Reference(id="r-1", organization_id=org_id, intitule="Mairie de Gueux"),
        Qualification(id="q-1", organization_id=org_id, famille="qualification", intitule="Qualibat 2111"),
        TeamMember(id="m-1", organization_id=org_id, name="Karim Benali", role="Conducteur de travaux"),
    ])
    db.commit()


_A_CORBEILLE = (("projet", Project, "p-1", "projects"), ("document", Document, "d-1", "documents"),
                ("reference", Reference, "r-1", "references"), ("qualification", Qualification, "q-1", "qualifications"))


def test_les_quatre_types_retournent_a_la_corbeille_a_leur_date_d_origine(client, db_session, test_org):
    _semer_objets(db_session, test_org.id)
    for _, _, ident, route in _A_CORBEILLE:
        assert client.delete(f"/api/{route}/{ident}").status_code == 204
    db_session.expire_all()
    dates = {ident: db_session.get(modele, ident).deleted_at for _, modele, ident, _ in _A_CORBEILLE}
    assert all(dates.values())
    for _, modele, ident, _ in _A_CORBEILLE:                            # la sauvegarde d'avant : rien à la corbeille
        db_session.get(modele, ident).deleted_at = None
    db_session.commit()

    attendu = [(nom, ident) for nom, _, ident, _ in _A_CORBEILLE]
    assert rejeu_effacements.rejouer(db_session).a_remettre_a_la_corbeille == attendu
    db_session.expire_all()
    assert db_session.get(Project, "p-1").deleted_at is None            # simulation
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_remettre_a_la_corbeille == attendu and bilan.erreurs == []
    db_session.expire_all()
    for _, modele, ident, _ in _A_CORBEILLE:
        # À la seconde : le délai de 30 jours de la purge court depuis le vrai jour de la suppression.
        assert db_session.get(modele, ident).deleted_at == dates[ident].replace(microsecond=0)
    assert [p["id"] for p in client.get("/api/projects").json()] == []
    assert _evenements() == ["objet.supprime"] * 8
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_faire == 0


def test_ce_que_le_client_a_ressorti_de_la_corbeille_en_ressort(client, db_session, test_org):
    _semer_objets(db_session, test_org.id)
    avec_retour = [ligne for ligne in _A_CORBEILLE if ligne[0] != "qualification"]     # pas de route de retour
    for _, _, ident, route in avec_retour:
        assert client.delete(f"/api/{route}/{ident}").status_code == 204
        assert client.post(f"/api/{route}/{ident}/restore").status_code == 200
    for _, modele, ident, _ in avec_retour:                             # la sauvegarde d'entre les deux gestes
        db_session.get(modele, ident).deleted_at = datetime(2026, 12, 1)
    db_session.commit()
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_sortir_de_la_corbeille == [(nom, ident) for nom, _, ident, _ in avec_retour]
    db_session.expire_all()
    assert all(db_session.get(modele, ident).deleted_at is None for _, modele, ident, _ in avec_retour)
    assert _evenements()[-3:] == ["objet.restaure"] * 3
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_faire == 0


def test_personne_retiree_de_l_equipe_revenue_est_retiree_de_nouveau(client, db_session, test_org):
    _semer_objets(db_session, test_org.id)
    assert client.delete("/api/users/team/m-1").status_code == 204
    db_session.add(TeamMember(id="m-1", organization_id=test_org.id, name="Karim Benali", role="Conducteur"))
    db_session.commit()                                                 # la sauvegarde la fait revenir

    assert rejeu_effacements.rejouer(db_session).a_effacer_de_nouveau == [("membre", "m-1")]
    assert db_session.query(TeamMember).count() == 1                    # simulation
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_effacer_de_nouveau == [("membre", "m-1")] and bilan.erreurs == []
    assert db_session.query(TeamMember).count() == 0
    assert _evenements() == ["objet.efface", "objet.efface"]
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_faire == 0
    assert client.get("/api/users/team").json() == []


def test_le_dernier_geste_gagne_meme_quand_les_lignes_sont_dans_le_desordre(db_session):
    """Des lignes ajoutées après coup (`fusionner`) ne sont pas à leur place dans le fichier : c'est la date qui
    range."""
    _compte(db_session, "org-a", prevue=datetime(2027, 1, 10))
    db_session.add_all([Project(id="p-dedans", organization_id="org-a", name="AO", deleted_at=datetime(2026, 11, 1)),
                        Project(id="p-dehors", organization_id="org-a", name="AO")])
    db_session.commit()
    t1, t2, t3 = datetime(2026, 12, 1), datetime(2026, 12, 2), datetime(2026, 12, 3)
    je.inscrire(je.OBJET_RESTAURE, "org-a", type_objet="projet", objet="p-dedans", quand=t2)     # écrit avant…
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-dedans", quand=t1)     # …le geste d'avant
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-dehors", quand=t3)
    je.inscrire(je.OBJET_RESTAURE, "org-a", type_objet="projet", objet="p-dehors", quand=t2)
    je.inscrire(je.COMPTE_DEMANDE_RETIREE, "org-a", quand=t2)
    je.inscrire(je.COMPTE_DEMANDE, "org-a", echeance=datetime(2027, 1, 10), quand=t1)
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_sortir_de_la_corbeille == [("projet", "p-dedans")]
    assert bilan.a_remettre_a_la_corbeille == [("projet", "p-dehors")]
    assert bilan.demandes_a_retirer == ["org-a"] and bilan.demandes_a_reposer == []
    db_session.expire_all()
    assert db_session.get(Project, "p-dedans").deleted_at is None
    assert db_session.get(Project, "p-dehors").deleted_at == t3
    assert db_session.get(Organization, "org-a").suppression_prevue_le is None


def test_une_ligne_qui_designe_l_objet_d_une_autre_organisation_ne_touche_a_rien(db_session):
    """Défense en profondeur : une ligne fausse (collée à la main, par exemple) ne peut rien faire à l'objet d'un
    autre client."""
    _compte(db_session, "org-a")
    _compte(db_session, "org-b")
    _semer_objets(db_session, "org-b")
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-1")
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="document", objet="d-1")
    je.inscrire(je.OBJET_EFFACE, "org-a", type_objet="membre", objet="m-1")
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True)
    assert bilan.a_faire == 0 and bilan.erreurs == []
    assert bilan.a_regarder == ["projet p-1 : pas dans l'organisation du journal",
                                "document d-1 : pas dans l'organisation du journal",
                                "membre m-1 : pas dans l'organisation du journal"]
    db_session.expire_all()
    assert db_session.get(Project, "p-1").deleted_at is None and db_session.get(Document, "d-1").deleted_at is None
    assert db_session.get(TeamMember, "m-1") is not None
    assert len(je.lire()[0]) == 3                                       # aucune ligne neuve


# ── Ce que le rejeu ne fait jamais ────────────────────────────────────────────────────────────────────────────────

def _tout_a_refaire(db, racine: Path) -> list[Path]:
    """Une base restaurée où les six sortes de geste sont à refaire."""
    _compte(db, "org-supprimee", clerk="user_clerk_a")
    _compte(db, "org-demande")
    _compte(db, "org-retrait", prevue=datetime(2027, 1, 10))
    _compte(db, "org-objets")
    _semer_objets(db, "org-objets")
    db.add(Project(id="p-dedans", organization_id="org-objets", name="AO", deleted_at=datetime(2026, 11, 1)))
    db.commit()
    je.inscrire(je.COMPTE_SUPPRIME, "org-supprimee", quand=datetime(2026, 12, 1))
    je.inscrire(je.COMPTE_DEMANDE, "org-demande", echeance=datetime(2027, 2, 1), abonnements=["sub_1"])
    je.inscrire(je.COMPTE_DEMANDE_RETIREE, "org-retrait")
    je.inscrire(je.OBJET_SUPPRIME, "org-objets", type_objet="projet", objet="p-1", quand=datetime(2026, 12, 2))
    je.inscrire(je.OBJET_RESTAURE, "org-objets", type_objet="projet", objet="p-dedans")
    je.inscrire(je.OBJET_EFFACE, "org-objets", type_objet="membre", objet="m-1")
    return _fichiers(racine, "org-supprimee")


def _etat(db) -> dict:
    db.expire_all()
    return {
        "comptes": sorted((o.id, o.suppression_prevue_le) for o in db.query(Organization)),
        "projets": sorted((p.id, p.deleted_at) for p in db.query(Project)),
        "equipe": sorted(m.id for m in db.query(TeamMember)),
        "personnes": db.query(User).count(), "traces": db.query(AuditLog).count(),
    }


def test_la_simulation_ne_change_rien(db_session, tmp_path, poser):
    clerk = poser(FauxFournisseur())
    fichiers = _tout_a_refaire(db_session, tmp_path)
    avant, journal = _etat(db_session), je.chemin().read_bytes()
    bilan = rejeu_effacements.rejouer(db_session, racine=tmp_path)
    assert bilan.a_faire == 6 and bilan.applique is False and bilan.erreurs == []
    assert _etat(db_session) == avant
    assert je.chemin().read_bytes() == journal
    assert all(f.exists() for f in fichiers) and clerk.appels == []


def test_le_rejeu_applique_refait_les_six_sortes_de_geste(db_session, tmp_path, poser):
    clerk = poser(FauxFournisseur())
    fichiers = _tout_a_refaire(db_session, tmp_path)
    bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path)
    assert bilan.erreurs == [] and bilan.a_regarder == []
    assert (bilan.comptes_a_supprimer, bilan.demandes_a_reposer, bilan.demandes_a_retirer) == (
        ["org-supprimee"], ["org-demande"], ["org-retrait"])
    assert (bilan.a_remettre_a_la_corbeille, bilan.a_sortir_de_la_corbeille, bilan.a_effacer_de_nouveau) == (
        [("projet", "p-1")], [("projet", "p-dedans")], [("membre", "m-1")])
    etat = _etat(db_session)
    assert etat["comptes"] == [("org-demande", datetime(2027, 2, 1)), ("org-objets", None), ("org-retrait", None)]
    assert ("p-1", datetime(2026, 12, 2)) in etat["projets"] and ("p-dedans", None) in etat["projets"]
    assert etat["equipe"] == [] and etat["personnes"] == 3
    assert not any(f.exists() for f in fichiers) and len(clerk.appels) == 1
    assert len(je.lire()[0]) == 12                                      # une ligne neuve par geste refait
    assert rejeu_effacements.rejouer(db_session, racine=tmp_path).a_faire == 0


def test_un_echec_n_arrete_pas_les_suivants_et_ne_dit_rien_de_personnel(db_session, tmp_path, poser, monkeypatch,
                                                                         caplog):
    poser(FauxFournisseur())
    _compte(db_session, "org-a")
    _compte(db_session, "org-b")
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 12, 1))
    je.inscrire(je.COMPTE_SUPPRIME, "org-b", quand=datetime(2026, 12, 1))
    vraie = resiliation_compte.executer_suppression

    def casse_pour_a(db, org_id, racine=None):
        if org_id == "org-a":
            db.query(Project).filter(Project.organization_id == org_id).delete()        # à moitié fait, non validé
            raise RuntimeError("la base refuse pour Jean Dupont <jean.dupont@org-a.invalid>")
        return vraie(db, org_id, racine=racine)
    monkeypatch.setattr(resiliation_compte, "executer_suppression", casse_pour_a)
    with caplog.at_level(logging.ERROR, logger="services.rejeu_effacements"):
        bilan = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path)
    assert bilan.erreurs == ["compte org-a (RuntimeError)"]
    assert "Dupont" not in bilan.en_texte() and "Dupont" not in caplog.text and "invalid" not in caplog.text
    assert "Rejeu des effacements : échec sur un élément (RuntimeError)" in caplog.text
    db_session.expire_all()
    assert db_session.get(Organization, "org-b") is None                # le suivant est fait
    assert db_session.get(Organization, "org-a") is not None
    assert db_session.get(Project, "p-org-a") is not None               # ce qui était à moitié fait est annulé
    assert [l["organisation"] for l in je.lire()[0]] == ["org-a", "org-b", "org-b"]


def test_le_bilan_ne_porte_que_des_identifiants(db_session, tmp_path, poser):
    poser(FauxFournisseur())
    _tout_a_refaire(db_session, tmp_path)
    for appliquer in (False, True):
        texte = rejeu_effacements.rejouer(db_session, appliquer=appliquer, racine=tmp_path).en_texte()
        for interdit in ("Dupont", "Jules Ferry", "Benali", "Gueux", "@", "Maçonnerie", "Conducteur"):
            assert interdit not in texte


def test_le_bilan_en_clair(db_session, tmp_path, poser):
    poser(FauxFournisseur())
    _tout_a_refaire(db_session, tmp_path)
    texte = rejeu_effacements.rejouer(db_session).en_texte()
    assert texte.splitlines()[:2] == ["Journal des effacements : 6 lignes lues, 0 illisibles.",
                                      "SIMULATION, rien n’est changé : 6 à refaire."]
    assert "- Comptes supprimés revenus dans la base (1) : org-supprimee" in texte
    assert "- À remettre à la corbeille (1) : projet p-1" in texte
    assert "- À effacer de nouveau (1) : membre m-1" in texte
    texte = rejeu_effacements.rejouer(db_session, appliquer=True, racine=tmp_path).en_texte()
    assert texte.splitlines()[1] == "Rejeu appliqué : 6 refaits."


def test_pas_une_requete_par_ligne_du_journal(db_session):
    """1 200 AO et 40 comptes au journal : quelques requêtes par paquets, jamais une par ligne."""
    from database import engine
    _compte(db_session, "org-a")
    db_session.bulk_save_objects([Project(id=f"p-{n:04d}", organization_id="org-a", name="AO")
                                  for n in range(1200)])
    db_session.commit()
    lignes = [{"v": 1, "quand": "2026-12-01T08:00:00Z", "evenement": "objet.supprime", "organisation": "org-a",
               "type": "projet", "objet": f"p-{n:04d}"} for n in range(1200)]
    lignes += [{"v": 1, "quand": "2026-12-01T08:00:00Z", "evenement": "compte.supprime",
                "organisation": f"org-partie-{n}"} for n in range(40)]
    je.chemin().parent.mkdir(parents=True, exist_ok=True)
    je.chemin().write_text("".join(json.dumps(ligne) + "\n" for ligne in lignes))
    requetes = []

    def compter(conn, cursor, statement, parameters, context, executemany):
        requetes.append(statement)
    event.listen(engine, "before_cursor_execute", compter)
    try:
        bilan = rejeu_effacements.rejouer(db_session)
    finally:
        event.remove(engine, "before_cursor_execute", compter)
    assert len(bilan.a_remettre_a_la_corbeille) == 1200 and bilan.lignes == 1240
    assert len(requetes) <= 6, requetes


# ── La surveillance quotidienne ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def messages(monkeypatch):
    from services import alertes_exploitant
    partis = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: partis.append((sujet, corps)) or True)
    return partis


def test_surveillance_en_marche_normale_personne_n_est_derange(client, db_session, test_org, messages, caplog):
    _semer_objets(db_session, test_org.id)
    client.delete("/api/projects/p-1")
    client.delete("/api/documents/d-1")
    client.post("/api/documents/d-1/restore")
    client.delete("/api/users/team/m-1")
    with caplog.at_level(logging.ERROR):
        bilan = rejeu_effacements.surveiller(db_session)
    assert bilan.a_faire == 0 and bilan.lignes == 4
    assert messages == [] and "ALERTE" not in caplog.text


def test_surveillance_une_base_restauree_sans_rejeu_alerte_sans_rien_refaire(db_session, tmp_path, poser, messages,
                                                                               caplog):
    poser(FauxFournisseur())
    _tout_a_refaire(db_session, tmp_path)
    messages.clear()                                                    # les copies des gestes de compte
    avant = _etat(db_session)
    with caplog.at_level(logging.ERROR, logger="services.rejeu_effacements"):
        bilan = rejeu_effacements.surveiller(db_session)
    assert bilan.a_faire == 6 and bilan.applique is False
    assert _etat(db_session) == avant                                   # rien n'est refait d'office
    assert "ALERTE effacements : 6 à refaire, 0 à regarder, 0 lignes illisibles" in caplog.text
    assert len(messages) == 1
    sujet, corps = messages[0]
    assert "journal des effacements" in sujet
    assert "BACKUP_RECOVERY.md" in corps and "SIMULATION" in corps and "org-supprimee" in corps
    assert "Dupont" not in corps and "Benali" not in corps and "Dupont" not in caplog.text


def test_surveillance_une_ligne_illisible_est_signalee(db_session, messages, caplog):
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-1")
    with open(je.chemin(), "a", encoding="utf-8") as f:
        f.write('{"v":1,"quand":"2026-12-20T10:00:00Z","evenement":"compte.sup\n')
    with caplog.at_level(logging.ERROR, logger="services.rejeu_effacements"):
        bilan = rejeu_effacements.surveiller(db_session)
    assert bilan.a_faire == 0 and bilan.illisibles == 1
    assert "ALERTE effacements : 0 à refaire, 0 à regarder, 1 lignes illisibles" in caplog.text
    assert len(messages) == 1 and "1 illisibles" in messages[0][1]


def test_surveillance_une_ligne_qui_ne_colle_pas_a_la_base_est_signalee(db_session, messages, caplog):
    """Personne ne lit la sortie de la commande tous les jours : ce qu'elle laisse « à regarder » revient par e-mail
    jusqu'à ce que l'exploitant ait tranché."""
    _compte(db_session, "org-a", cree=datetime(2026, 7, 1))
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 6, 1))
    messages.clear()
    with caplog.at_level(logging.ERROR, logger="services.rejeu_effacements"):
        rejeu_effacements.surveiller(db_session)
    assert "ALERTE effacements : 0 à refaire, 1 à regarder, 0 lignes illisibles" in caplog.text
    assert len(messages) == 1 and "compte org-a créé après sa suppression au journal" in messages[0][1]


def test_l_entretien_quotidien_elague_puis_surveille(db_session, messages):
    from tasks.suppression_comptes import entretenir_le_journal
    vieux = datetime.utcnow() - timedelta(days=je.JOURS_DE_CONSERVATION + 2)
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-vieux", quand=vieux)
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-recent")
    entretenir_le_journal(db_session)
    assert [ligne["objet"] for ligne in je.lire()[0]] == ["p-recent"]
    assert messages == []


def test_l_entretien_quotidien_ne_fait_jamais_echouer_le_filet_des_suppressions(db_session, monkeypatch, caplog):
    from tasks import suppression_comptes

    def casse(db):
        raise RuntimeError("base injoignable pour jean.dupont@exemple.invalid")
    monkeypatch.setattr(rejeu_effacements, "surveiller", casse)
    with caplog.at_level(logging.ERROR, logger="tasks.suppression_comptes"):
        suppression_comptes.entretenir_le_journal(db_session)            # ne lève pas
    assert "ALERTE journal des effacements : entretien quotidien en échec (RuntimeError)" in caplog.text
    assert "dupont" not in caplog.text


def test_la_tache_quotidienne_fait_les_deux(client, abonne, poser, db_session, messages):
    """Le filet des suppressions échues, puis l'entretien du journal, dans le même passage du beat."""
    from tasks.suppression_comptes import executer_suppressions_echues_tache
    f = FauxFournisseur([ACTIF])
    poser(f)
    client.delete("/api/users/me")                                      # demande programmée
    org = db_session.get(Organization, ORG)
    org.suppression_prevue_le = datetime.utcnow() - timedelta(days=1)   # son échéance est passée
    db_session.commit()
    f.abonnements = [dict(ACTIF, status="canceled")]
    vieux = datetime.utcnow() - timedelta(days=je.JOURS_DE_CONSERVATION + 2)
    je.inscrire(je.OBJET_SUPPRIME, "org-partie", type_objet="projet", objet="p-vieux", quand=vieux)
    assert executer_suppressions_echues_tache() == 1
    db_session.expire_all()
    assert db_session.get(Organization, ORG) is None
    lignes = je.lire()[0]
    assert [ligne["evenement"] for ligne in lignes] == ["compte.demande", "compte.supprime"]     # la vieille est partie
    assert not any("demande un regard" in sujet for sujet, _ in messages)


# ── La commande ───────────────────────────────────────────────────────────────────────────────────────────────────

def _commande(*arguments) -> int:
    sys.path.insert(0, str(BACKEND / "scripts"))
    try:
        import rejouer_effacements
        return rejouer_effacements.main(list(arguments))
    finally:
        sys.path.remove(str(BACKEND / "scripts"))


def test_ce_que_dit_la_procedure_existe(capsys):
    """docs/BACKUP_RECOVERY.md se lit pendant une panne, et les messages y renvoient : une option renommée ou un titre
    changé d'un seul côté se paierait ce jour-là."""
    procedure = (Path(__file__).resolve().parents[2] / "docs" / "BACKUP_RECOVERY.md").read_text(encoding="utf-8")
    rejeu = procedure[procedure.index("### 3.3 Rejouer les effacements"):procedure.index("### 3.4 ")]
    assert "**Ce que la commande laisse**" in rejeu
    options = set(re.findall(r"--(?:ajouter|appliquer|garder)", rejeu))
    assert options == {"--ajouter", "--appliquer", "--garder"}
    with pytest.raises(SystemExit) as fin:
        _commande("--help")
    aide = capsys.readouterr().out
    assert fin.value.code == 0 and all(option in aide for option in options)
    appels = [ligne for ligne in procedure.splitlines() if "rejouer_effacements.py" in ligne and ligne.startswith("S ")]
    assert len(appels) == 4 and all(ligne.startswith("S $V/python scripts/rejouer_effacements.py") for ligne in appels)
    for mots in ("utilisé depuis sa suppression", "créé après sa suppression", "sans échéance lisible",
                 "pas dans l'organisation du journal"):
        assert mots in rejeu and mots in Path(rejeu_effacements.__file__).read_text(encoding="utf-8"), mots


def test_commande_rien_a_refaire_code_0(capsys):
    assert _commande() == 0
    assert "0 lignes lues" in capsys.readouterr().out


def test_commande_simulation_code_1_puis_appliquer_code_0(db_session, poser, capsys, monkeypatch, tmp_path):
    from services import file_storage
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path / "uploads")
    poser(FauxFournisseur())
    _compte(db_session, "org-a")
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 12, 1))
    assert _commande() == 1
    sortie = capsys.readouterr().out
    assert "SIMULATION" in sortie and "org-a" in sortie and "Dupont" not in sortie
    db_session.expire_all()
    assert db_session.get(Organization, "org-a") is not None
    assert _commande("--appliquer") == 0
    assert "Rejeu appliqué : 1 refait." in capsys.readouterr().out
    db_session.expire_all()
    assert db_session.get(Organization, "org-a") is None
    assert _commande() == 0                                             # la vérification finale de la procédure


def test_commande_ajouter_les_messages_recus_puis_rejouer(db_session, tmp_path, capsys):
    _compte(db_session, "org-a")
    db_session.add(TeamMember(id="m-1", organization_id="org-a", name="Karim Benali", role="Conducteur"))
    db_session.commit()
    recus = tmp_path / "recus.txt"
    recus.write_text("Objet : Synorix : effacement à garder pour une restauration\n\n"
                     '{"v":1,"quand":"2026-12-02T08:00:00Z","evenement":"objet.efface","organisation":"org-a",'
                     '"type":"membre","objet":"m-1"}\n', encoding="utf-8")
    assert _commande("--ajouter", str(recus)) == 1
    sortie = capsys.readouterr().out
    assert "1 lignes ajoutées au journal, 0 déjà connues" in sortie and "membre m-1" in sortie
    assert _commande("--ajouter", str(recus), "--appliquer") == 0
    assert "0 lignes ajoutées au journal, 1 déjà connues" in capsys.readouterr().out
    assert db_session.query(TeamMember).count() == 0


def test_commande_code_2_quand_il_faut_regarder(db_session, tmp_path, capsys):
    assert _commande("--ajouter", str(tmp_path / "absent.txt")) == 2
    assert "illisible (FileNotFoundError)" in capsys.readouterr().err
    coupe = tmp_path / "coupe.txt"
    coupe.write_text('{"v":1,"quand":"2026-12-02T08:00:00Z","evenement":"compte.sup\n', encoding="utf-8")
    assert _commande("--ajouter", str(coupe)) == 2
    assert "ne se lisent" in capsys.readouterr().err
    je.inscrire(je.OBJET_SUPPRIME, "org-a", type_objet="projet", objet="p-1")
    with open(je.chemin(), "a", encoding="utf-8") as f:
        f.write("ligne abimee\n")
    assert _commande() == 2
    assert "1 lignes illisibles" in capsys.readouterr().err


def test_commande_code_2_quand_une_ligne_ne_colle_pas_a_la_base(db_session, capsys):
    """La vérification finale (« 0 à refaire ») ne doit pas passer pour bonne s'il reste un cas à trancher."""
    _compte(db_session, "org-a", cree=datetime(2026, 7, 1))
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 6, 1))
    assert _commande() == 2 and _commande("--appliquer") == 2
    assert capsys.readouterr().out.count("compte org-a créé après sa suppression au journal") == 2


def test_commande_garder(db_session, capsys):
    _compte(db_session, "org-a", cree=AVANT)
    db_session.add(AuditLog(user_id="u-org-a", organization_id="org-a", action="compte.relie", created_at=APRES))
    db_session.commit()
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=SUPPRIME_LE)
    assert _commande() == 2
    assert "compte org-a utilisé depuis sa suppression au journal" in capsys.readouterr().out
    assert _commande("--garder", "org-faute-de-frappe") == 2               # rien d'écrit, rien de simulé
    sortie = capsys.readouterr()
    assert "org-faute-de-frappe : rien n'est noté" in sortie.err and sortie.out == ""
    assert _commande("--garder", "org-a") == 0
    sortie = capsys.readouterr().out
    assert "org-a : gardé" in sortie and "0 à refaire" in sortie
    assert _commande("--appliquer") == 0
    db_session.expire_all()
    assert db_session.get(Organization, "org-a") is not None


def test_commande_code_2_quand_un_element_echoue(db_session, poser, monkeypatch, capsys, tmp_path):
    poser(FauxFournisseur())
    _compte(db_session, "org-a")
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 12, 1))

    def casse(db, org_id, racine=None):
        raise RuntimeError("la base refuse")
    monkeypatch.setattr(resiliation_compte, "executer_suppression", casse)
    assert _commande("--appliquer") == 2
    assert "ERREURS (1) : compte org-a (RuntimeError)" in capsys.readouterr().out


def test_commande_refuse_un_autre_utilisateur_que_celui_du_service(db_session, monkeypatch, capsys):
    """Lancée en root sur le serveur, elle créerait un journal que l'API ne pourrait plus écrire."""
    _compte(db_session, "org-a")
    je.inscrire(je.COMPTE_SUPPRIME, "org-a", quand=datetime(2026, 12, 1))
    avant = je.chemin().read_bytes()
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(je.chemin().parent).st_uid + 1)
    assert _commande("--appliquer") == 2
    assert "Refus" in capsys.readouterr().err
    db_session.expire_all()
    assert db_session.get(Organization, "org-a") is not None and je.chemin().read_bytes() == avant


def test_commande_lancee_comme_sur_le_serveur(db_session):
    """Le vrai point d'entrée, dans un autre processus, depuis le dossier du serveur."""
    _compte(db_session, "org-a", prevue=datetime(2027, 1, 10))
    je.inscrire(je.COMPTE_DEMANDE_RETIREE, "org-a")
    lancer = [sys.executable, "scripts/rejouer_effacements.py"]
    simulation = subprocess.run(lancer, cwd=BACKEND, capture_output=True, text=True, timeout=120)
    assert simulation.returncode == 1, simulation.stderr
    assert "SIMULATION" in simulation.stdout and "Demandes de suppression à retirer (1) : org-a" in simulation.stdout
    applique = subprocess.run(lancer + ["--appliquer"], cwd=BACKEND, capture_output=True, text=True, timeout=120)
    assert applique.returncode == 0, applique.stderr
    db_session.expire_all()
    assert db_session.get(Organization, "org-a").suppression_prevue_le is None
