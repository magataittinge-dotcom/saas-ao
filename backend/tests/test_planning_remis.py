"""Le planning que le règlement demande à part du mémoire : son propre fichier, tiré du calendrier que le mémoire écrit.

Sur un vrai règlement (décembre 2026), « Le planning détaillé » était l'une des quatre pièces de l'offre, sous peine de rejet, et le dossier
téléchargé ne le contenait pas : l'écran disait « rien à joindre ici »."""
import io
import zipfile
from types import SimpleNamespace

import pytest
from docx import Document as Word
from docx.enum.section import WD_ORIENT
from pypdf import PdfReader

from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from routers import export
from services import memoire_markdown as md
from services.calendrier_ecrit import phases_ecrites
from services.checklist_typology import classer
from services.marque_ia import VALEUR
from services.pdf_export import PdfConversionError, docx_to_pdf, soffice_available
from services.planning_remis import du_memoire, en_word, nomme_un_planning
from services.signature_demandee import sans_dire_signe
from tests.test_pieces_ajoutees import _ajouter, _deposer
from tests.test_pieces_par_lot import AO, _liste, _refaire, _zip, ao  # noqa: F401

reel = pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")

CALENDRIER = """Nous tenons le délai avec une équipe de cinq ouvriers.

### Phasage

| Semaines | Tâches | Ouvriers |
|---|---|---|
| S1–S3 | Préparation, déclarations | 2 |
| S4 à S6 | Terrassements | 5 |
| S7 | Repli | [À COMPLÉTER : effectif du repli] |

### Aléas

| Aléa | Parade |
|---|---|
| Pluie | Pompage |

### Jalons

| Jalon | Échéance |
|---|---|
| Plateforme reçue | Fin S6 |
| Levée des réserves | 12/03 |

| Commande | Besoin |
|---|---|
| Géotextile | S4 |
| Clôture | S1 |
"""


def _phases(texte):
    return [(p["nom"], p["debut_semaine"], p["duree_semaines"]) for p in phases_ecrites(texte)]


def _tableau(entetes, *rangees):
    return "\n".join(f"| {' | '.join(r)} |" for r in (entetes, ["---"] * len(entetes), *rangees))


# ─── Le calendrier écrit ─────────────────────────────────────────────────────

def test_les_phases_se_relisent_dans_le_calendrier_du_memoire():
    assert _phases(CALENDRIER) == [("Préparation, déclarations", 1, 3), ("Terrassements", 4, 3), ("Repli", 7, 1)]


@pytest.mark.parametrize("ecrit, lu", [
    ("S5 à S7 (30/09 au 18/10)", [(5, 3)]), ("S1-S4", [(1, 4)]), ("Semaines 2 à 4", [(2, 3)]), ("semaine 9", [(9, 1)]), ("S8, avant les enrobés", [(8, 1)]),
    ("S5, S6 et S7", [(5, 3)]), ("S1 à S2, puis S9", [(1, 2), (9, 1)]), ("S4 – 30/08", [(4, 1)]),
    ("Avant S36", []), ("À partir de S5", []), ("Dès la S4", []), ("Fin S6", [(6, 1)]), ("S1 à S3, réception avant S9", [(1, 3)]),
    # une durée, une date, un intervalle à l'envers : aucune semaine n'est inventée
    ("3 semaines", []), ("3", []), ("29/07 au 30/08", []), ("S6 à S4", []), ("S0", []),
])
def test_les_semaines_d_une_rangee(ecrit, lu):
    texte = _tableau(["Phase", "Semaines"], ["Gros œuvre", ecrit], ["Repères", "S20"], ["Réception", "S30"])
    assert [(debut, duree) for nom, debut, duree in _phases(texte) if nom == "Gros œuvre"] == lu


def test_seul_un_tableau_de_semaines_donne_des_phases():
    assert _phases(_tableau(["Jalon", "Échéance"], ["Réseaux posés", "Fin de S6"], ["Fond de forme", "S7"], ["Enrobés", "S9"])) == []
    assert _phases(_tableau(["Phase", "Semaines"], ["Préparation", "S1"], ["Travaux", "8 semaines"])) == []      # une seule se place
    assert _phases("Les travaux durent de S1 à S8.") == []
    # le premier qui convient, même après un autre
    assert _phases(_tableau(["Moyen", "Nombre"], ["Pelle", "2"]) + "\n\n" + CALENDRIER)[0] == ("Préparation, déclarations", 1, 3)


def test_un_long_detail_ne_va_pas_dans_le_dessin():
    long_ = "Terrassements : décapage de la terre végétale, fouille en pleine masse, évacuation des déblais, réglage de la plateforme"
    lues = _phases(_tableau(["Phase", "Période"], [long_, "S1 à S2"], ["Lot 2 : pose", "S3"], ["[À COMPLÉTER : phase]", "S4"], ["m" * 200, "S5"]))
    assert [nom for nom, *_ in lues[:2]] == ["Terrassements", "Lot 2 : pose"]
    assert len(lues) == 3 and len(lues[2][0]) <= 90


def test_les_phases_saisies_passent_avant_celles_du_texte():
    saisies = [{"nom": "Ma phase", "duree_semaines": 4}]
    contenu = {"partie_c": {"delai": CALENDRIER}}
    assert du_memoire(contenu, {"gantt_phases": saisies}).phases == saisies
    assert len(du_memoire(contenu, {"gantt_phases": []}).phases) == 3
    assert du_memoire({}, {"gantt_phases": saisies}) == (saisies, [], False)


def test_les_tableaux_dates_suivent_avec_leur_intertitre():
    tableaux = du_memoire({"partie_c": {"delai": CALENDRIER}}, None).tableaux
    assert ["".join(s.texte for s in b.segments) for b in tableaux if isinstance(b, md.Titre)] == ["Phasage", "Jalons"]
    assert [type(b) for b in tableaux] == [md.Titre, md.Tableau, md.Titre, md.Tableau, md.Tableau]


def test_les_tableaux_sont_ceux_du_calendrier_dessine():
    court = _tableau(["Phase", "Semaines"], ["Préparation", "S1 à S3"], ["Travaux", "S4 à S7"])
    lu = du_memoire({"partie_b": {"respect_planning": CALENDRIER}, "partie_c": {"delai": court}}, {})
    assert len(lu.phases) == 3 and [len(b.lignes) for b in lu.tableaux if isinstance(b, md.Tableau)] == [3, 2, 2]


def test_un_autre_chapitre_peut_porter_le_calendrier():
    assert du_memoire({"partie_b": {"respect_planning": CALENDRIER}, "partie_c": {"delai": ""}}, {}).phases
    assert du_memoire({"partie_a": {"materiel": CALENDRIER}}, {}) is None       # ce n'est pas là que le mémoire parle du délai
    assert du_memoire({"partie_c": {"delai": "Dix semaines."}}, {}) is None
    assert du_memoire(None, None) is None


# ─── Le fichier ──────────────────────────────────────────────────────────────

def _word(contenu=CALENDRIER, **autres) -> bytes:
    faits = {"nom": "Planning détaillé", "marche": "Réfection de la cour de l'école", "lot": "Lot 01 : Gros œuvre", "org_name": "Martin TP"}
    return en_word(du_memoire({"partie_c": {"delai": contenu}}, {}), **{**faits, **autres})


def _texte(paragraphe) -> str:
    return paragraphe.text.replace("\u00a0", " ")


def test_le_fichier_est_une_page_couchee_au_nom_du_candidat():
    octets = _word()
    doc = Word(io.BytesIO(octets))
    [section] = doc.sections
    assert section.orientation == WD_ORIENT.LANDSCAPE and section.page_width > section.page_height
    assert [_texte(p) for p in doc.paragraphs[:3]] == ["Planning détaillé", "Réfection de la cour de l'école, Lot 01 : Gros œuvre", "Candidat : Martin TP"]
    assert [len(t.rows) for t in doc.tables] == [4, 3, 3]
    [dessin] = doc.inline_shapes
    assert abs(dessin.width - (section.page_width - section.left_margin - section.right_margin)) < 10_000
    assert "Terrassements (S4 à S6, 3 sem.)" in dessin._inline.docPr.get("descr")


def test_il_porte_la_marque_et_ne_nomme_ni_le_memoire_ni_l_outil():
    with zipfile.ZipFile(io.BytesIO(_word())) as z:
        assert VALEUR in z.read("docProps/custom.xml").decode()
        textes = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xml"))
    assert "Synorix" not in textes and "Mémoire technique" not in textes
    assert "Planning détaillé — Réfection de la cour" in textes


@pytest.mark.parametrize("phrase, espacees", [("Ces semaines ne sont pas consécutives.", True), ("", False)])
def test_des_semaines_non_consecutives_le_disent_aussi_dans_le_fichier(phrase, espacees):
    assert du_memoire({"partie_c": {"delai": f"{CALENDRIER}\n{phrase}"}}, None).espacees is espacees
    assert du_memoire({"partie_c": {"delai": f"{CALENDRIER}\n{phrase}"}}, {"gantt_phases": [{"nom": "La mienne", "duree_semaines": 2}]}).espacees is False


def test_sans_raison_sociale_le_candidat_reste_a_completer():
    assert _texte(Word(io.BytesIO(_word(org_name=""))).paragraphs[2]) == "Candidat : À compléter : raison sociale"


def test_sans_dessin_les_tableaux_de_dates_suffisent():
    doc = Word(io.BytesIO(_word(_tableau(["Phase", "Période"], ["Préparation", "29/07 au 30/08"], ["Travaux", "02/09 au 27/09"]))))
    assert len(doc.tables) == 1 and not doc.inline_shapes


@reel
def test_le_pdf_tient_sur_une_page_couchee():
    lecteur = PdfReader(io.BytesIO(docx_to_pdf(_word())))
    [page] = lecteur.pages
    assert page.mediabox.width > page.mediabox.height
    texte = page.extract_text()
    assert "Page 1 / 1" in texte and "Levée des réserves" in texte


# ─── Le dossier à remettre ───────────────────────────────────────────────────

def _demander(db, org, *, contenu=CALENDRIER, variables=None, memoire=True, **piece):
    """Le règlement demande le planning entre l'acte d'engagement et la DPGF ; le mémoire est écrit."""
    db.add(ComplianceItem(id="planning", project_id=AO, exigence_text="Remettre le planning détaillé", category="offre", priority="obligatoire",
                          status="non_couvert", lot="_commun", source_document="RC.pdf", source_page=6, source_excerpt="5.0a Le planning détaillé",
                          piece={"type": "planning", "nom": "planning détaillé", "quand": "depot", **piece}))
    if memoire:
        db.add(MemoireTechnique(id="m1", project_id=AO, lot="lot1", content_json={"partie_c": {"delai": contenu}}, variables=variables or {}))
    db.commit()
    _refaire(db, org)


def _a_l_ecran(client):
    return sorted(f"{p['dossier']}/{p['nom']}" for p in client.get(f"/api/projects/{AO}/export/detail").json()["pieces_zip"])


def _controle(client):
    return [l for l in client.get(f"/api/projects/{AO}/export/controle-fichiers").json()["lignes"] if l["type"] == "a_joindre"]


@pytest.fixture
def pdf(monkeypatch):
    """LibreOffice simulé : le Word qu'il reçoit."""
    recus = []
    monkeypatch.setattr(export, "soffice_available", lambda: True)
    monkeypatch.setattr(export, "docx_to_pdf", lambda word: recus.append(word) or b"%PDF-1.4")
    return recus


def test_le_planning_demande_a_part_part_dans_son_fichier(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org)
    [ligne] = [l for l in _liste(client) if l["document_type_required"] == "planning"]
    assert ligne["details"] == "Planning détaillé"
    noms, avertis = _zip(client)
    assert noms == _a_l_ecran(client)
    assert "02_Offre/01_Planning_detaille.pdf" in noms and "02_Offre/02_Memoire_technique.pdf" in noms
    assert not any("lanning" in a for a in avertis) and _controle(client) == []
    [planning] = [w for w in pdf if Word(io.BytesIO(w)).paragraphs[0].text == "Planning détaillé"]
    assert _texte(Word(io.BytesIO(planning)).paragraphs[1]) == "AO, Lot 01 : Gros œuvre"


def test_un_planning_demande_signe_ne_s_annonce_pas_signe(client, ao, test_org, pdf):  # noqa: F811
    """« 05_Planning_previsionnel_d_execution_signe.pdf » : personne ne l'avait signé, et aucun écran ne le disait."""
    a_signer = lambda: [l for l in client.get(f"/api/projects/{AO}/export/controle-fichiers").json()["lignes"] if l["type"] == "a_signer"]     # noqa: E731
    _demander(ao, test_org, nom="Planning prévisionnel d'exécution signé")
    ao.query(ComplianceItem).filter(ComplianceItem.id == "planning").update({"source_excerpt": "Le planning prévisionnel d'exécution signé"})
    ao.commit()
    _refaire(ao, test_org)
    [ligne] = [l for l in _liste(client) if l["document_type_required"] == "planning"]
    assert (ligne["details"], ligne["signature_demandee"]) == ("Planning prévisionnel d'exécution signé", True)
    assert "02_Offre/01_Planning_previsionnel_d_execution.pdf" in _zip(client)[0]
    assert any(Word(io.BytesIO(w)).paragraphs[0].text == "Planning prévisionnel d'exécution" for w in pdf)
    [dit] = a_signer()
    assert dit["fichier"].endswith("/02_Offre/01_Planning_previsionnel_d_execution.pdf") and dit["source"]["document"] == "RC.pdf"
    _deposer(client, _ajouter(client, "Planning"), "planning signé.pdf")
    assert a_signer() == [] and any("planning_signe" in n for n in _zip(client)[0])          # le sien garde son nom


def test_sans_signature_demandee_rien_a_signer(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org)
    assert [l["type"] for l in client.get(f"/api/projects/{AO}/export/controle-fichiers").json()["lignes"] if l["type"] == "a_signer"] == []


@pytest.mark.parametrize("nom, attendu", [
    ("Planning prévisionnel d'exécution signé", "Planning prévisionnel d'exécution"), ("Note méthodologique (signée)", "Note méthodologique"),
    ("Planning dûment daté et signé par le candidat", "Planning"), ("Planning détaillé", "Planning détaillé"), ("Plan de signalisation", "Plan de signalisation"),
    ("Note sur le désigné", "Note sur le désigné"), ("signé", "signé"), (None, "")])
def test_un_nom_qui_ne_dit_plus_signe(nom, attendu):
    assert sans_dire_signe(nom) == attendu


def test_conversion_impossible_le_word_part(client, ao, test_org, monkeypatch):  # noqa: F811
    def occupe(_word):
        raise PdfConversionError("occupé")
    monkeypatch.setattr(export, "soffice_available", lambda: True)
    monkeypatch.setattr(export, "docx_to_pdf", occupe)
    _demander(ao, test_org)
    assert "02_Offre/01_Planning_detaille.docx" in _zip(client)[0]


def test_celui_du_client_prend_sa_place(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org)
    autre, ligne = _ajouter(client, "Note de calcul"), _ajouter(client, "Planning d’exécution")
    _deposer(client, autre, "note.pdf")
    assert "02_Offre/01_Planning_detaille.pdf" in _zip(client)[0]       # la ligne attend encore son fichier
    _deposer(client, ligne, "planning.pdf")
    noms, avertis = _zip(client)
    [sien] = [n for n in noms if "lanning" in n]
    assert sien in ("02_Offre/01_planning.pdf", "02_Offre/02_planning.pdf") and noms == _a_l_ecran(client)   # deux ajouts : l'un ou l'autre d'abord
    assert not any("lanning" in a for a in avertis) and _controle(client) == []


def test_un_memoire_sans_calendrier_le_dit_avant_et_apres_le_telechargement(client, ao, test_org, pdf):  # noqa: F811
    _demander(ao, test_org, contenu="Dix semaines.")
    noms, avertis = _zip(client)
    assert not any("lanning" in n for n in noms)
    assert [a for a in avertis if "lanning" in a] == ["Planning détaillé : donnez vos phases à l’étape Rédiger, ou ajoutez le vôtre à l’étape Pièces"]
    [ligne] = _controle(client)
    assert ligne["fichier"] == "Planning détaillé" and ligne["source"] == {"type": "exigence", "id": "planning", "document": "RC.pdf", "page": 6}


@pytest.mark.parametrize("cas", [
    {"quand": "attribution"},                                   # le titulaire le remettra
    {"si": "autre", "contenu": "Dix semaines."},                # demandé dans un cas particulier : rien à réclamer
    {"memoire": False},                                         # l'avertissement du mémoire suffit
])
def test_rien_n_est_joint_ni_reclame_a_tort(client, ao, test_org, pdf, cas):  # noqa: F811
    _demander(ao, test_org, **cas)
    noms, avertis = _zip(client)
    assert not any("lanning" in n for n in noms) and not any("lanning" in a for a in avertis) and _controle(client) == []


def test_sans_demande_le_planning_reste_dans_le_memoire(client, ao, pdf):  # noqa: F811
    ao.add(MemoireTechnique(id="m1", project_id=AO, lot="lot1", content_json={"partie_c": {"delai": CALENDRIER}}, variables={}))
    ao.commit()
    assert not any("lanning" in n for n in _zip(client)[0])


@pytest.mark.parametrize("nom, libelle", [
    ("planning détaillé", "Planning détaillé"), ("Calendrier d’exécution", "Calendrier d’exécution"), ("Planning proposé", "Planning prévisionnel"),
    ("Proposition de planning sur la base du planning prévisionnel", "Planning prévisionnel"), ("", "Planning prévisionnel"),
    ("Planning " + "très " * 20, "Planning prévisionnel"),
])
def test_la_piece_garde_le_nom_du_reglement(nom, libelle):
    lue = classer(SimpleNamespace(exigence_text="Remettre un planning", piece={"type": "planning", "nom": nom}))
    assert (lue.group, lue.label) == ("synorix", libelle)


def test_ce_qui_nomme_un_planning():
    assert nomme_un_planning("Planning_travaux.pdf") and nomme_un_planning(None, "Mon calendrier") and nomme_un_planning("GANTT")
    assert not nomme_un_planning("Note de calcul", None)
