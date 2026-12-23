"""Le vrai aller-retour sur PostgreSQL : sauvegarde, effacements, panne, restauration, rejeu (audit de décembre,
point 20).

Tout est fait comme sur le serveur. La base naît des migrations, lancées par un rôle ordinaire, l'extension `vector`
posée avant par le superutilisateur (docs/DEPLOYMENT.md § 3). La sauvegarde est le `pg_dump -Fc` de
deploy/sauvegarde/synorix-sauvegarde.sh. La restauration suit docs/BACKUP_RECOVERY.md § 3.1, avec les options de
`pg_restore` LUES DANS CE DOCUMENT : c'est la commande écrite qui est essayée. Les gestes passent par les vraies
routes, le rejeu par la vraie commande, dans un autre processus.

Tourne si `SYNORIX_TEST_PG_URL` désigne une grappe jetable où son rôle peut créer une base et un rôle (ceux de ce
test, `synorix_essai_rejeu`, retirés à la fin) et si `pg_dump` et `pg_restore` de la version du serveur sont là.
Faux fournisseur de paiement et faux Clerk : aucun appel réel."""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from database import Base, get_db
from main import app
from models.depot_entreprise import CoutIA
from models.document import Document
from models.organization import Organization
from models.project import Project
from models.qualification import Qualification
from models.reference import Reference
from models.team_member import TeamMember
from models.user import User
from services import journal_effacements as je
from services import rejeu_effacements, resiliation_compte
from tests.test_suppression_programmee_d23 import ACTIF, FauxFournisseur, poser  # noqa: F401

BACKEND = Path(__file__).resolve().parents[1]
PROCEDURE = BACKEND.parent / "docs" / "BACKUP_RECOVERY.md"
SAUVEGARDE = BACKEND.parent / "deploy" / "sauvegarde" / "synorix-sauvegarde.sh"
NOM = "synorix_essai_rejeu"                      # la base et le rôle de ce test
COMPTES = ("org-supprimee", "org-demande", "org-retrait", "org-objets", "org-voisine")
PERSONNEL = ("Dupont", "Benali", "Jules Ferry", "Gueux", "Maçonnerie", "Conducteur", "@")


def _options_de_pg_restore() -> list[str]:
    """Les options de la commande de restauration de la procédure (§ 3.1), lues dans le document lui-même."""
    commandes = [ligne for ligne in PROCEDURE.read_text(encoding="utf-8").splitlines()
                 if "pg_restore -d synorix" in ligne]
    assert len(commandes) == 1, "docs/BACKUP_RECOVERY.md : une seule commande « pg_restore -d synorix » attendue"
    mots = shlex.split(commandes[0])
    # Le dump est dans /root, que postgres ne lit pas : il doit arriver par l'entrée standard (« < »).
    assert mots[-2] == "<" and mots[-1].startswith("/root/"), commandes[0]
    options = [mot for mot in mots if mot.startswith("--")]
    assert "--role=synorix" in options, options
    return [f"--role={NOM}" if mot == "--role=synorix" else mot for mot in options]


def test_la_sauvegarde_et_la_restauration_essayees_ici_sont_celles_du_depot():
    assert '$PG_DUMP -Fc "$BASE"' in SAUVEGARDE.read_text(encoding="utf-8")
    assert {"--no-owner", "--no-comments"} <= set(_options_de_pg_restore())


def _outil(nom: str, majeure: int) -> str | None:
    """`pg_dump` ou `pg_restore` de la version majeure du serveur : celle du script de sauvegarde sur le serveur."""
    for candidat in (f"/usr/lib/postgresql/{majeure}/bin/{nom}", shutil.which(nom)):
        if candidat and os.path.exists(candidat):
            version = subprocess.run([candidat, "--version"], capture_output=True, text=True, timeout=30).stdout
            if re.search(rf"\(PostgreSQL\) {majeure}\.", version):
                return candidat
    return None


class _Grappe:
    """La base du test et son rôle ordinaire, créés puis retirés par le rôle de `SYNORIX_TEST_PG_URL`."""

    def __init__(self, url: str):
        self._admin = create_engine(url, isolation_level="AUTOCOMMIT")
        self._mot = secrets.token_hex(16)        # tiré à chaque passage ; inutile là où la grappe fait confiance
        self._super = make_url(url).set(database=NOM)
        self.url = self._super.set(username=NOM, password=self._mot).render_as_string(hide_password=False)
        self._cree = False
        self.moteur = self.Session = self.pg_dump = self.pg_restore = None

    def _env(self) -> dict:
        u = self._super
        valeurs = {"PGHOST": u.host or u.query.get("host"), "PGPORT": u.port or u.query.get("port"),
                   "PGUSER": u.username, "PGPASSWORD": u.password}
        return dict(os.environ, **{cle: str(valeur) for cle, valeur in valeurs.items() if valeur})

    def _retirer(self, connexion) -> None:
        connexion.execute(text(f"DROP DATABASE IF EXISTS {NOM} WITH (FORCE)"))
        connexion.execute(text(f"DROP ROLE IF EXISTS {NOM}"))

    def _base_neuve(self, connexion) -> None:
        """§ 3.1 : `createdb -O synorix synorix`, puis l'extension `vector`, que seul le superutilisateur pose."""
        connexion.execute(text(f"CREATE DATABASE {NOM} OWNER {NOM}"))
        dans_la_base = create_engine(self._super, isolation_level="AUTOCOMMIT")
        try:
            with dans_la_base.connect() as c:
                c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        finally:
            dans_la_base.dispose()

    def creer(self) -> None:
        with self._admin.connect() as c:
            majeure = int(c.execute(text("SHOW server_version_num")).scalar()) // 10000
            self.pg_dump, self.pg_restore = _outil("pg_dump", majeure), _outil("pg_restore", majeure)
            if not (self.pg_dump and self.pg_restore):
                pytest.skip(f"pg_dump et pg_restore {majeure} introuvables sur ce poste")
            try:
                self._retirer(c)                                            # reste d'un passage interrompu
                c.execute(text(f"CREATE ROLE {NOM} LOGIN PASSWORD :mot"), {"mot": self._mot})
                self._cree = True
                self._base_neuve(c)
            except DBAPIError as exc:
                code = getattr(exc.orig, "pgcode", None)
                if code == "42501":
                    pytest.skip("le rôle de SYNORIX_TEST_PG_URL ne peut créer ni base ni rôle")
                if code in ("0A000", "58P01"):
                    pytest.skip("extension vector absente de cette grappe")
                raise
        migrations = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND,
                                    env=dict(os.environ, DATABASE_URL=self.url), capture_output=True, text=True,
                                    timeout=600)
        assert migrations.returncode == 0, migrations.stderr[-1500:]
        self.moteur = create_engine(self.url)
        self.Session = sessionmaker(bind=self.moteur)

    def sauvegarder(self, dossier: Path) -> Path:
        """Le `pg_dump -Fc` du script de sauvegarde, relu par `pg_restore --list` comme lui."""
        dump = dossier / "synorix.dump"
        with open(dump, "wb") as sortie:
            subprocess.run([self.pg_dump, "-Fc", NOM], env=self._env(), stdout=sortie, check=True, timeout=120)
        liste = subprocess.run([self.pg_restore, "--list", str(dump)], capture_output=True, text=True, check=True,
                               timeout=120).stdout
        # La restauration écarte les commentaires (`--no-comments`) : le dump n'en porte que sur les extensions.
        commentaires = [ligne for ligne in liste.splitlines() if " COMMENT " in ligne]
        assert commentaires and all(" COMMENT - EXTENSION " in ligne for ligne in commentaires), commentaires
        return dump

    def restaurer(self, dump: Path) -> subprocess.CompletedProcess:
        """§ 3.1 : la base est détruite et recréée vide, puis `pg_restore` avec les options du document, le dump par
        l'entrée standard."""
        self.moteur.dispose()
        with self._admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {NOM}"))
            self._base_neuve(c)
        with open(dump, "rb") as entree:
            return subprocess.run([self.pg_restore, "-d", NOM, *_options_de_pg_restore()], env=self._env(),
                                  stdin=entree, capture_output=True, text=True, timeout=300)

    def raser(self) -> None:
        if self.moteur is not None:
            self.moteur.dispose()
        if self._cree:
            with self._admin.connect() as c:
                self._retirer(c)
        self._admin.dispose()


@pytest.fixture
def pg():
    url = os.environ.get("SYNORIX_TEST_PG_URL")
    if not url:
        pytest.skip("SYNORIX_TEST_PG_URL non posée (base Postgres jetable)")
    grappe = _Grappe(url)
    try:
        grappe.creer()
        yield grappe
    finally:
        grappe.raser()


class _Fournisseur(FauxFournisseur):
    """Un abonnement par client (le faux d'origine rend la même liste à tous)."""

    def list_subscriptions(self, customer_id):
        self._verifier()
        return [a for a in self.abonnements if a["customer"] == customer_id]


@pytest.fixture
def poste(pg, poser, monkeypatch, tmp_path):
    """Le site branché sur la base PostgreSQL du test : vraies routes, faux paiement, faux Clerk, messages à
    l'exploitant retenus. `poste.en_tant_que(compte)` choisit qui parle."""
    import routers.users as ru
    from routers.auth import get_auth_user, get_auth_user_short
    from services import alertes_exploitant

    racine = tmp_path / "uploads"
    monkeypatch.setattr(ru, "UPLOADS_ROOT", racine)
    # Le journal à sa place du serveur, dans `uploads/` : la sauvegarde des pièces l'emporte avec elles.
    monkeypatch.setenv("SYNORIX_JOURNAL_EFFACEMENTS", str(racine / "_journal" / "effacements.jsonl"))
    fournisseur = _Fournisseur([dict(ACTIF, id="sub_demande", customer="cus_demande"),
                                dict(ACTIF, id="sub_retrait", customer="cus_retrait")])
    clerk = poser(fournisseur)
    recus: list[tuple[str, str]] = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: recus.append((sujet, corps)) or True)
    qui = {}

    def _db():
        session = pg.Session()
        try:
            yield session
        finally:
            session.close()

    def _auth(request: Request):
        request.state.rl_key = f"org:{qui['personne'].organization_id}"
        return qui["personne"]

    def en_tant_que(compte: str) -> None:
        with pg.Session() as s:
            personne = s.query(User).filter(User.organization_id == compte).one()
            s.expunge(personne)
        qui["personne"] = personne

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_auth_user] = _auth
    app.dependency_overrides[get_auth_user_short] = _auth
    try:
        yield SimpleNamespace(client=TestClient(app), racine=racine, fournisseur=fournisseur, clerk=clerk,
                              recus=recus, en_tant_que=en_tant_que)
    finally:
        app.dependency_overrides.clear()


# ── Le décor ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _fichiers(racine: Path, compte: str) -> list[Path]:
    return [racine / "organizations" / compte / "kbis.pdf", racine / "projects" / f"p-{compte}" / "dce.pdf"]


def _semer(Session, racine: Path, *, clerk: bool) -> None:
    """Cinq comptes, avec des noms et des titres qui ne doivent jamais sortir du rejeu. Le premier sera supprimé, le
    deuxième demandera sa suppression, le troisième annulera la sienne, le quatrième videra et remplira sa corbeille,
    le dernier ne fera rien : rien ne doit lui arriver."""
    with Session() as s:
        s.add_all([
            Organization(id="org-supprimee", name="Maçonnerie Dupont et Fils"),
            Organization(id="org-demande", name="Charpentes Dupont", plan="pro", stripe_customer_id="cus_demande",
                         stripe_subscription_id="sub_demande"),
            Organization(id="org-retrait", name="Peinture Dupont", plan="pro", stripe_customer_id="cus_retrait",
                         stripe_subscription_id="sub_retrait"),
            Organization(id="org-objets", name="Électricité Benali"),
            Organization(id="org-voisine", name="Plomberie Benali"),
        ])
        s.flush()
        for compte in COMPTES:
            s.add_all([User(id=f"u-{compte}", email=f"jean.dupont@{compte}.invalid", name="Jean Dupont",
                            organization_id=compte, clerk_id=f"user_clerk_{compte}" if clerk else None),
                       Project(id=f"p-{compte}", organization_id=compte, name="Groupe scolaire Jules Ferry")])
        s.flush()
        s.add_all([
            Document(id="d-supprimee", organization_id="org-supprimee", type="kbis", file_name="kbis.pdf",
                     file_url="/uploads/organizations/org-supprimee/kbis.pdf", status="valid"),
            TeamMember(id="m-supprimee", organization_id="org-supprimee", name="Karim Benali", role="Conducteur"),
            CoutIA(organization_id="org-supprimee", usage="analyse", modele="m", cout_usd=0.0, cout_eur=2.3,
                   created_at=datetime.utcnow() - timedelta(hours=1)),
            Project(id="p-1", organization_id="org-objets", name="Mairie de Gueux"),
            Project(id="p-dedans", organization_id="org-objets", name="Mairie de Gueux, lot 2"),
            Document(id="d-1", organization_id="org-objets", type="urssaf", file_url="x", file_name="x.pdf",
                     status="valid"),
            Reference(id="r-1", organization_id="org-objets", intitule="Mairie de Gueux"),
            Qualification(id="q-1", organization_id="org-objets", famille="qualification", intitule="Qualibat 2111"),
            TeamMember(id="m-1", organization_id="org-objets", name="Karim Benali", role="Conducteur de travaux"),
            TeamMember(id="m-2", organization_id="org-objets", name="Jean Dupont", role="Gérant"),
            Project(id="p-voisin-corbeille", organization_id="org-voisine", name="Mairie de Gueux",
                    deleted_at=datetime(2026, 11, 1, 8, 0)),
            Document(id="d-voisin", organization_id="org-voisine", type="urssaf", file_url="y", file_name="y.pdf",
                     status="valid"),
            Reference(id="r-voisin", organization_id="org-voisine", intitule="Mairie de Gueux"),
            Qualification(id="q-voisin", organization_id="org-voisine", famille="qualification", intitule="Qualibat"),
            TeamMember(id="m-voisin", organization_id="org-voisine", name="Karim Benali", role="Conducteur"),
        ])
        s.commit()
    for compte in ("org-supprimee", "org-voisine"):
        for chemin in _fichiers(racine, compte):
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_bytes(b"%PDF")


def _gestes_d_avant_la_sauvegarde(poste) -> None:
    poste.en_tant_que("org-retrait")
    assert poste.client.delete("/api/users/me").json()["deleted"] is False       # suppression programmée
    poste.en_tant_que("org-objets")
    assert poste.client.delete("/api/projects/p-dedans").status_code == 204      # à la corbeille


def _gestes_d_apres_la_sauvegarde(poste) -> None:
    """Dix gestes, dont neuf restent à refaire : le document du compte supprimé part avec lui."""
    poste.en_tant_que("org-supprimee")
    assert poste.client.delete("/api/documents/d-supprimee").status_code == 204
    assert poste.client.delete("/api/users/me").json()["deleted"] is True
    poste.en_tant_que("org-demande")
    assert poste.client.delete("/api/users/me").json()["deleted"] is False
    poste.en_tant_que("org-retrait")
    assert poste.client.post("/api/users/me/annuler-suppression").json()["abonnement_repris"] is True
    poste.en_tant_que("org-objets")
    for route in ("projects/p-1", "documents/d-1", "references/r-1", "qualifications/q-1", "users/team/m-1"):
        assert poste.client.delete(f"/api/{route}").status_code == 204
    assert poste.client.post("/api/projects/p-dedans/restore").status_code == 200


def _etat(Session) -> dict[str, list[dict]]:
    """Toutes les lignes de toutes les tables."""
    with Session() as s:
        return {table.name: [dict(ligne._mapping) for ligne in s.execute(select(table))]
                for table in Base.metadata.sorted_tables}


def _range(lignes: list[dict]) -> list[dict]:
    return sorted(lignes, key=lambda ligne: json.dumps(ligne, sort_keys=True, default=str))


def _ecarts(etat: dict, attendu: dict) -> dict:
    """Les tables qui diffèrent, avec leurs lignes des deux côtés (vide : les deux bases sont les mêmes)."""
    return {table: (_range(etat.get(table, [])), _range(attendu.get(table, []))) for table in {*etat, *attendu}
            if _range(etat.get(table, [])) != _range(attendu.get(table, []))}


def _hors_traces_du_rejeu(etat: dict) -> dict:
    """Ce que le rejeu doit rendre identique à la base d'avant la panne. Trois écarts voulus sont écartés : le journal
    d'audit (ses lignes d'après la sauvegarde sont perdues, le rejeu écrit les siennes, regardées à part), l'heure de
    dernière modification, et les fractions de seconde (le journal des effacements note à la seconde). La dépense
    gardée d'un compte supprimé n'a pas d'identifiant stable : c'est une ligne neuve à chaque suppression."""
    sortie = {}
    for table, lignes in etat.items():
        if table == "audit_logs":
            continue
        sortie[table] = []
        for ligne in lignes:
            ligne = {cle: valeur for cle, valeur in ligne.items() if cle != "updated_at"}
            if table == "depenses_ia_anonymes":
                del ligne["id"]
            for cle in ("deleted_at", "suppression_prevue_le"):
                if ligne.get(cle) is not None:
                    ligne[cle] = ligne[cle].replace(microsecond=0)
            sortie[table].append(ligne)
    return sortie


def _traces(etat: dict, compte: str) -> list[tuple]:
    lignes = sorted((ligne for ligne in etat["audit_logs"] if ligne["organization_id"] == compte
                     and ligne["action"].startswith("compte.")), key=lambda ligne: ligne["created_at"])
    return [(ligne["action"], ligne["extra"]) for ligne in lignes]


def _commande(url: str, *arguments: str) -> subprocess.CompletedProcess:
    """La vraie commande, dans un autre processus, branchée sur la base par `DATABASE_URL` comme sur le serveur."""
    return subprocess.run([sys.executable, "scripts/rejouer_effacements.py", *arguments], cwd=BACKEND,
                          env=dict(os.environ, DATABASE_URL=url), capture_output=True, text=True, timeout=120)


def _du_compte(etat: dict, compte: str) -> dict:
    """Les lignes d'un compte, par table (seulement les tables où il en a)."""
    siennes = {table: [ligne for ligne in lignes if ligne.get("organization_id") == compte]
               for table, lignes in etat.items()}
    return {table: lignes for table, lignes in siennes.items() if lignes}


# ── La base seule est perdue ──────────────────────────────────────────────────────────────────────────────────────

def test_base_perdue_disque_garde_la_base_redevient_celle_d_avant_la_panne(pg, poste, tmp_path):
    """Table détruite par erreur, disque de la base abîmé : `uploads/` et son journal sont intacts. Après la
    restauration et le rejeu, la base est celle de l'instant d'avant la panne."""
    _semer(pg.Session, poste.racine, clerk=True)
    _gestes_d_avant_la_sauvegarde(poste)
    dump = pg.sauvegarder(tmp_path)                                      # 03:00 : la base, puis les pièces
    instantane = tmp_path / "instantane"
    shutil.copytree(poste.racine, instantane)
    a_la_sauvegarde = _etat(pg.Session)

    _gestes_d_apres_la_sauvegarde(poste)
    avant_la_panne = _etat(pg.Session)
    partis = _fichiers(poste.racine, "org-supprimee")
    assert not any(f.exists() for f in partis) and len(poste.clerk.appels) == 1
    assert len(je.lire()[0]) == 12 and _du_compte(avant_la_panne, "org-supprimee") == {}

    # La panne. Puis la procédure : le journal en place mis de côté, § 3.1 la base, § 3.2 les pièces.
    de_cote = tmp_path / "effacements-avant.jsonl"
    shutil.copy2(je.chemin(), de_cote)
    restauration = pg.restaurer(dump)
    assert restauration.returncode == 0 and restauration.stderr == "", restauration.stderr
    shutil.copytree(instantane, poste.racine, dirs_exist_ok=True)       # `rsync -a` : l'ancien journal écrase le neuf
    assert _ecarts(_etat(pg.Session), a_la_sauvegarde) == {}            # tout est revenu : le compte supprimé aussi
    assert all(f.exists() for f in partis) and len(je.lire()[0]) == 2

    # § 3.3 : compléter le journal avec celui mis de côté, et regarder ce qui serait refait.
    simulation = _commande(pg.url, "--ajouter", str(de_cote))
    assert simulation.returncode == 1, simulation.stderr
    assert "10 lignes ajoutées au journal, 2 déjà connues" in simulation.stdout
    assert "SIMULATION, rien n’est changé : 9 à refaire." in simulation.stdout
    assert not [mot for mot in PERSONNEL if mot in simulation.stdout]
    assert _ecarts(_etat(pg.Session), a_la_sauvegarde) == {} and all(f.exists() for f in partis)

    with pg.Session() as db:
        bilan = rejeu_effacements.rejouer(db, appliquer=True, racine=poste.racine)
    assert bilan.erreurs == [] and bilan.a_regarder == [] and bilan.a_faire == 9
    assert (bilan.comptes_a_supprimer, bilan.demandes_a_reposer, bilan.demandes_a_retirer) == (
        ["org-supprimee"], ["org-demande"], ["org-retrait"])
    assert bilan.a_remettre_a_la_corbeille == [("projet", "p-1"), ("document", "d-1"), ("reference", "r-1"),
                                               ("qualification", "q-1")]
    assert (bilan.a_sortir_de_la_corbeille, bilan.a_effacer_de_nouveau) == ([("projet", "p-dedans")],
                                                                              [("membre", "m-1")])

    apres = _etat(pg.Session)
    assert _ecarts(_hors_traces_du_rejeu(apres), _hors_traces_du_rejeu(avant_la_panne)) == {}
    assert not any(f.exists() for f in partis)                           # ses fichiers, revenus, sont repartis
    assert all(f.exists() for f in _fichiers(poste.racine, "org-voisine"))
    assert len(poste.clerk.appels) == 2 and poste.clerk.appels[-1].endswith("/users/user_clerk_org-supprimee")
    assert poste.fournisseur.resilies == [("sub_retrait", True), ("sub_demande", True)]     # rien redemandé
    demande = (resiliation_compte.ACTION_DEMANDE, {"abonnements_arretes": ["sub_demande"]})
    assert _traces(apres, "org-demande") == _traces(avant_la_panne, "org-demande") == [demande]
    assert [action for action, _ in _traces(apres, "org-retrait")] == [
        action for action, _ in _traces(avant_la_panne, "org-retrait")] == [resiliation_compte.ACTION_DEMANDE,
                                                                             resiliation_compte.ACTION_RETRAIT]
    assert len(je.lire()[0]) == 21                                       # une ligne neuve par geste refait

    verification = _commande(pg.url)                                     # dernier pas de la procédure
    assert verification.returncode == 0, verification.stderr
    assert "0 à refaire" in verification.stdout


# ── Le serveur entier est perdu ───────────────────────────────────────────────────────────────────────────────────

def test_serveur_perdu_les_messages_recus_suffisent_pour_les_comptes(pg, poste, tmp_path, monkeypatch):
    """Base et disque perdus : le journal revenu avec la sauvegarde est aussi vieux qu'elle. Les gestes sur les
    comptes sont refaits depuis les messages reçus par l'exploitant ; la corbeille et l'équipe reviennent à leur état
    de la sauvegarde (limite écrite dans la procédure). Tout passe par la vraie commande : aucun identifiant Clerk
    ici, elle n'a pas de faux Clerk."""
    _semer(pg.Session, poste.racine, clerk=False)
    _gestes_d_avant_la_sauvegarde(poste)
    dump = pg.sauvegarder(tmp_path)
    instantane = tmp_path / "instantane"
    shutil.copytree(poste.racine, instantane)
    a_la_sauvegarde = _etat(pg.Session)
    _gestes_d_apres_la_sauvegarde(poste)
    avant_la_panne = _etat(pg.Session)
    assert len(poste.recus) == 4                                         # un message par geste sur un compte

    # Le serveur neuf : la base (§ 3.1) et les pièces (§ 3.2) de la sauvegarde, rien d'autre.
    assert pg.restaurer(dump).returncode == 0
    neuf = tmp_path / "serveur-neuf" / "uploads"
    shutil.copytree(instantane, neuf)
    monkeypatch.setenv("SYNORIX_JOURNAL_EFFACEMENTS", str(neuf / "_journal" / "effacements.jsonl"))
    assert len(je.lire()[0]) == 2

    # L'exploitant colle dans un fichier les messages reçus, tels quels, l'un d'eux transféré (lignes citées).
    colles = tmp_path / "messages.txt"
    colles.write_text("\n\n".join(f"Objet : {sujet}\n\n{corps}" if n != 2 else
                                  "\n".join("> " + ligne for ligne in corps.splitlines())
                                  for n, (sujet, corps) in enumerate(poste.recus)), encoding="utf-8")
    simulation = _commande(pg.url, "--ajouter", str(colles))
    assert simulation.returncode == 1, simulation.stderr
    assert "3 lignes ajoutées au journal, 1 déjà connues" in simulation.stdout
    assert "SIMULATION, rien n’est changé : 3 à refaire." in simulation.stdout
    assert "org-supprimee" in simulation.stdout and not [mot for mot in PERSONNEL if mot in simulation.stdout]
    assert _ecarts(_etat(pg.Session), a_la_sauvegarde) == {}

    rejeu = _commande(pg.url, "--ajouter", str(colles), "--appliquer")
    assert rejeu.returncode == 0, rejeu.stderr
    assert "0 lignes ajoutées au journal, 4 déjà connues" in rejeu.stdout
    assert "Rejeu appliqué : 3 refaits." in rejeu.stdout

    apres = _hors_traces_du_rejeu(_etat(pg.Session))
    avant, sauvegarde = _hors_traces_du_rejeu(avant_la_panne), _hors_traces_du_rejeu(a_la_sauvegarde)
    for table in ("organizations", "users", "depenses_ia_anonymes"):    # les comptes : comme avant la panne
        assert _range(apres[table]) == _range(avant[table]), table
    assert _du_compte(apres, "org-supprimee") == {}
    for compte in ("org-objets", "org-voisine"):                         # corbeille et équipe : comme à la sauvegarde
        assert _ecarts(_du_compte(apres, compte), _du_compte(sauvegarde, compte)) == {}
    assert _du_compte(apres, "org-objets") != _du_compte(avant, "org-objets")

    verification = _commande(pg.url)
    assert verification.returncode == 0 and "0 à refaire" in verification.stdout


# ── § 5 : un AO ressorti de la corbeille en SQL ───────────────────────────────────────────────────────────────────

def _sql_du_paragraphe_5() -> str:
    """La requête du § 5, lue dans le document : ce que `psql` y reçoit entre les deux « SQL »."""
    procedure = PROCEDURE.read_text(encoding="utf-8")
    paragraphe = procedure[procedure.index("## 5. Restauration ciblée"):procedure.index("## 6. ")]
    requetes = re.findall(r"^sudo -u postgres psql synorix -qAt > \S+ <<'SQL'\n(.*?)^SQL$", paragraphe, re.M | re.S)
    assert len(requetes) == 1 and requetes[0].count("PROJECT_ID") == 1
    return requetes[0]


def test_un_ao_ressorti_en_sql_n_est_pas_remis_a_la_corbeille(pg, poste, tmp_path):
    """L'exploitant ressort un AO à la place du client, sans passer par l'application : la requête du document rend la
    ligne à ajouter au journal. Sans elle, le journal dit encore « à la corbeille » (témoin)."""
    _semer(pg.Session, poste.racine, clerk=False)
    _gestes_d_avant_la_sauvegarde(poste)                                 # `p-dedans` part à la corbeille
    sql = _sql_du_paragraphe_5().replace("PROJECT_ID", "p-dedans")
    rendu = subprocess.run([str(Path(pg.pg_dump).with_name("psql")), "-qAt", NOM], input=sql, env=pg._env(),
                           capture_output=True, text=True, timeout=60)
    assert rendu.returncode == 0 and rendu.stderr == "", rendu.stderr
    with pg.Session() as s:
        assert s.get(Project, "p-dedans").deleted_at is None
        assert s.get(Project, "p-voisin-corbeille").deleted_at is not None

    temoin = _commande(pg.url)
    assert temoin.returncode == 1 and "À remettre à la corbeille (1) : projet p-dedans" in temoin.stdout

    ligne = tmp_path / "ligne.txt"
    ligne.write_text(rendu.stdout, encoding="utf-8")
    ajout = _commande(pg.url, "--ajouter", str(ligne))
    assert ajout.returncode == 0, ajout.stdout + ajout.stderr
    assert "1 lignes ajoutées au journal, 0 déjà connues" in ajout.stdout and "0 à refaire" in ajout.stdout
