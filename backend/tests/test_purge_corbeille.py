"""Audit de décembre, point 20 — ce que le client supprime dans « Mon entreprise » s'efface pour de bon.

Une pièce du coffre-fort, une référence ou une qualification supprimée n'était que mise à la corbeille : l'écran du
coffre-fort annonce « Ce geste est définitif », la ligne et le fichier restaient tant que le compte vivait. Clés
étrangères CONTRÔLÉES (SQLite `PRAGMA foreign_keys=ON` ; PostgreSQL si `SYNORIX_TEST_PG_URL` désigne une base jetable).
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Column, ForeignKey, MetaData, String, Table, create_engine, event, func, select, update
from sqlalchemy.orm import sessionmaker

import services.purge_corbeille as purge
from database import Base
from models.checklist_item import ChecklistItem
from models.depot_entreprise import LectureDepot, PropositionProfil
from models.document import Document
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.qualification import Qualification
from models.reference import Reference
from models.user import User
from services.purge_corbeille import BilanCorbeille, purger_corbeille, signaler_a_l_exploitant
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite puis PostgreSQL, clés contrôlées

MAINTENANT = datetime(2026, 12, 22, 12, 0, 0)       # un mardi
LUNDI = datetime(2026, 12, 21, 4, 0, 0)
ORG, AUTRE = "org-corbeille", "org-voisine"


@pytest.fixture
def db(moteur):  # noqa: F811
    session = sessionmaker(bind=moteur)()
    session.add_all([Organization(id=ORG, name="Entreprise d'essai"), Organization(id=AUTRE, name="Voisine")])
    session.commit()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def racine(tmp_path):
    return tmp_path


def _il_y_a(jours):
    return None if jours is None else MAINTENANT - timedelta(days=jours)


def _adresse(ident, org=ORG):
    return f"/uploads/organizations/{org}/vault/{ident}.pdf"


def _piece(db, ident, jours=40, org=ORG, url=None, **champs):
    db.add(Document(id=ident, organization_id=org, type="urssaf", file_name=f"attestation {ident}.pdf",
                    file_url=url or _adresse(ident, org), status="valid", deleted_at=_il_y_a(jours), **champs))
    db.commit()
    return ident


def _ecrire(racine, url, contenu=b"x" * 1000):
    chemin = racine / url.removeprefix("/uploads/")
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu)
    return chemin


def _purger(db, racine, active=True, **kw):
    bilan = purger_corbeille(db, maintenant=MAINTENANT, uploads_root=racine, active=active, **kw)
    db.expire_all()
    return bilan


def _comptes(bilan):
    return (bilan.documents, bilan.references, bilan.qualifications, bilan.fichiers, bilan.conserves, bilan.ignores,
            bilan.erreurs)


# ─── Ce qui part, ce qui reste ────────────────────────────────────────────────

def test_ce_qui_est_supprime_depuis_plus_de_trente_jours_est_efface(db, racine, moteur):  # noqa: F811
    _piece(db, "d")
    db.add_all([Reference(id="r", organization_id=ORG, intitule="Chantier", deleted_at=_il_y_a(31)),
                Qualification(id="q", organization_id=ORG, famille="rge", intitule="RGE", deleted_at=_il_y_a(400))])
    db.commit()
    fichier = _ecrire(racine, _adresse("d"), b"y" * 2048)

    bilan = _purger(db, racine)

    assert _comptes(bilan) == (1, 1, 1, 1, 0, 0, 0) and bilan.octets == 2048 and bilan.elements == 3
    assert not fichier.exists()
    # Validé, pas seulement fait dans la transaction du passage : une autre connexion ne voit plus rien.
    with sessionmaker(bind=moteur)() as autre:
        assert [autre.get(m, i) for m, i in ((Document, "d"), (Reference, "r"), (Qualification, "q"))] == [None] * 3
    assert _comptes(_purger(db, racine)) == (0,) * 7             # rien à refaire


def test_ce_qui_est_vivant_ou_supprime_depuis_peu_ne_bouge_pas(db, racine):
    fichiers = []
    for ident, jours in (("vivant", None), ("recent", 3), ("limite", 30)):
        _piece(db, ident, jours)
        fichiers.append(_ecrire(racine, _adresse(ident)))
        db.add_all([Reference(id=ident, organization_id=ORG, intitule="Chantier", deleted_at=_il_y_a(jours)),
                    Qualification(id=ident, organization_id=ORG, famille="rge", intitule="RGE",
                                  deleted_at=_il_y_a(jours))])
    db.commit()
    assert _comptes(_purger(db, racine)) == (0,) * 7
    assert all(f.exists() for f in fichiers)
    assert [db.query(m).count() for m in (Document, Reference, Qualification)] == [3, 3, 3]
    assert _purger(db, racine, jours=2).elements == 6


def test_le_delai_suit_le_reglage_du_serveur(db, racine, monkeypatch):
    _piece(db, "a", 45), _piece(db, "b", 61)
    monkeypatch.setenv("SYNORIX_PURGE_AO_JOURS", "60")
    bilan = _purger(db, racine)
    assert (bilan.jours, bilan.documents) == (60, 1) and db.get(Document, "a") is not None


def test_l_entreprise_voisine_ne_perd_rien(db, racine):
    _piece(db, "d")
    _piece(db, "dv", None, org=AUTRE)
    db.add(Qualification(id="qv", organization_id=AUTRE, famille="rge", intitule="RGE", document_id="dv"))
    db.add(Reference(id="rv", organization_id=AUTRE, intitule="Chantier", attestation_document_id="dv"))
    db.commit()
    a_moi, a_l_autre = _ecrire(racine, _adresse("d")), _ecrire(racine, _adresse("dv", AUTRE))
    assert _purger(db, racine).elements == 1
    assert not a_moi.exists() and a_l_autre.exists()
    assert db.get(Qualification, "qv").document_id == db.get(Reference, "rv").attestation_document_id == "dv"


def test_la_simulation_compte_la_meme_chose_et_ne_touche_a_rien(db, racine, caplog, monkeypatch):
    monkeypatch.delenv("SYNORIX_PURGE_AO_ACTIVE", raising=False)
    monkeypatch.delenv("SYNORIX_PURGE_AO_JOURS", raising=False)
    _piece(db, "d")
    fichier = _ecrire(racine, _adresse("d"))
    db.add(Qualification(id="q", organization_id=ORG, famille="rge", intitule="RGE", document_id="d"))
    db.commit()
    with caplog.at_level(logging.INFO, logger="services.purge_corbeille"):
        simule = _purger(db, racine, active=None)                 # le réglage par défaut du serveur
    assert simule.active is False and simule.jours == 30
    assert "SIMULATION" in caplog.text
    assert fichier.exists() and db.get(Document, "d") is not None and db.get(Qualification, "q").document_id == "d"
    monkeypatch.setenv("SYNORIX_PURGE_AO_ACTIVE", "1")            # le même interrupteur que les AO
    reel = _purger(db, racine, active=None)
    assert reel.active is True and _comptes(reel) == _comptes(simule) == (1, 0, 0, 1, 0, 0, 0)
    assert reel.octets == simule.octets == 1000


# ─── Ce que la base rattache à la pièce ───────────────────────────────────────

def test_ce_qui_a_ete_lu_dans_la_piece_part_avec_elle(db, racine):
    """Le texte d'une proposition vient du fichier : la garder, c'était garder un extrait du document effacé."""
    for ident, jours in (("d", 40), ("vivante", None)):
        _piece(db, ident, jours)
        db.add(LectureDepot(id=f"l-{ident}", organization_id=ORG, document_id=ident, case_depot="kbis",
                            rubrique="identite", sha256="0" * 64, etat="lu"))
        db.commit()
        db.add(PropositionProfil(id=f"p-{ident}", organization_id=ORG, lecture_id=f"l-{ident}", document_id=ident,
                                 case_depot="kbis", rubrique="identite", champ="organisation.capital",
                                 libelle="Capital", valeur="40000", source_fichier="kbis.pdf", extrait="capital"))
        db.commit()
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 0, 0, 0, 0)
    assert [x.id for x in db.query(LectureDepot)] == ["l-vivante"]
    assert [x.id for x in db.query(PropositionProfil)] == ["p-vivante"]


def test_une_qualification_et_une_reference_gardees_perdent_seulement_leur_justificatif(db, racine):
    _piece(db, "d")
    db.add_all([Qualification(id="q", organization_id=ORG, famille="rge", intitule="RGE", document_id="d"),
                Reference(id="r", organization_id=ORG, intitule="Chantier", attestation_document_id="d")])
    db.commit()
    assert _purger(db, racine).erreurs == 0
    assert db.get(Document, "d") is None
    assert db.get(Qualification, "q").document_id is None and db.get(Reference, "r").attestation_document_id is None


def test_une_piece_de_checklist_redevient_a_fournir(db, racine):
    """Vider le lien sans toucher au statut laisserait la ligne « fournie » pour toujours : l'écran ne recale que les
    lignes qui portent encore un lien."""
    from services.checklist_builder import sync_vault_lines
    _piece(db, "d")
    _piece(db, "autre", None)
    db.add(Project(id="ao", organization_id=ORG, name="AO"))
    db.commit()
    for ident, piece, statut in (("fournie", "d", "present"), ("sans-objet", "d", "non_applicable"),
                                 ("intacte", "autre", "present")):
        db.add(ChecklistItem(id=ident, project_id="ao", document_type_required="urssaf", source_kind="vault",
                             linked_document_id=piece, status=statut))
    db.commit()
    assert _purger(db, racine).erreurs == 0
    lignes = {l.id: (l.linked_document_id, l.status) for l in db.query(ChecklistItem)}
    assert lignes == {"fournie": (None, "manquant"), "sans-objet": (None, "non_applicable"),
                      "intacte": ("autre", "present")}
    avant = dict(lignes)
    sync_vault_lines(db, "ao", ORG)                               # l'écran n'a plus rien à corriger sur la première
    db.expire_all()
    assert db.get(ChecklistItem, "fournie").status == avant["fournie"][1]


@pytest.mark.parametrize("modele", [Document, Reference, Qualification])
def test_chaque_table_est_traitee_et_aucune_autre_ne_perd_de_ligne(db, racine, modele):
    """Une ligne dans CHAQUE table liée à l'entreprise (déduites des modèles). Une table ajoutée demain avec une clé
    vers une pièce du coffre-fort passe par ce test sans y être écrite."""
    from tests.test_suppression_compte_s02 import _peupler
    org = "org-peuplee"
    db.add(Organization(id=org, name="Peuplée"))
    db.add(User(id="u-corbeille", email="essai@example.invalid", name="Essai", organization_id=org))
    db.commit()
    lignes = _peupler(db, org, "u-corbeille")
    table = modele.__table__
    db.execute(update(modele).where(modele.id == lignes[table.name]["id"]).values(deleted_at=_il_y_a(40)))
    if modele is Document:
        db.execute(update(Document).values(file_url=_adresse("peuplee", org)))
    db.commit()
    partent, coupes = {table.name}, set()
    for fille in Base.metadata.sorted_tables:
        cles = [fk for fk in fille.foreign_keys if fille is not table and fk.column.table.name in partent]
        coupes |= {(fille.name, fk.parent.name) for fk in cles if fk.parent.nullable}
        if any(not fk.parent.nullable for fk in cles):
            partent.add(fille.name)
    if modele is Document:
        assert {"lectures_depot", "propositions_profil"} <= partent
        assert {("checklist_items", "linked_document_id"), ("qualifications", "document_id"),
                ("references", "attestation_document_id")} <= coupes

    assert _purger(db, racine).erreurs == 0

    for nom, ligne in lignes.items():
        t = Base.metadata.tables[nom]
        cle = [c == ligne[c.name] for c in t.primary_key.columns]
        reste = db.scalar(select(func.count()).select_from(t).where(*cle))
        assert reste == (0 if nom in partent else 1), nom
    for nom, colonne in coupes:
        t = Base.metadata.tables[nom]
        assert db.scalar(select(t.c[colonne]).where(t.c.id == lignes[nom]["id"])) is None, (nom, colonne)


def test_la_regle_tient_pour_une_table_qui_n_existe_pas_encore():
    meta = MetaData()

    def table(nom, **cles):
        return Table(nom, meta, Column("id", String, primary_key=True),
                     *(Column(c, String, ForeignKey(f"{cible}.id"), nullable=libre)
                       for c, (cible, libre) in cles.items()))
    pieces = table("pieces")
    pages = table("pages", piece_id=("pieces", False), suivante=("pages", True))
    mots = table("mots", page_id=("pages", False), renvoi=("pages", True))
    notes = table("notes", mot_id=("mots", True), piece_id=("pieces", True))
    m = create_engine("sqlite://")
    event.listen(m, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    meta.create_all(m)
    with sessionmaker(bind=m)() as s:
        s.execute(pieces.insert(), [{"id": "a"}, {"id": "b"}])
        s.execute(pages.insert(), [{"id": "pa", "piece_id": "a", "suivante": None},
                                   {"id": "pb", "piece_id": "b", "suivante": None}])
        s.execute(mots.insert(), [{"id": "ma", "page_id": "pa", "renvoi": "pb"},
                                  {"id": "mb", "page_id": "pb", "renvoi": "pa"}])
        s.execute(notes.insert(), [{"id": "na", "mot_id": "ma", "piece_id": "b"},
                                   {"id": "nb", "mot_id": "mb", "piece_id": "a"}])
        s.commit()
        purge._supprimer_lignes(s, pieces, "a", meta)
        s.commit()
        assert set(s.execute(select(pieces.c.id)).scalars()) == {"b"}
        assert set(s.execute(select(pages.c.id)).scalars()) == {"pb"}
        assert s.execute(select(mots)).all() == [("mb", "pb", None)]
        assert set(s.execute(select(notes)).all()) == {("na", None, "b"), ("nb", "mb", None)}
    m.dispose()


# ─── Le fichier : jamais un fichier qui sert encore, jamais hors du dossier de l'entreprise ───────────────────────

def test_un_fichier_qui_sert_encore_est_garde_jusqu_au_dernier(db, racine):
    url = _adresse("commun")
    _piece(db, "d1", url=url)
    _piece(db, "d2", None, url=url)
    fichier = _ecrire(racine, url)
    bilan = _purger(db, racine)
    assert _comptes(bilan) == (1, 0, 0, 0, 1, 0, 0) and bilan.octets == 0 and fichier.exists()
    db.execute(update(Document).where(Document.id == "d2").values(deleted_at=_il_y_a(40)))
    db.commit()
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 1, 0, 0, 0) and not fichier.exists()


@pytest.mark.parametrize("ou", ["logo", "piece_d_un_ao", "apercu", "dpgf"])
def test_un_fichier_designe_par_une_autre_table_est_garde(db, racine, ou):
    url = _adresse("d")
    _piece(db, "d")
    fichier = _ecrire(racine, url)
    if ou == "logo":
        db.execute(update(Organization).where(Organization.id == ORG).values(logo_url=url))
    else:
        db.add(Project(id="ao", organization_id=ORG, name="AO", dpgf_remplie_url=url if ou == "dpgf" else None))
        db.commit()
        if ou != "dpgf":
            db.add(ProjectDocument(project_id="ao", type="rc", file_name="rc.pdf",
                                   file_url=url if ou == "piece_d_un_ao" else "/uploads/projects/ao/rc.pdf",
                                   pdf_preview_url=url if ou == "apercu" else None))
    db.commit()
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 0, 1, 0, 0)
    assert fichier.exists() and db.get(Document, "d") is None


def test_la_piece_rangee_dans_le_dossier_d_un_ao(db, racine):
    """La purge des AO garde un fichier que le coffre-fort désigne encore : à la suppression de la pièce, son tour
    vient, que l'AO existe toujours ou qu'il soit déjà parti."""
    db.add(Project(id="ao", organization_id=ORG, name="AO"))
    db.commit()
    fichiers = []
    for ident, ao in (("d1", "ao"), ("d2", "ao-deja-purge")):
        url = f"/uploads/projects/{ao}/dce/{ident}.pdf"
        _piece(db, ident, url=url)
        fichiers.append(_ecrire(racine, url))
    assert _comptes(_purger(db, racine)) == (2, 0, 0, 2, 0, 0, 0)
    assert not any(f.exists() for f in fichiers)


def test_une_adresse_inattendue_est_laissee_de_cote_sans_rien_toucher(db, racine):
    db.add(Project(id="ao-voisin", organization_id=AUTRE, name="AO"))
    db.commit()
    urls = ["https://seau.s3.eu-west-3.amazonaws.com/organizations/x/vault/a.pdf",
            "/uploads/_journal/effacements.jsonl",
            f"/uploads/organizations/{AUTRE}/vault/a.pdf",
            "/uploads/projects/ao-voisin/dce/a.pdf",
            f"/uploads/organizations/{ORG}/../{AUTRE}/vault/b.pdf",
            f"/uploads/organizations/{ORG}",
            f"/uploads/organizations/{ORG}/vault",                # un dossier, pas un fichier
            f"/uploads/organizations/{ORG}/echappee/secret.pdf"]  # un dossier de l'entreprise qui mène ailleurs
    for i, url in enumerate(urls):
        _piece(db, f"d{i}", url=url)
    temoins = [_ecrire(racine, u) for u in urls[1:4]]
    temoins += [_ecrire(racine, f"/uploads/organizations/{AUTRE}/vault/b.pdf"), _ecrire(racine, _adresse("voisin"))]
    ailleurs = racine / "ailleurs"
    ailleurs.mkdir()
    (ailleurs / "secret.pdf").write_bytes(b"x")
    (racine / "organizations" / ORG / "echappee").symlink_to(ailleurs)

    bilan = _purger(db, racine)

    assert _comptes(bilan) == (0, 0, 0, 0, 0, len(urls), 0)
    assert all(t.exists() for t in temoins) and (ailleurs / "secret.pdf").exists()
    assert db.query(Document).count() == len(urls)


def test_un_lien_symbolique_est_retire_jamais_sa_cible(db, racine):
    _piece(db, "d")
    cible = racine / "cible.pdf"
    cible.write_bytes(b"x")
    lien = racine / _adresse("d").removeprefix("/uploads/")
    lien.parent.mkdir(parents=True)
    lien.symlink_to(cible)
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 1, 0, 0, 0)
    assert cible.exists() and not lien.is_symlink()


def test_un_fichier_deja_parti_ne_bloque_pas_la_ligne(db, racine):
    _piece(db, "d")
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 0, 0, 0, 0)
    assert db.get(Document, "d") is None


# ─── Un échec laisse tout en place, et se dit ─────────────────────────────────

def test_un_refus_de_la_base_ne_coute_aucun_fichier(db, racine, monkeypatch):
    for ident in ("d1", "d2"):
        _piece(db, ident)
        _ecrire(racine, _adresse(ident))
    vrai = purge._supprimer_lignes

    def refus(db_, table, ident, metadata=None):
        vrai(db_, table, ident, metadata)
        if ident == "d1":
            raise RuntimeError("la base refuse")
    monkeypatch.setattr(purge, "_supprimer_lignes", refus)
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 1, 0, 0, 1)
    assert db.get(Document, "d1") is not None and (racine / _adresse("d1").removeprefix("/uploads/")).exists()
    assert db.get(Document, "d2") is None                         # le suivant continue
    monkeypatch.setattr(purge, "_supprimer_lignes", vrai)
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 1, 0, 0, 0)


def test_un_refus_du_disque_garde_la_ligne_et_ses_liens(db, racine, monkeypatch, caplog):
    from pathlib import Path
    _piece(db, "d")
    fichier = _ecrire(racine, _adresse("d"))
    db.add(Qualification(id="q", organization_id=ORG, famille="rge", intitule="RGE", document_id="d"))
    db.commit()
    vrai = Path.unlink

    def refus(self, missing_ok=False):
        raise PermissionError(13, "Permission denied", str(self))
    monkeypatch.setattr(Path, "unlink", refus)
    bilan = _purger(db, racine)
    monkeypatch.setattr(Path, "unlink", vrai)
    assert _comptes(bilan) == (0, 0, 0, 0, 0, 0, 1) and bilan.octets == 0
    assert fichier.exists() and db.get(Document, "d") is not None and db.get(Qualification, "q").document_id == "d"
    assert re.search(r"PermissionError ; \w+\.py:\d+ ; Permission denied", caplog.text)
    assert "attestation" not in caplog.text and str(racine) not in caplog.text and ORG not in caplog.text


@pytest.mark.parametrize("jours", [None, 1])
def test_un_element_ressorti_de_la_corbeille_pendant_le_passage_est_garde(db, racine, monkeypatch, jours):
    """Ressorti, ou ressorti puis supprimé de nouveau : son délai repart."""
    for ident in ("d1", "d2"):
        _piece(db, ident)
        _ecrire(racine, _adresse(ident))
    vrai = purge._supprimer_lignes

    def ressort_l_autre(db_, table, ident, metadata=None):
        vrai(db_, table, ident, metadata)
        db_.execute(update(Document).where(Document.id == "d2").values(deleted_at=_il_y_a(jours)))
    monkeypatch.setattr(purge, "_supprimer_lignes", ressort_l_autre)
    assert _comptes(_purger(db, racine)) == (1, 0, 0, 1, 0, 0, 0)
    assert db.get(Document, "d2").deleted_at == _il_y_a(jours)
    assert (racine / _adresse("d2").removeprefix("/uploads/")).exists()


def test_chaque_element_est_verrouille_de_sa_relecture_a_sa_suppression(db, racine, moteur):  # noqa: F811
    _piece(db, "d")
    requetes = []
    event.listen(moteur, "before_cursor_execute", lambda c, k, sql, p, x, m: requetes.append(sql))
    event.listen(moteur, "commit", lambda c: requetes.append("COMMIT"))
    assert _purger(db, racine).documents == 1
    if moteur.dialect.name == "postgresql":                       # SQLite n'a pas de verrou de ligne
        verrou = next(i for i, r in enumerate(requetes) if "FROM documents" in r and "FOR UPDATE" in r)
        efface = next(i for i, r in enumerate(requetes) if r.startswith("DELETE FROM documents"))
        assert verrou < efface and "COMMIT" not in requetes[verrou:efface]


# ─── Après une restauration ───────────────────────────────────────────────────

def test_une_piece_revenue_avec_une_sauvegarde_repart(client, db_session, test_org, racine):
    """La suppression du client laisse sa ligne au journal hors base ; la purge n'en écrit pas d'autre. Une sauvegarde
    plus ancienne fait revenir la pièce : le rejeu la remet à la corbeille à sa date, le passage suivant l'efface."""
    from services import rejeu_effacements
    url = _adresse("d", test_org.id)

    def poser():
        db_session.add(Document(id="d", organization_id=test_org.id, type="kbis", file_name="k.pdf", file_url=url,
                                status="valid"))
        db_session.commit()
        return _ecrire(racine, url)
    poser()
    assert client.delete("/api/documents/d").status_code == 204
    dans_40_jours = datetime.utcnow() + timedelta(days=40)

    def passer():
        bilan = purger_corbeille(db_session, maintenant=dans_40_jours, uploads_root=racine, active=True)
        db_session.expire_all()
        return bilan.documents
    assert passer() == 1
    assert client.post("/api/documents/d/restore").status_code == 404
    assert rejeu_effacements.rejouer(db_session).a_faire == 0     # la base ne contredit pas le journal
    fichier = poser()                                             # la sauvegarde restaurée
    assert passer() == 0
    assert rejeu_effacements.rejouer(db_session, appliquer=True).a_remettre_a_la_corbeille == [("document", "d")]
    assert passer() == 1 and not fichier.exists()


# ─── Ce qui part à l'exploitant ───────────────────────────────────────────────

@pytest.fixture
def envois(monkeypatch):
    from services import alertes_exploitant
    recus = []
    monkeypatch.setattr(alertes_exploitant, "envoyer", lambda sujet, corps: recus.append((sujet, corps)) or True)
    return recus


def test_un_passage_sans_souci_n_envoie_rien(envois):
    assert signaler_a_l_exploitant(BilanCorbeille(active=True, jours=30, documents=3, fichiers=3), LUNDI) is False
    assert signaler_a_l_exploitant(BilanCorbeille(active=False, jours=30), LUNDI) is False
    assert signaler_a_l_exploitant(BilanCorbeille(active=False, jours=30, documents=3), MAINTENANT) is False
    assert signaler_a_l_exploitant(BilanCorbeille(active=False, jours=30, ignores=1), MAINTENANT) is False
    assert envois == []


@pytest.mark.parametrize("champs, attendus", [
    ({"erreurs": 1}, ["1 élément en échec"]),
    ({"ignores": 2}, ["2 éléments laissés de côté"]),
    ({"erreurs": 2, "ignores": 1}, ["2 éléments en échec", "1 élément laissé de côté"]),
])
def test_un_echec_ou_un_element_laisse_de_cote_part_a_chaque_passage(envois, champs, attendus):
    bilan = BilanCorbeille(active=True, jours=30, documents=1, references=2, fichiers=1, octets=3 * 1024 * 1024,
                           **champs)
    assert signaler_a_l_exploitant(bilan, MAINTENANT) is True
    (sujet, corps), = envois
    assert sujet.startswith("Synorix, purge de la corbeille : ") and all(a in sujet and a in corps for a in attendus)
    assert "Passage du 22/12/2026 (purge réelle)." in corps
    assert ("Effacé à ce passage : 1 pièce du coffre-fort, 2 références, 0 qualifications ; 1 fichier, 3,0 Mo."
            in corps)


def test_un_echec_en_simulation_part_aussi(envois):
    assert signaler_a_l_exploitant(BilanCorbeille(active=False, jours=30, erreurs=1), MAINTENANT) is True
    assert "simulation : rien n’est effacé" in envois[0][1] and "Compté à ce passage" in envois[0][1]


def test_la_simulation_qui_laisse_des_elements_le_rappelle_le_lundi(envois):
    assert signaler_a_l_exploitant(BilanCorbeille(active=False, jours=45, documents=4, qualifications=1), LUNDI)
    (sujet, corps), = envois
    assert "5 éléments supprimés" in sujet and "simulation" in sujet
    assert "45 jours" in corps and "SYNORIX_PURGE_AO_ACTIVE=1" in corps


def test_sans_adresse_d_exploitant_l_alerte_reste_au_journal(caplog):
    with caplog.at_level(logging.WARNING, logger="services.purge_corbeille"):
        assert signaler_a_l_exploitant(BilanCorbeille(active=True, jours=30, erreurs=1), MAINTENANT) is False
    assert "1 élément en échec" in caplog.text and "ALERTES_EMAIL" in caplog.text


# ─── Le passage quotidien ─────────────────────────────────────────────────────

def test_la_tache_est_planifiee_chaque_jour_et_signale_son_bilan(db_session, test_org, racine, monkeypatch):
    from services import purge_ao
    from tasks import celery_app
    entree = celery_app.conf.beat_schedule["durees-de-conservation-daily"]
    assert entree["task"] in celery_app.tasks             # son heure : test_t4_r13_celery_beat.py
    monkeypatch.setattr(purge_ao, "_racine_uploads", lambda: racine)
    monkeypatch.setenv("SYNORIX_PURGE_AO_ACTIVE", "1")
    db_session.add(Document(id="d", organization_id=test_org.id, type="kbis", file_name="k.pdf",
                            file_url=_adresse("d", test_org.id), status="valid",
                            deleted_at=datetime.utcnow() - timedelta(days=31)))
    db_session.commit()
    signales = []
    monkeypatch.setattr(purge, "signaler_a_l_exploitant", lambda bilan: signales.append(bilan) or True)
    res = celery_app.tasks[entree["task"]]()
    assert res["corbeille"]["documents"] == 1 and signales[0].documents == 1
    db_session.expire_all()
    assert db_session.get(Document, "d") is None
    assert os.environ["ALERTES_EMAIL"] == ""


def test_un_message_en_echec_ne_casse_pas_la_tache(db_session, test_org, racine, monkeypatch, caplog):
    from services import purge_ao
    from tasks import celery_app
    monkeypatch.setattr(purge_ao, "_racine_uploads", lambda: racine)

    def plante(bilan):
        raise RuntimeError("adresse du serveur de messagerie")
    monkeypatch.setattr(purge, "signaler_a_l_exploitant", plante)
    res = celery_app.tasks["tasks.conservation.appliquer_les_durees"]()
    assert res["corbeille"] is None
    assert "messagerie" not in caplog.text and "RuntimeError" in caplog.text
