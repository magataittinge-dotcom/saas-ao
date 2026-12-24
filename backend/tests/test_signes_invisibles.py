"""Un signe invisible collé d'un PowerPoint (\\x0b) ou d'un PDF (\\x0c, \\x01, \\ufffe) était enregistré sans rien dire, puis faisait échouer tous
les exports du mémoire : le client le découvrait le jour du dépôt. Même échec par le nom de l'entreprise, de l'AO, de l'acheteur ou du lot."""
import io
import json
import time
import zipfile

import pytest
from docx import Document as Word
from sqlalchemy import text
from sqlalchemy.orm import Session

from models.memoire import MemoireTechnique
from models.organization import Organization
from models.project import Project
from services.docx_exporter import build_memoire_docx
from services.texte_libre import sans_controles
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401

SIGNES = ["\x00", "\x01", "\x02", "\x0b", "\x0c", "\x1f", "\x7f", "\x92", "\ud800", "\ufffe", "\uffff", "\u2028"]
AO = "ao-signes"


@pytest.mark.parametrize("brut, rendu", [
    ("trois phases.\x0bPhase 1", "trois phases.\nPhase 1"),             # le retour à la ligne de PowerPoint
    ("fin de page\x0cPage 2", "fin de page\nPage 2"),                     # le saut de page d'un PDF
    ("un\u2028deux\u2029trois", "un\ndeux\ntrois"),
    ("a\x00b\x01c\x1fd\x7fe\ufffef\uffffg\ud800h", "abcdefgh"),
    ("l\x92offre \x93conforme\x94 \x96 25 \x80\x85", "l’offre “conforme” – 25 €…"),     # des signes de Windows mal lus
    ("à\tune\nligne\r près\u00a0: « œuvre » 😀", "à\tune\nligne\r près\u00a0: « œuvre » 😀"),
    ({"a\x01": ["b\x0bc", {"d": "e\x0c"}, 3, None, True]}, {"a": ["b\nc", {"d": "e\n"}, 3, None, True]}),
    (None, None), (12.5, 12.5), ("", ""),
])
def test_ce_que_devient_un_signe_invisible(brut, rendu):
    assert sans_controles(brut) == rendu


def test_un_long_texte_plein_de_signes_se_nettoie_vite():
    debut = time.perf_counter()
    assert sans_controles("a\x01" * 1_000_000) == "a" * 1_000_000
    assert time.perf_counter() - debut < 2


def _texte_du_word(octets: bytes) -> str:
    return "\n".join(p.text for p in Word(io.BytesIO(octets)).paragraphs)


@pytest.mark.parametrize("signe", SIGNES, ids=ascii)
def test_un_word_se_fait_quel_que_soit_le_champ_qui_porte_le_signe(signe):
    """Même un texte arrivé sans passer par la base : le Word entier échouait pour un seul signe."""
    sale = f"avant{signe}après"
    word = _texte_du_word(build_memoire_docx(
        {"preambule": sale, "partie_a": {"implantation": f"## {sale}\n- {sale}\n\n| {sale} | b |\n|---|---|\n| c | {sale} |"}, "partie_b": {},
         "partie_c": {"methodologie": f"[À COMPLÉTER : {sale}]"}},
        sale, sale, lot_name=sale, maitre_ouvrage=sale, org_address=sale, org_siret=sale, objet_marche=sale, map_caption=sale))
    propre = sans_controles(sale)
    assert propre in word and sans_controles(sale, " ") in word and signe not in word


@pytest.fixture
def ao(db_session, test_org):
    db_session.add(Project(id=AO, organization_id=test_org.id, name="Nom\x0bprovisoire", selected_lot="lot1", selected_lot_name="Lot 01\x02 — Gros\x0bœuvre"))
    db_session.flush()
    db_session.add(MemoireTechnique(id="mem-signes", project_id=AO, lot="lot1", version=1,
                                    content_json={"preambule": "Texte.", "partie_a": {}, "partie_b": {}, "partie_c": {}}))
    db_session.commit()
    return AO


@pytest.mark.parametrize("signe", SIGNES, ids=ascii)
def test_un_texte_colle_s_enregistre_propre_et_tous_les_exports_sortent(client, ao, monkeypatch, signe):
    monkeypatch.setattr("routers.export.soffice_available", lambda: False)
    monkeypatch.setattr("services.pdf_export.docx_numerote", lambda octets: octets)
    corps = {"content_json": {"preambule": f"Le chantier se déroule en trois phases.{signe}Phase 1 : dépose.", "partie_a": {}, "partie_b": {}, "partie_c": {}}}
    reponse = client.patch(f"/api/projects/{ao}/memoire", content=json.dumps(corps), headers={"content-type": "application/json"})
    assert reponse.status_code == 200, reponse.text
    attendu = f"trois phases.{sans_controles(signe)}Phase 1"
    assert attendu in client.get(f"/api/projects/{ao}/memoire").json()["content_json"]["preambule"]
    for chemin in ("export/docx", "memoire/export-docx", "export/zip"):
        fichier = client.get(f"/api/projects/{ao}/{chemin}")
        assert fichier.status_code == 200, chemin
        octets = fichier.content
        if chemin.endswith("zip"):
            archive = zipfile.ZipFile(io.BytesIO(octets))
            octets = archive.read(next(n for n in archive.namelist() if n.endswith(".docx")))
        word = _texte_du_word(octets)
        assert attendu in word and "Lot 01 — Gros œuvre" in word, chemin


def test_aucun_champ_ne_garde_un_signe_invisible(client, db_session, test_org, ao):
    """D'où qu'il vienne : un écran, l'annuaire des entreprises, un nom lu dans le règlement. Un nom reste sur une ligne."""
    cree = client.post("/api/projects", content=json.dumps({"name": "École\x0bJean\x01 Moulin", "maitre_ouvrage": "Ville\x00 de Reims"}),
                       headers={"content-type": "application/json"}).json()
    assert (cree["name"], cree["maitre_ouvrage"]) == ("École Jean Moulin", "Ville de Reims")
    modifie = client.patch(f"/api/projects/{cree['id']}", content=json.dumps({"name": "Mairie\x0cannexe"}), headers={"content-type": "application/json"})
    assert modifie.json()["name"] == "Mairie annexe"
    org = db_session.get(Organization, test_org.id)
    projet = db_session.get(Project, ao)
    org.name, projet.infos_marche = "Dupré\x0bet fils", {"objet": "Réfection\x02 de la toiture", "lots": ["Gros\x0bœuvre"]}
    db_session.commit()
    assert (org.name, projet.infos_marche) == ("Dupré et fils", {"objet": "Réfection de la toiture", "lots": ["Gros\nœuvre"]})
    projet.infos_marche = None                                  # un champ vidé reste vidé
    db_session.commit()
    assert projet.infos_marche is None


def test_un_caractere_nul_ne_fait_plus_echouer_l_ecriture(moteur):  # noqa: F811
    with Session(moteur) as db:
        db.add(Organization(id="org-nul", name="BTP\x00 Dupré"))
        db.commit()
        assert db.execute(text("select name from organizations where id = 'org-nul'")).scalar() == "BTP Dupré"
