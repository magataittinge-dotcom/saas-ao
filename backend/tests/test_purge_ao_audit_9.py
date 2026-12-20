"""Audit de décembre, point 20 (ligne 9 du plan) — la purge des AO supprimés va au bout, ou le dit.

Défauts lus dans le code par l'audit, prouvés ici avec les clés étrangères CONTRÔLÉES (SQLite
`PRAGMA foreign_keys=ON` ; PostgreSQL si `SYNORIX_TEST_PG_URL` désigne une base jetable) :
1. la liste des tables, écrite à la main, avait oublié `plans_memoire` : la purge échouait pour tout AO qui avait un
   plan de mémoire, chaque jour, sans que personne le voie ;
2. les fichiers partaient AVANT les lignes : un échec des lignes laissait un dossier en base sans ses fichiers ;
3. un échec, un dossier laissé de côté ou une purge restée en simulation n'atteignaient que le journal.
"""
import logging
import os
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, func, select, update
from sqlalchemy.orm import sessionmaker

import services.purge_ao as purge
from database import Base
from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.organization import Organization
from models.plan_memoire import PlanMemoire
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from models.user import User
from services.purge_ao import BilanPurge, purger_ao_supprimes, signaler_a_l_exploitant

MAINTENANT = datetime(2026, 12, 22, 12, 0, 0)       # un mardi
LUNDI = datetime(2026, 12, 21, 4, 0, 0)


# ─── Une base où les clés étrangères sont contrôlées ─────────────────────────

@pytest.fixture(params=["sqlite", "postgres"])
def moteur(request):
    if request.param == "sqlite":
        from database import engine
        m = create_engine(engine.url)

        @event.listens_for(m, "connect")
        def _cles(connexion, _):
            curseur = connexion.cursor()
            curseur.execute("PRAGMA foreign_keys=ON")
            curseur.close()
        yield m
        m.dispose()
        return
    url = os.environ.get("SYNORIX_TEST_PG_URL")
    if not url:
        pytest.skip("SYNORIX_TEST_PG_URL non posée (base Postgres jetable)")
    import models  # noqa: F401 — toutes les tables enregistrées
    m = create_engine(url)
    Base.metadata.drop_all(bind=m)
    Base.metadata.create_all(bind=m)
    yield m
    Base.metadata.drop_all(bind=m)
    m.dispose()


@pytest.fixture
def db(moteur):
    session = sessionmaker(bind=moteur)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def racine(tmp_path):
    (tmp_path / "projects").mkdir()
    return tmp_path


def _org(db, oid="org-purge"):
    db.add(Organization(id=oid, name="Entreprise d'essai"))
    db.commit()
    return oid


def _ecrire(racine, pid, rel="dce/rc.pdf", contenu=b"x" * 1000):
    chemin = racine / "projects" / pid / rel
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu)
    return chemin


def _dossier(db, pid, org_id, jours_supprime=40):
    """Un AO tel qu'un client réel le laisse : pièce, exigence, checklist, mémoire, plan de mémoire, unité de quota."""
    db.add(Project(id=pid, organization_id=org_id, name=f"AO secret {pid}",
                   deleted_at=None if jours_supprime is None else MAINTENANT - timedelta(days=jours_supprime)))
    db.flush()
    piece = ProjectDocument(project_id=pid, type="rc", file_url=f"/uploads/projects/{pid}/dce/rc.pdf",
                            file_name="rc.pdf", extracted_text="texte")
    exigence = ComplianceItem(project_id=pid, exigence_text="x", category="technique", priority="obligatoire",
                              status="non_couvert")
    db.add_all([piece, exigence,
                MemoireTechnique(project_id=pid, content_json={"a": "b"}),
                PlanMemoire(project_id=pid, organization_id=org_id, lot="", parties=[]),
                QuotaConsumption(organization_id=org_id, kind="analysis", project_id=pid, lot="")])
    db.flush()
    db.add(ChecklistItem(project_id=pid, document_type_required="kbis", template_project_doc_id=piece.id,
                         source_exigence_id=exigence.id))
    db.commit()
    return piece


def _purger(db, racine, **kw):
    return purger_ao_supprimes(db, maintenant=MAINTENANT, uploads_root=racine, **kw)


def _reste(db, modele, pid):
    return db.scalar(select(func.count()).select_from(modele).where(modele.project_id == pid))


MODELES_DU_DOSSIER = (ProjectDocument, ComplianceItem, ChecklistItem, MemoireTechnique, PlanMemoire)


# ─── 1. Toutes les lignes d'un AO partent, plan de mémoire compris ───────────

def test_un_ao_qui_a_un_plan_de_memoire_est_purge(db, racine, moteur):
    """Le défaut de l'audit : `plans_memoire` désigne le projet sans cascade ; la suppression du projet était refusée
    par la base et l'AO n'était jamais purgé."""
    org = _org(db)
    _dossier(db, "vieux", org)
    fichier = _ecrire(racine, "vieux")

    bilan = _purger(db, racine, active=True)

    assert (bilan.projets, bilan.fichiers, bilan.erreurs) == (1, 1, 0)
    db.expire_all()
    assert db.get(Project, "vieux") is None
    for modele in MODELES_DU_DOSSIER:
        assert _reste(db, modele, "vieux") == 0, modele.__tablename__
    assert not fichier.exists() and not (racine / "projects" / "vieux").exists()
    # La quote-part de quota ne désigne le projet par aucune clé étrangère : elle reste, pour les statistiques d'usage.
    assert _reste(db, QuotaConsumption, "vieux") == 1
    # Validé, pas seulement fait dans la transaction du passage : une autre connexion ne voit plus le dossier.
    with sessionmaker(bind=moteur)() as autre:
        assert autre.get(Project, "vieux") is None
        assert _reste(autre, PlanMemoire, "vieux") == 0


def test_le_dossier_voisin_et_celui_d_une_autre_entreprise_ne_perdent_rien(db, racine):
    org, autre = _org(db), _org(db, "org-autre")
    _dossier(db, "vieux", org)
    _dossier(db, "vivant", org, jours_supprime=None)
    _dossier(db, "recent", org, jours_supprime=5)
    _dossier(db, "ailleurs", autre, jours_supprime=None)
    fichiers = [_ecrire(racine, pid) for pid in ("vivant", "recent", "ailleurs")]

    bilan = _purger(db, racine, active=True)

    assert (bilan.projets, bilan.erreurs) == (1, 0)
    db.expire_all()
    assert {p.id for p in db.query(Project).all()} == {"vivant", "recent", "ailleurs"}
    for pid in ("vivant", "recent", "ailleurs"):
        for modele in MODELES_DU_DOSSIER:
            assert _reste(db, modele, pid) == 1, (pid, modele.__tablename__)
    assert all(f.exists() for f in fichiers)


def _tables_d_un_ao() -> set:
    """Tables dont une ligne désigne un projet, par une clé étrangère directe ou par une ligne qui en désigne un."""
    liees = {"projects"}
    for table in Base.metadata.sorted_tables:
        if any(fk.column.table.name in liees and fk.column.table is not table for fk in table.foreign_keys):
            liees.add(table.name)
    return liees


def test_chaque_table_liee_a_un_ao_est_videe_et_aucune_autre(db, racine):
    """Une ligne dans CHAQUE table liée à l'organisation (déduites des modèles, comme pour la suppression du compte) :
    après la purge de son AO, plus aucune ligne des tables liées à l'AO, et toutes les autres encore là. Une table
    ajoutée demain avec une clé étrangère vers un projet passe par ce test sans y être écrite."""
    from tests.test_suppression_compte_s02 import _peupler
    org = _org(db)
    db.add(User(id="u-purge", email="essai@example.invalid", name="Essai", organization_id=org))
    db.commit()
    lignes = _peupler(db, org, "u-purge")
    liees = _tables_d_un_ao()
    assert {"plans_memoire", "memoires_techniques", "compliance_items", "project_documents",
            "checklist_items"} <= liees
    assert set(lignes) >= liees, "une table liée à un AO n'a pas reçu de ligne"
    pid = lignes["projects"]["id"]
    db.execute(update(Project).where(Project.id == pid).values(deleted_at=MAINTENANT - timedelta(days=40)))
    db.commit()

    bilan = _purger(db, racine, active=True)

    assert (bilan.projets, bilan.erreurs) == (1, 0)
    for nom, ligne in lignes.items():
        table = Base.metadata.tables[nom]
        cle = [c == ligne[c.name] for c in table.primary_key.columns]
        restantes = db.scalar(select(func.count()).select_from(table).where(*cle))
        assert restantes == (0 if nom in liees else 1), nom


def test_la_regle_tient_pour_une_table_qui_n_existe_pas_encore():
    """La liste des tables n'est écrite nulle part. Schéma d'essai, clés contrôlées : une table qui ne désigne aucun
    projet mais une de ses lignes part avec lui, une clé étrangère vers sa propre table ne gêne pas, une table sans
    clé étrangère vers le projet reste."""
    from sqlalchemy import Column, ForeignKey, MetaData, String, Table
    meta = MetaData()
    projets = Table("projects", meta, Column("id", String, primary_key=True))
    pieces = Table("pieces", meta, Column("id", String, primary_key=True),
                   Column("project_id", String, ForeignKey("projects.id"), nullable=False))
    notes = Table("notes", meta, Column("id", String, primary_key=True),
                  Column("piece_id", String, ForeignKey("pieces.id"), nullable=False),
                  Column("reponse_a", String, ForeignKey("notes.id"), nullable=True))
    compteurs = Table("compteurs", meta, Column("id", String, primary_key=True), Column("project_id", String))
    m = create_engine("sqlite://")

    @event.listens_for(m, "connect")
    def _cles(connexion, _):
        curseur = connexion.cursor()
        curseur.execute("PRAGMA foreign_keys=ON")
        curseur.close()
    meta.create_all(m)
    with sessionmaker(bind=m)() as s:
        s.execute(projets.insert(), [{"id": "a"}, {"id": "b"}])
        s.execute(pieces.insert(), [{"id": "pa", "project_id": "a"}, {"id": "pb", "project_id": "b"}])
        s.execute(notes.insert(), [{"id": "na", "piece_id": "pa", "reponse_a": None},
                                   {"id": "nb", "piece_id": "pb", "reponse_a": None}])
        s.execute(notes.insert(), [{"id": "na2", "piece_id": "pa", "reponse_a": "na"}])
        s.execute(compteurs.insert(), [{"id": "c", "project_id": "a"}])
        s.commit()

        purge._supprimer_lignes(s, "a", meta)
        s.commit()

        for table, attendu in ((projets, {"b"}), (pieces, {"pb"}), (notes, {"nb"}), (compteurs, {"c"})):
            assert set(s.execute(select(table.c.id)).scalars()) == attendu, table.name
    m.dispose()


def test_la_ligne_d_un_autre_dossier_garde_sa_place_son_lien_est_vide(db, racine):
    """Une ligne d'un AO VIVANT qui désignerait une pièce de l'AO purgé : la purge ne la supprime pas et n'échoue pas,
    elle vide le lien."""
    org = _org(db)
    piece = _dossier(db, "vieux", org)
    _dossier(db, "vivant", org, jours_supprime=None)
    voisine = ChecklistItem(project_id="vivant", document_type_required="dc1", template_project_doc_id=piece.id)
    db.add(voisine)
    db.commit()
    voisine_id = voisine.id

    bilan = _purger(db, racine, active=True)

    assert (bilan.projets, bilan.erreurs) == (1, 0)
    db.expire_all()
    gardee = db.get(ChecklistItem, voisine_id)
    assert gardee is not None and gardee.project_id == "vivant"
    assert gardee.template_project_doc_id is None
    assert _reste(db, ChecklistItem, "vivant") == 2


# ─── 2. Les lignes d'abord, les fichiers ensuite ─────────────────────────────

def test_un_echec_des_lignes_ne_touche_a_aucun_fichier(db_session, test_org, racine, monkeypatch):
    """Avant : fichiers effacés, puis lignes refusées par la base. Il restait un dossier sans ses fichiers."""
    db_session.add(Project(id="p", organization_id=test_org.id, name="AO",
                           deleted_at=MAINTENANT - timedelta(days=40)))
    db_session.commit()
    fichier = _ecrire(racine, "p")

    def _refus(db, project_id):
        raise RuntimeError("la base refuse")
    monkeypatch.setattr(purge, "_supprimer_lignes", _refus)

    bilan = _purger(db_session, racine, active=True)

    assert bilan.erreurs == 1
    assert fichier.exists()
    db_session.expire_all()
    assert db_session.get(Project, "p") is not None
    # Rien n'a été libéré : le bilan ne compte ni projet, ni fichier, ni octet.
    assert (bilan.projets, bilan.fichiers, bilan.octets) == (0, 0, 0)


def test_un_echec_des_fichiers_garde_les_lignes_pour_le_prochain_passage(db_session, test_org, racine, monkeypatch):
    db_session.add(Project(id="p", organization_id=test_org.id, name="AO",
                           deleted_at=MAINTENANT - timedelta(days=40)))
    db_session.add(PlanMemoire(project_id="p", organization_id=test_org.id, lot="", parties=[]))
    db_session.commit()
    _ecrire(racine, "p")
    vrai = purge._supprimer_fichiers
    monkeypatch.setattr(purge, "_supprimer_fichiers", lambda f, d: (_ for _ in ()).throw(OSError("disque")))

    bilan = _purger(db_session, racine, active=True)
    assert (bilan.erreurs, bilan.projets) == (1, 0)
    db_session.expire_all()
    assert db_session.get(Project, "p") is not None
    assert _reste(db_session, PlanMemoire, "p") == 1

    monkeypatch.setattr(purge, "_supprimer_fichiers", vrai)
    bilan = _purger(db_session, racine, active=True)
    assert (bilan.erreurs, bilan.projets) == (0, 1)
    db_session.expire_all()
    assert db_session.get(Project, "p") is None and _reste(db_session, PlanMemoire, "p") == 0


def test_un_ao_restaure_pendant_le_passage_n_est_pas_purge(db_session, test_org, racine, monkeypatch):
    """La liste des AO à purger est lue une fois ; chaque AO est revérifié juste avant d'être effacé."""
    for pid in ("p1", "p2"):
        db_session.add(Project(id=pid, organization_id=test_org.id, name="AO",
                               deleted_at=MAINTENANT - timedelta(days=40)))
        _ecrire(racine, pid)
    db_session.commit()
    vrai = purge._supprimer_fichiers
    restaures = []

    def _restaure_l_autre(fichiers, dossier):
        autre = "p2" if dossier.name == "p1" else "p1"
        if not restaures:
            db_session.execute(update(Project).where(Project.id == autre).values(deleted_at=None))
            restaures.append(autre)
        return vrai(fichiers, dossier)
    monkeypatch.setattr(purge, "_supprimer_fichiers", _restaure_l_autre)

    bilan = _purger(db_session, racine, active=True)

    assert (bilan.projets, bilan.erreurs) == (1, 0)
    db_session.expire_all()
    garde = restaures[0]
    assert db_session.get(Project, garde) is not None and db_session.get(Project, garde).deleted_at is None
    assert (racine / "projects" / garde / "dce" / "rc.pdf").exists()


# ─── 3. Ce qui ne s'efface pas est dit à l'exploitant ────────────────────────

@pytest.fixture
def envois(monkeypatch):
    from services import alertes_exploitant
    recus = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: recus.append((sujet, corps)) or True)
    return recus


def test_un_passage_sans_souci_n_envoie_rien(envois):
    assert signaler_a_l_exploitant(BilanPurge(active=True, jours=30, projets=3, fichiers=9, octets=10), LUNDI) is False
    assert signaler_a_l_exploitant(BilanPurge(active=True, jours=30), MAINTENANT) is False
    assert signaler_a_l_exploitant(BilanPurge(active=False, jours=30), LUNDI) is False      # simulation, rien en attente
    assert envois == []


@pytest.mark.parametrize("champs,attendu", [
    ({"erreurs": 2}, "2 dossiers en échec"),
    ({"erreurs": 1}, "1 dossier en échec"),
    ({"ignores": 1}, "1 dossier laissé de côté"),
    ({"erreurs": 1, "ignores": 3}, "3 dossiers laissés de côté"),
])
def test_un_echec_ou_un_dossier_laisse_de_cote_part_a_l_exploitant(envois, champs, attendu):
    bilan = BilanPurge(active=True, jours=30, projets=4, fichiers=12, octets=3 * 1024 * 1024, **champs)
    assert signaler_a_l_exploitant(bilan, MAINTENANT) is True
    (sujet, corps), = envois
    assert sujet.startswith("Synorix, purge des AO")
    assert attendu in corps
    assert "(purge réelle)" in corps
    assert "Effacé à ce passage : 4 dossiers, 12 fichiers, 3,0 Mo." in corps


def test_un_echec_en_simulation_part_aussi(envois):
    bilan = BilanPurge(active=False, jours=30, projets=1, fichiers=1, erreurs=1)
    assert signaler_a_l_exploitant(bilan, MAINTENANT) is True
    corps = envois[0][1]
    assert "1 dossier en échec" in corps
    assert "(simulation : rien n’est effacé)" in corps and "purge réelle" not in corps
    assert "Compté à ce passage : 1 dossier, 1 fichier, 0,0 Mo." in corps and "Effacé" not in corps


def test_un_dossier_laisse_de_cote_en_simulation_attend_le_rappel_du_lundi(envois):
    bilan = BilanPurge(active=False, jours=30, projets=2, ignores=1)
    assert signaler_a_l_exploitant(bilan, MAINTENANT) is False
    assert signaler_a_l_exploitant(bilan, LUNDI) is True


def test_la_simulation_qui_laisse_des_ao_sur_le_disque_le_rappelle_le_lundi(envois):
    bilan = BilanPurge(active=False, jours=45, projets=7, fichiers=120, octets=5 * 1024 * 1024 * 1024)
    assert signaler_a_l_exploitant(bilan, MAINTENANT) is False          # mardi : pas de rappel
    assert envois == []
    assert signaler_a_l_exploitant(bilan, LUNDI) is True
    (sujet, corps), = envois
    assert "simulation" in sujet
    assert "7 appels d’offres" in corps and "45 jours" in corps and "120 fichiers" in corps and "5 120,0 Mo" in corps
    assert "SYNORIX_PURGE_AO_ACTIVE=1" in corps


def test_le_message_et_le_journal_d_un_echec_ne_portent_que_des_comptes(db_session, test_org, racine, envois,
                                                                       monkeypatch, caplog):
    """Ni nom d'AO, ni identifiant, ni nom de fichier, ni chemin : le texte d'une erreur peut en porter, il n'est donc
    écrit nulle part. Le journal garde de quoi chercher : le type de l'erreur et l'endroit du code."""
    db_session.add(Project(id="projet-xyz", organization_id=test_org.id, name="AO secret Gueux",
                           deleted_at=MAINTENANT - timedelta(days=40)))
    db_session.commit()
    _ecrire(racine, "projet-xyz", "dce/confidentiel.pdf")

    def _disque(fichiers, dossier):
        raise PermissionError(13, "Permission denied", str(fichiers[0]))
    monkeypatch.setattr(purge, "_supprimer_fichiers", _disque)
    with caplog.at_level(logging.INFO, logger="services.purge_ao"):
        bilan = _purger(db_session, racine, active=True)
        assert signaler_a_l_exploitant(bilan, MAINTENANT) is True
    journal = " ".join(r.getMessage() + (r.exc_text or "") + str(r.exc_info or "") for r in caplog.records)
    for texte in (" ".join(envois[0]), journal):
        for interdit in ("AO secret", "Gueux", "projet-xyz", "confidentiel", "projects/", str(racine)):
            assert interdit not in texte
    assert "PermissionError" in journal and "purger_ao_supprimes" in journal and "Permission denied" in journal


def test_le_motif_d_un_refus_de_la_base_nomme_la_contrainte_sans_citer_la_ligne():
    class _Diag:
        constraint_name = "plans_memoire_project_id_fkey"
        table_name = "plans_memoire"

    class _Pilote(Exception):
        diag = _Diag()

    from sqlalchemy.exc import IntegrityError
    exc = IntegrityError("DELETE FROM projects WHERE projects.id = %(id_1)s", {"id_1": "projet-xyz"},
                         _Pilote('Key (id)=(projet-xyz) is still referenced from table "plans_memoire".'))
    motif = purge._motif(exc)
    assert "IntegrityError" in motif and "plans_memoire_project_id_fkey" in motif and "plans_memoire" in motif
    assert "projet-xyz" not in motif and "DELETE" not in motif
    assert purge._motif(ValueError("projet-xyz")) == "ValueError"


def test_la_tache_planifiee_signale_son_bilan(db_session, test_org, racine, monkeypatch):
    from tasks import celery_app
    monkeypatch.setattr(purge, "_racine_uploads", lambda: racine)
    monkeypatch.setenv("SYNORIX_PURGE_AO_ACTIVE", "1")
    db_session.add(Project(id="p", organization_id=test_org.id, name="AO",
                           deleted_at=datetime.utcnow() - timedelta(days=400)))
    db_session.commit()
    monkeypatch.setattr(purge, "_supprimer_lignes", lambda db, pid: (_ for _ in ()).throw(RuntimeError("refus")))
    signales = []
    monkeypatch.setattr(purge, "signaler_a_l_exploitant", lambda bilan, maintenant=None: signales.append(bilan) or True)

    res = celery_app.tasks["tasks.purge_ao.purger_ao_supprimes"]()

    assert res["erreurs"] == 1 and res["projets"] == 0
    assert len(signales) == 1 and signales[0].erreurs == 1


def test_un_message_qui_ne_part_pas_ne_casse_pas_la_tache(db_session, test_org, racine, monkeypatch):
    from tasks import celery_app
    monkeypatch.setattr(purge, "_racine_uploads", lambda: racine)
    monkeypatch.delenv("SYNORIX_PURGE_AO_ACTIVE", raising=False)

    def _plante(bilan, maintenant=None):
        raise RuntimeError("SMTP")
    monkeypatch.setattr(purge, "signaler_a_l_exploitant", _plante)
    res = celery_app.tasks["tasks.purge_ao.purger_ao_supprimes"]()
    assert res["active"] is False and res["erreurs"] == 0
