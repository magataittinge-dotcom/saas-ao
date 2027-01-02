"""Le cadre Word de l'acheteur, du dossier au fichier remis : l'écran le dit, le Word, le PDF et le ZIP le portent, l'entreprise peut
préférer la mise en page habituelle. Données inventées."""
import copy
import io
import re
import zipfile

import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from docx.shared import Cm

from database import engine
from models.checklist_item import ChecklistItem
from models.document import Document as VaultDocument
from models.memoire import MemoireTechnique
from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import Project, ProjectDocument
from services import cadre_acheteur, export_donnees, file_storage, plan_dossier
from services.document_processor import texte_docx
from services.libreoffice_isole import PdfConversionError, convertir_en_docx, soffice_available
from services.parties_annoncees import listes_du_memoire, parties_des_listes
from services.plan_dossier import plan_de_la_redaction
from tests.cadre_fabrique import (
    EFFECTIF, ENVIRONNEMENT, HUMAINS, METHODE, NOM, TECHNIQUE, cadre, cadre_par_critere, contenu, lu, memoire_pour, tableur,
)
from tests.test_connexion_rendue_avant_envoi import _liberer_la_session_du_test

PID, MID = "proj-cadre", "memoire-cadre"
URL = f"/api/projects/{PID}"
BLOCS = ("1. Moyens humains et matériels", "Décrire l'équipe.", [("",)], "2. Méthodologie d'exécution", [("",)],
         "3. Démarche environnementale", [("",)])
TEXTE = "\n".join(b for b in BLOCS if isinstance(b, str))
reel = pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")


@pytest.fixture
def ao(db_session, test_org, tmp_path, monkeypatch):
    """Un AO, son mémoire rédigé, et `piece(nom, octets)` pour y poser un cadre."""
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr("routers.memoire.generate_location_map", lambda *a, **k: (None, None))
    db_session.add(Project(id=PID, organization_id=test_org.id, name="Groupe scolaire inventé", status="en_cours", current_step=7,
                           processing_status="ready"))
    db_session.add(MemoireTechnique(id=MID, project_id=PID, lot="", content_json=contenu(), version=1))
    db_session.commit()

    def piece(nom: str, octets: bytes, *, texte: str = TEXTE, fichier: str | None = None, **plus) -> None:
        (tmp_path / nom).write_bytes(octets)
        db_session.add(ProjectDocument(project_id=PID, type="cadre_reponse", file_url=fichier or f"/uploads/{nom}", file_name=nom,
                                       extracted_text=texte, **plus))
        db_session.commit()
    return piece


def etat(client) -> dict | None:
    r = client.get(f"{URL}/memoire/cadre")
    assert r.status_code == 200, r.text
    return r.json()


def word(client) -> bytes:
    r = client.get(f"{URL}/memoire/export-docx")
    assert r.status_code == 200, r.text
    return r.content


def dans_le_cadre(docx: bytes) -> bool:
    lignes = lu(docx)
    ecrit = [ligne for ligne in lignes if isinstance(ligne, list) and any(EFFECTIF in c for c in ligne)]
    return bool(ecrit) and "Décrire l'équipe." in lignes


# ── L'écran et le Word disent la même chose ───────────────────────────────────────

def test_sans_cadre_dans_le_dossier_rien_ne_change(client, ao):
    assert etat(client) is None and not dans_le_cadre(word(client))


def test_le_word_est_le_fichier_de_l_acheteur_rempli(client, ao):
    ao("Cadre de mémoire.docx", cadre(*BLOCS))
    assert etat(client) == {"documents": ["Cadre de mémoire.docx"], "rempli": True, "raison": None, "a_completer": []}
    assert dans_le_cadre(word(client))
    r = client.get(f"{URL}/export/docx")
    assert r.status_code == 200 and dans_le_cadre(r.content)


def test_un_long_planning_se_dessine_debout_dans_le_cadre(client, ao, db_session):
    """Réduit d'une page couchée à la largeur du cadre, il ne se lisait plus une fois imprimé."""
    db_session.get(MemoireTechnique, MID).variables = {"gantt_phases": [{"nom": "Maçonneries", "duree_semaines": 39}]}
    db_session.commit()

    def largeurs(docx):
        with zipfile.ZipFile(io.BytesIO(docx)) as z:
            dessins = [z.read(n).decode() for n in z.namelist() if n.endswith(".svg")]
        return [re.search(r'viewBox="0 0 (\d+)', d)[1] for d in dessins if "gantt-bar" in d]
    assert largeurs(word(client)) == ["728"]
    ao("Cadre.docx", cadre(*BLOCS))
    rempli = word(client)
    assert dans_le_cadre(rempli) and largeurs(rempli) == ["482"]


@pytest.mark.parametrize("nom, octets, raison", [
    ("Cadre.pdf", b"%PDF-1.4", "format"), ("Cadre.docx", b"abime", "ouverture"),
    ("Cadre.docx", cadre("Moyens humains et matériels", [("",)]), "titres"),
], ids=["pdf", "abîmé", "autres titres"])
def test_un_cadre_que_synorix_ne_remplit_pas_se_dit_et_le_memoire_part_quand_meme(client, ao, nom, octets, raison):
    ao(nom, octets)
    assert etat(client) == {"documents": [nom], "rempli": False, "raison": raison, "a_completer": []}
    assert EFFECTIF in "\n".join(p.text for p in Document(io.BytesIO(word(client))).paragraphs)


def test_un_cadre_en_tableur_se_remet_a_cote_du_memoire(client, ao):
    """Sa ligne est dans la liste des pièces (`tests/test_cadre_tableur.py`) : le mémoire, lui, garde sa mise en page."""
    ao("Cadre.xlsx", tableur())
    assert etat(client) is None and not dans_le_cadre(word(client))


def test_entre_un_word_et_un_pdf_le_word(client, ao):
    ao("Cadre.pdf", b"%PDF-1.4")
    ao("Cadre.docx", cadre(*BLOCS))
    assert etat(client)["documents"] == ["Cadre.docx"] and etat(client)["rempli"]


def test_un_chapitre_renomme_dans_le_plan_retrouve_sa_place(client, ao, db_session):
    """L'entreprise a changé les titres du plan : le cadre garde les siens, l'identifiant du chapitre fait le lien."""
    ids = [p["id"] for p in parties_des_listes(listes_du_memoire([{"texte": TEXTE, "source": {}, "cadre": True}]))]
    memoire = contenu()
    for p in memoire["_plan"]["parties"]:
        rang = [HUMAINS, METHODE].index(p["chapitre"]["id"])
        p["chapitre"] = {**p["chapitre"], "id": ids[rang], "titre": ("Notre équipe", "Notre façon de faire")[rang]}
    db_session.get(MemoireTechnique, MID).content_json = memoire
    db_session.commit()
    ao("Cadre.docx", cadre(*BLOCS))
    assert etat(client)["rempli"] and dans_le_cadre(word(client))


def test_le_chemin_d_une_piece_ne_sort_pas_des_depots(client, ao, tmp_path):
    dehors = tmp_path.parent / f"{tmp_path.name}-dehors.docx"
    dehors.write_bytes(cadre(*BLOCS))
    ao("Cadre.docx", b"", fichier=f"/uploads/../{dehors.name}")
    assert etat(client)["raison"] == "format" and not dans_le_cadre(word(client))


# ── Le choix de l'entreprise ──────────────────────────────────────────────────────

def test_la_mise_en_page_habituelle_puis_le_cadre_de_nouveau(client, ao, db_session):
    ao("Cadre.docx", cadre(*BLOCS))
    memoire = db_session.get(MemoireTechnique, MID)
    memoire.variables = {"gantt_phases": []}
    db_session.commit()
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": False}).status_code == 204
    assert etat(client) == {"documents": ["Cadre.docx"], "rempli": False, "raison": "choix", "a_completer": []} and not dans_le_cadre(word(client))
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": True}).status_code == 204
    assert dans_le_cadre(word(client))
    db_session.expire_all()
    assert db_session.get(MemoireTechnique, MID).variables == {"gantt_phases": []}


def test_le_choix_tient_apres_une_nouvelle_redaction():
    ancien = MemoireTechnique(variables={cadre_acheteur.CHOIX: False, "delai": "4 mois"})
    assert cadre_acheteur.garder_le_choix({"delai": "5 mois"}, ancien) == {"delai": "5 mois", cadre_acheteur.CHOIX: False}
    assert cadre_acheteur.garder_le_choix({cadre_acheteur.CHOIX: False}, MemoireTechnique(variables=None)) == {}


@pytest.mark.parametrize("corps", [{}, {"cadre": "non merci"}, {"cadre": True, "lot": "lot1"}])
def test_un_corps_inattendu_est_refuse(client, ao, corps):
    assert client.put(f"{URL}/memoire/mise-en-page", json=corps).status_code == 422


def test_le_cadre_d_une_autre_organisation_reste_inconnu(client, ao, db_session):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.get(Project, PID).organization_id = "org-voisine"
    db_session.commit()
    ao("Cadre.docx", cadre(*BLOCS))
    assert client.get(f"{URL}/memoire/cadre").status_code == 404
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": False}).status_code == 404
    db_session.expire_all()
    assert not db_session.get(MemoireTechnique, MID).variables


def test_sans_memoire_ni_etat_ni_choix(client, ao, db_session):
    db_session.delete(db_session.get(MemoireTechnique, MID))
    db_session.commit()
    ao("Cadre.docx", cadre(*BLOCS))
    assert etat(client) is None
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": False}).status_code == 404


# ── Un ancien Word passe par LibreOffice ──────────────────────────────────────────

@pytest.fixture
def libreoffice(monkeypatch):
    """`libreoffice(raison)` : la conversion échoue pour cette raison ; None : elle rend un cadre."""
    appels = []

    def regler(raison: str | None):
        def convertir(chemin, extension):
            appels.append(extension)
            if raison:
                raise PdfConversionError("LibreOffice est occupé.", raison)
            return cadre(*BLOCS)
        monkeypatch.setattr(cadre_acheteur, "convertir_en_docx", convertir)
        return appels
    cadre_acheteur._converti.cache_clear()
    yield regler
    cadre_acheteur._converti.cache_clear()


def test_un_ancien_word_ne_se_convertit_qu_une_fois(client, ao, libreoffice):
    appels = libreoffice(None)
    ao("Cadre.doc", b"\xd0\xcf\x11\xe0 un ancien Word")
    assert etat(client)["rempli"] and dans_le_cadre(word(client)) and etat(client)["rempli"]
    assert appels == [".doc"]


@pytest.mark.parametrize("raison", ["attente", "delai"])
def test_libreoffice_occupe_se_dit_et_se_reessaie(client, ao, libreoffice, raison):
    libreoffice(raison)
    ao("Cadre.doc", b"\xd0\xcf\x11\xe0 un ancien Word")
    for chemin in ("memoire/cadre", "memoire/export-docx", "export/docx", "memoire/export-pdf"):
        r = client.get(f"{URL}/{chemin}")
        assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0 and "PDF" not in r.json()["detail"], chemin
    libreoffice(None)
    assert etat(client)["rempli"]


def test_un_ancien_word_que_libreoffice_ne_lit_pas(client, ao, libreoffice):
    libreoffice("echec")
    ao("Cadre.doc", b"\xd0\xcf\x11\xe0 un ancien Word")
    assert etat(client) == {"documents": ["Cadre.doc"], "rempli": False, "raison": "ouverture", "a_completer": []} and not dans_le_cadre(word(client))


# ── Un cadre par critère ──────────────────────────────────────────────────────────

ANNEXES = {"Annexe critère 2.docx": TECHNIQUE, "Annexe critère 3.docx": ENVIRONNEMENT}


@pytest.fixture
def deux_cadres(ao, db_session, test_org):
    """Les deux annexes de l'acheteur, déposées dans le désordre, et le mémoire qui suit leur plan."""
    test_org.name = NOM
    textes = {}
    for nom in reversed(ANNEXES):
        octets = cadre_par_critere(*ANNEXES[nom])
        textes[nom] = texte_docx(io.BytesIO(octets))
        ao(nom, octets, texte=textes[nom])
    listes = [listes_du_memoire([{"texte": textes[nom], "source": {}, "cadre": True}])[0] for nom in ANNEXES]
    db_session.get(MemoireTechnique, MID).content_json = memoire_pour(*listes)
    db_session.commit()
    return ao


def _fichiers(octets: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(octets)) as archive:
        return {n: archive.read(n) for n in archive.namelist()}


def _reponses(docx: bytes) -> list[str]:
    return [ligne[1] for ligne in lu(docx) if isinstance(ligne, list) and ligne[1].startswith("Réponse à")]


def _chacun_les_siennes(fichiers: dict[str, bytes]) -> bool:
    technique, environnement = fichiers.values()
    questions = [[f"Réponse à {q}." for _points, _titre, *rangees in sous for q, *_ in rangees] for _n, _t, *sous in ANNEXES.values()]
    return [_reponses(technique), _reponses(environnement)] == questions and "Notre engagement." in lu(technique) and "Notre engagement." not in lu(
        environnement) and all(f"ENTREPRISE : {NOM}" in lu(octets) for octets in fichiers.values())


def test_chaque_critere_a_son_fichier_et_ses_chapitres(client, deux_cadres):
    assert etat(client) == {"documents": list(ANNEXES), "rempli": True, "raison": None, "a_completer": ["LOT"]}       # l'AO n'a pas de lots
    for route in ("memoire/export-docx", "export/docx"):
        r = client.get(f"{URL}/{route}")
        assert r.status_code == 200 and r.headers["Content-Type"] == "application/zip" and ".zip" in r.headers["Content-Disposition"]
        fichiers = _fichiers(r.content)
        assert list(fichiers) == ["01_Annexe_critere_2.docx", "02_Annexe_critere_3.docx"] and _chacun_les_siennes(fichiers)


def test_sans_numero_le_memoire_technique_se_lit_avant_l_environnemental(ao, db_session):
    """Brest : deux cadres en Word, déposés dans l'ordre alphabétique."""
    for nom, rubriques in (("Cadre de mémoire ENVIRONNEMENTAL.docx", ("- Catégories de déchets", "- Filières de recyclage")),
                           ("Cadre de mémoire TECHNIQUE.docx", ("- Moyens humains", "- Méthodologie"))):
        octets = cadre(*rubriques)
        ao(nom, octets, texte=texte_docx(io.BytesIO(octets)))
    suivi = cadre_acheteur.du_memoire(db_session, db_session.get(Project, PID), db_session.get(MemoireTechnique, MID))
    assert [f.nom for f in suivi.fichiers] == ["Cadre de mémoire TECHNIQUE.docx", "Cadre de mémoire ENVIRONNEMENTAL.docx"]


def test_le_cadre_d_une_action_propre_au_lot_complete_celui_du_memoire(ao, db_session, client):
    """Martigné : « Cadre de réponse - Action d'insertion - Lot 10 », trois questions, passait devant le cadre du mémoire technique, et les dix
    sous-critères notés restaient sans réponse."""
    projet = db_session.get(Project, PID)
    projet.lots_detectes, projet.selected_lot = [{"id": "lot3", "numero": "3", "nom": "Charpente"}, {"id": "lot10", "numero": "10", "nom": "Électricité"}], "lot10"
    db_session.get(MemoireTechnique, MID).lot = "lot10"
    grille = cadre("CADRE DE RÉPONSE DU MÉMOIRE TECHNIQUE", [("ARTICLE", "CRITÈRES", "POINTS DÉVELOPPÉS PAR LE CANDIDAT", "POINTS"),
                                                             ("2. TECHNIQUE", "2.1. Méthodologie¶Notation : 6", "", "6"), ("", "2.2. Moyens humains¶Notation : 6", "", "6")],
                   preparer=lambda doc: [setattr(c, "width", Cm(l)) for c, l in zip(doc.tables[0].columns, (3, 5, 8, 1.5))])
    action = cadre("ACTION D'INSERTION", "1. Accueil du stagiaire", "2. Partenaires de l'emploi", "3. Suivi de l'immersion")
    for nom, octets, lots in (("Action d'insertion - Lot 10.docx", action, ["10"]), ("Cadre de réponse du mémoire technique.docx", grille, ["all"])):
        ao(nom, octets, texte=texte_docx(io.BytesIO(octets)), related_lots=lots)
    suivi = cadre_acheteur.du_memoire(db_session, projet, db_session.get(MemoireTechnique, MID))
    assert [f.nom for f in suivi.fichiers] == ["Cadre de réponse du mémoire technique.docx", "Action d'insertion - Lot 10.docx"]
    chapitres = [p["chapitre"]["titre"] for p in client.get(f"{URL}/plan-memoire").json()["parties"] if p.get("chapitre")]
    assert list(dict.fromkeys(chapitres)) == ["Méthodologie", "Moyens humains", "Accueil du stagiaire", "Partenaires de l'emploi", "Suivi de l'immersion"]
    listes = listes_du_memoire([{"texte": texte_docx(io.BytesIO(o)), "source": {}, "cadre": True} for o in (grille, action)])
    db_session.get(MemoireTechnique, MID).content_json = memoire_pour(*listes)
    db_session.commit()
    rempli, _ = _fichiers(client.get(f"{URL}/export/docx").content).values()
    (methode, points), (humains, _) = [l[2:] for l in lu(rempli) if isinstance(l, list)][1:]
    assert (methode, points) == ("Réponse à Méthodologie.", "6") and "Réponse à Effectifs dédiés au chantier." in humains


@pytest.mark.parametrize("nom_du_lot,attendu", [("Cadre de mémoire - Lot 10.docx", "Cadre de mémoire - Lot 10.docx"), ("CMT-Lot 10.docx", "CMT-Lot 10.docx"),
                                                ("Cadre de réponse - Lot 10.docx", "Cadre du mémoire technique.docx")])
def test_le_cadre_de_memoire_du_lot_passe_toujours_avant_celui_de_tous(nom_du_lot, attendu):
    pieces = [ProjectDocument(id=n, type="cadre_reponse", file_name=n, related_lots=lots) for n, lots in
              (("Cadre du mémoire technique.docx", ["all"]), (nom_du_lot, ["10"]))]
    assert plan_dossier._cadres(pieces)[0].file_name == attendu
    assert plan_dossier._cadres(pieces[1:])[0].file_name == nom_du_lot


@pytest.mark.parametrize("nom, type_, lots, a_cote", [
    ("Cadre du mémoire technique.docx", "cadre_reponse", ["all"], True), ("Cadre du mémoire technique.docx", "cadre_reponse", ["10"], False),
    ("Cadre du mémoire technique.xlsx", "cadre_reponse", ["all"], False), ("Cadre de réponse.docx", "cadre_reponse", ["all"], False)])
def test_un_cadre_n_est_a_cote_que_d_un_cadre_de_memoire_de_tous_les_lots(nom, type_, lots, a_cote):
    action = ProjectDocument(id="a", type="cadre_reponse", file_name="Action d'insertion - Lot 10.docx", related_lots=["10"])
    assert plan_dossier.est_a_cote(action, [action, ProjectDocument(id="b", type=type_, file_name=nom, related_lots=lots)]) is a_cote


def test_un_renvoi_d_un_cadre_a_l_autre_nomme_le_fichier(client, deux_cadres, db_session):
    memoire = db_session.get(MemoireTechnique, MID)
    numeros = {p["titre"]: (p["partie"], p["sous_cle"], p["numero"]) for p in memoire.content_json["_plan"]["parties"]}
    (partie, cle, ici), (*_, tri) = numeros["Phasage et installation"], numeros["Identification et tri"]
    assert (ici, tri) == ("1.1", "3.1")
    memoire.content_json = {**memoire.content_json, partie: {**memoire.content_json[partie], cle: "Le phasage : 1.1. Le tri se lit au 3.1, la méthode au 1.2."}}
    db_session.commit()
    technique, _ = _fichiers(client.get(f"{URL}/export/docx").content).values()
    [dit] = [l[1] for l in lu(technique) if isinstance(l, list) and "Le tri se lit" in l[1]]
    assert dit == ("Le phasage : 1.1. Le tri se lit dans « Identification et tri » du fichier « Annexe critère 3 », "
                   "la méthode dans « Modes opératoires ».")


@pytest.mark.parametrize("pdf", [True, False], ids=["en PDF", "sans LibreOffice"])
def test_le_dossier_porte_les_deux_fichiers_et_l_ecran_les_annonce(client, deux_cadres, monkeypatch, pdf):
    recus = []

    def convertir(docx):
        if not pdf:
            raise PdfConversionError("Conversion indisponible.", "indisponible")
        recus.append(docx)
        return b"%PDF" + docx
    monkeypatch.setattr("routers.export.docx_to_pdf", convertir)
    monkeypatch.setattr("routers.export.soffice_available", lambda: True)
    annonces = [p for p in client.get(f"{URL}/export/detail").json()["pieces_zip"] if p["genre"] == "memoire"]
    assert [p["nom"] for p in annonces] == ["01_Annexe_critere_2.pdf", "02_Annexe_critere_3.pdf"]
    remis = {n.split("/", 2)[2]: o for n, o in _fichiers(client.get(f"{URL}/export/zip").content).items() if "02_Offre" in n}
    assert list(remis) == [p["nom"] if pdf else p["nom"].replace(".pdf", ".docx") for p in annonces]
    assert _chacun_les_siennes(dict(enumerate(recus)) if pdf else remis)


def test_la_liste_des_pieces_nomme_les_cadres_ou_le_memoire_s_ecrit(client, deux_cadres, db_session, tmp_path):
    """Vu sur un vrai dossier : deux annexes « à remplir obligatoirement », et l'étape « Pièces » n'en disait rien."""
    db_session.add_all(ChecklistItem(project_id=PID, document_type_required=t, details=t, status="non_applicable", document_group=g, source_kind="vault")
                       for t, g in (("memoire_technique", "synorix"), ("kbis", "fournir")))
    db_session.commit()

    def cadres() -> dict[str, list[str]]:
        return {l["document_type_required"]: l["cadres"] for l in client.get(f"{URL}/checklist").json()}
    assert cadres() == {"memoire_technique": list(ANNEXES), "kbis": []}
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": False}).status_code == 204
    assert cadres()["memoire_technique"] == []                  # l'entreprise garde la mise en page habituelle
    db_session.query(MemoireTechnique).delete()                 # pas encore rédigé
    db_session.commit()
    assert cadres()["memoire_technique"] == list(ANNEXES)
    (tmp_path / list(ANNEXES)[1]).unlink()
    assert cadres()["memoire_technique"] == []                  # l'un des deux ne se remplit pas : rien n'est promis


def test_les_passages_a_completer_se_disent_sur_le_premier_fichier_du_memoire(client, deux_cadres, db_session):
    memoire = db_session.get(MemoireTechnique, MID)
    memoire.content_json = {**memoire.content_json, "preambule": "[À COMPLÉTER : effectif]"}
    db_session.commit()
    [ligne] = [l for l in client.get(f"{URL}/export/controle-fichiers").json()["lignes"] if l["source"]["type"] == "memoire"]
    assert ligne["fichier"].split("/")[-1].startswith("01_Annexe_critere_2.") and ligne["nombre"] == 1


def test_un_chapitre_hors_des_cadres_garde_le_memoire_en_un_seul_fichier(client, deux_cadres, db_session):
    memoire = db_session.get(MemoireTechnique, MID)
    parties = memoire.content_json["_plan"]["parties"]
    ajoutee = {"partie": "partie_a", "sous_cle": "historique", "titre": "Histoire", "numero": "", "chapitre": {"id": "perso_1", "titre": "Notre histoire", "numero": "5"}}
    memoire.content_json = {**memoire.content_json, "partie_a": {**memoire.content_json["partie_a"], "historique": "Créée en 1998."},
                            "_plan": {"parties": [*parties, ajoutee]}}
    db_session.commit()
    lu_a_l_ecran = etat(client)
    assert (lu_a_l_ecran["rempli"], lu_a_l_ecran["raison"]) == (False, "titres")
    assert "Créée en 1998." in "\n".join(p.text for p in Document(io.BytesIO(word(client))).paragraphs)
    [annonce] = [p["nom"] for p in client.get(f"{URL}/export/detail").json()["pieces_zip"] if p["genre"] == "memoire"]
    assert "Memoire_technique" in annonce


def test_un_des_cadres_ne_s_ouvre_pas_il_est_nomme(client, deux_cadres, tmp_path):
    (tmp_path / "Annexe critère 3.docx").write_bytes(b"pas un Word")
    assert etat(client) == {"documents": ["Annexe critère 3.docx"], "rempli": False, "raison": "ouverture", "a_completer": []}
    assert Document(io.BytesIO(word(client)))                                   # un seul fichier, dans la mise en page habituelle


# ── Les pages se comptent dans les fichiers de l'acheteur ──────────────────────

DEUX_PAGES = "Ce mémoire technique est limité à 2 pages, hors annexes.\n"


def _limiter(db_session, *noms: str, phrase: str = DEUX_PAGES) -> None:
    for piece in db_session.query(ProjectDocument).filter(ProjectDocument.file_name.in_(noms)):
        piece.extracted_text = phrase + piece.extracted_text
    db_session.commit()


def _longueur(client) -> dict:
    """La même à « Relire » et à l'export."""
    export, relecture = (client.get(f"{URL}/{route}") for route in ("export/memoire-info", "memoire/relecture"))
    assert (export.status_code, relecture.status_code) == (200, 200), export.text + relecture.text
    lues = [{cle: r.json().get(cle) for cle in ("pages", "pages_comptees", "limite_pages", "depassement", "dessins_retires")} for r in (export, relecture)]
    assert lues[0] == lues[1]
    return lues[0]


def _ecrire(db_session, mots: int, chapitres: slice = slice(None)) -> None:
    """Chaque partie de ces chapitres à cette longueur."""
    memoire = db_session.get(MemoireTechnique, MID)
    neuf = copy.deepcopy(memoire.content_json)
    ids = list(dict.fromkeys(p["chapitre"]["id"] for p in neuf["_plan"]["parties"]))[chapitres]
    for p in neuf["_plan"]["parties"]:
        if p["chapitre"]["id"] in ids:
            neuf[p["partie"]][p["sous_cle"]] = " ".join(["chantier"] * mots)
    memoire.content_json = neuf
    db_session.commit()


def test_chaque_fichier_de_l_acheteur_a_sa_limite(client, deux_cadres, db_session):
    _limiter(db_session, *ANNEXES)
    longueur = _longueur(client)
    assert longueur["limite_pages"]["pages"] == 4 and longueur["pages"] == longueur["pages_comptees"] <= 4 and longueur["depassement"] is None
    assert longueur["limite_pages"]["precision"] == (
        "2 dans «\u00a0Annexe critère 2\u00a0», hors annexes, et 2 dans «\u00a0Annexe critère 3\u00a0», hors annexes")
    _ecrire(db_session, 600, slice(2, None))                       # le second déborde, et lui seul : le premier ne lui prête pas sa place
    longueur = _longueur(client)
    assert longueur["depassement"].endswith("pages pour 2 au plus dans «\u00a0Annexe critère 3\u00a0», hors annexes")
    _ecrire(db_session, 600)
    assert _longueur(client)["depassement"].count("Annexe critère") == 2


@pytest.mark.parametrize("technique, environnement, retires", [(20, 3, []), (3, 20, ["le dessin du planning"])])
def test_la_limite_d_un_fichier_n_ote_rien_aux_dessins_de_l_autre(client, deux_cadres, db_session, technique, environnement, retires):
    """Vingt pages pour le mémoire technique, trois pour l'environnemental : le planning dessiné du premier ne tenait pas dans le second."""
    for nom, pages in zip(ANNEXES, (technique, environnement)):
        _limiter(db_session, nom, phrase=DEUX_PAGES.replace("2 pages", f"{pages} pages"))
    memoire = db_session.get(MemoireTechnique, MID)
    partie = next(p for p in memoire.content_json["_plan"]["parties"] if "hasage" in p["titre"])
    calendrier = "| Phase | Semaines |\n|---|---|\n" + "\n".join(f"| Façade {n} | S{n} à S{n + 1} |" for n in range(1, 13))
    memoire.content_json = {**memoire.content_json, partie["partie"]: {**memoire.content_json[partie["partie"]], partie["sous_cle"]: calendrier}}
    db_session.commit()
    assert _longueur(client)["dessins_retires"] == retires
    assert ["Façade 12 (S12 à S13".encode() in _corps(docx) for docx in _fichiers(word(client)).values()] == [not retires, False]


@pytest.fixture
def chapitre_limite(ao, db_session):
    """« 1. Moyens humains et matériels : 1 page maximum » ; l'acheteur ne limite pas les deux autres chapitres."""
    texte = TEXTE.replace(BLOCS[0], f"{BLOCS[0]} : 1 page maximum")
    ao("Cadre.docx", cadre(f"{BLOCS[0]} : 1 page maximum", *BLOCS[1:]), texte=texte)
    db_session.get(MemoireTechnique, MID).content_json = memoire_pour(*listes_du_memoire([{"texte": texte, "source": {}, "cadre": True}]))
    db_session.commit()


@pytest.mark.parametrize("dans_son_cadre", [True, False])
def test_un_chapitre_a_sa_limite_et_lui_seul(client, chapitre_limite, db_session, dans_son_cadre):
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": dans_son_cadre}).status_code == 204
    ecran = client.get(f"{URL}/plan-memoire").json()
    assert [(c["nom"], c["pages"]) for c in ecran["limite_dossier"]["chapitres"]] == [("Moyens humains et matériels", 1)]
    assert ecran["resume"]["limite_pages"] is None and ecran["limite_dossier"]["source"]["extrait"] == f"{BLOCS[0]} : 1 page maximum"
    _ecrire(db_session, 900, slice(1, None))                        # les autres peuvent être longs
    longueur = _longueur(client)
    assert longueur["pages"] > 3 and longueur["pages_comptees"] == 1 and longueur["depassement"] is None
    assert longueur["limite_pages"]["chapitres"] == ecran["limite_dossier"]["chapitres"] and longueur["dessins_retires"] == []
    _ecrire(db_session, 600, slice(0, 1))
    assert _longueur(client)["depassement"].endswith("pages pour 1 au plus dans «\u00a0Moyens humains et matériels\u00a0»")
    _plan, limite = plan_de_la_redaction(db_session, db_session.get(Project, PID), "", [])
    assert limite["chapitres"] == ecran["limite_dossier"]["chapitres"]


@pytest.mark.parametrize("dans_son_cadre", [True, False])
def test_le_word_commence_un_chapitre_limite_en_haut_d_une_page(client, ao, db_session, dans_son_cadre):
    limite = f"{BLOCS[3]} : 1 page maximum"
    texte = TEXTE.replace(BLOCS[3], limite)
    ao("Cadre.docx", cadre(*BLOCS[:3], limite, *BLOCS[4:]), texte=texte)
    db_session.get(MemoireTechnique, MID).content_json = memoire_pour(*listes_du_memoire([{"texte": texte, "source": {}, "cadre": True}]))
    db_session.commit()
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": dans_son_cadre}).status_code == 204
    word = Document(io.BytesIO(client.get(f"{URL}/memoire/export-docx").content))
    tournent = [p.text for p in word.paragraphs if p.paragraph_format.page_break_before]
    assert "Méthodologie d'exécution" in tournent[-1] and len(tournent) == (1 if dans_son_cadre else 3)      # chez nous, le sommaire et le préambule aussi


def test_l_entreprise_passe_outre_la_limite_d_un_chapitre(client, chapitre_limite, db_session):
    _ecrire(db_session, 600)
    assert _longueur(client)["depassement"]
    plan = client.get(f"{URL}/plan-memoire").json()
    corps = {"parties": [{k: p[k] for k in ("cle", "titre", "retiree", "chapitre") if k in p} for p in plan["parties"]], "longueur": {"pages": 0, "dossier": 1}}
    r = client.put(f"{URL}/plan-memoire", json=corps)
    assert r.status_code == 200, r.text
    longueur = _longueur(client)
    assert (longueur["limite_pages"], longueur["depassement"]) == (None, None)


def test_l_ecran_du_plan_et_la_redaction_lisent_les_memes_limites(client, deux_cadres, db_session):
    _limiter(db_session, *ANNEXES)
    ecran = client.get(f"{URL}/plan-memoire").json()["limite_dossier"]
    assert ecran["precision"] == _longueur(client)["limite_pages"]["precision"]
    _plan, limite = plan_de_la_redaction(db_session, db_session.get(Project, PID), "", [])
    assert [(f["nom"], f["pages"], len(f["chapitres"])) for f in limite["fichiers"]] == [("Annexe critère 2", 2, 2), ("Annexe critère 3", 2, 2)]


def test_la_page_de_garde_de_l_acheteur_n_est_pas_comptee_et_l_ecran_le_dit(client, ao, db_session):
    garde = lambda doc: doc.paragraphs[0].add_run().add_break(WD_BREAK.PAGE)      # noqa: E731
    ao("Cadre.docx", cadre("Ville inventée", *BLOCS, preparer=garde), texte=DEUX_PAGES + TEXTE)
    longueur = _longueur(client)
    assert (longueur["pages"], longueur["pages_comptees"]) == (2, 1) and longueur["limite_pages"]["pages"] == 2
    assert longueur["limite_pages"]["precision"] == "hors annexes, sans la page de garde de l’acheteur"
    _limiter(db_session, "Cadre.docx", phrase=DEUX_PAGES.replace("hors annexes", "hors page de garde"))
    assert _longueur(client)["limite_pages"]["precision"] == "hors page de garde"          # dite une fois


def test_hors_du_cadre_la_mise_en_page_habituelle_se_compte(client, deux_cadres, db_session, monkeypatch):
    """L'entreprise l'a gardée, ou un cadre ne se remplit pas : la limite vaut alors pour le tout, garde et sommaire compris."""
    _limiter(db_session, *ANNEXES)
    _ecrire(db_session, 600)
    assert _longueur(client)["depassement"].count("au plus") == 2
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": False}).status_code == 204
    choisie = _longueur(client)
    assert choisie["depassement"].startswith(f"{choisie['pages']} pages pour 4 au plus") and choisie["depassement"].count("au plus") == 1
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": True}).status_code == 204
    (file_storage.UPLOADS_ROOT / "Annexe critère 3.docx").write_bytes(b"abime")
    assert _longueur(client) == choisie


@pytest.mark.parametrize("raison", ["attente", "echec"])
def test_un_ancien_word_se_compte_connexion_rendue(client, ao, libreoffice, db_session, test_user, monkeypatch, raison):
    """Trois secondes de LibreOffice la première fois ; occupé, le compte est celui de la mise en page habituelle."""
    libreoffice(None)
    ao("Cadre.doc", b"\xd0\xcf\x11\xe0 un ancien Word", texte=DEUX_PAGES + TEXTE)
    _liberer_la_session_du_test(db_session, test_user)
    prises, convertir = [], cadre_acheteur.convertir_en_docx
    monkeypatch.setattr(cadre_acheteur, "convertir_en_docx", lambda *a: prises.append(engine.pool.checkedout()) or convertir(*a))
    dans_le_cadre = _longueur(client)
    assert prises == [0] and dans_le_cadre["dessins_retires"] == []
    cadre_acheteur._converti.cache_clear()
    libreoffice(raison)
    assert _longueur(client)["dessins_retires"] == ["la page de garde", "le sommaire"]     # deux pages : un bandeau suffit


def test_le_word_remis_a_les_dessins_que_le_compte_annonce(client, ao, db_session, test_org):
    """Un cadre presque plein ne garde pas la place des dessins : l'écran les dit retirés, le fichier ne les porte pas."""
    db_session.add(MemoireConfig(organization_id=test_org.id, materiel="2 échafaudages de pied\nNacelle articulée", vehicules="Fourgon atelier"))
    consigne = "Décrire précisément la méthode, les étapes et les moyens. " * 60
    blocs = [consigne if b == "Décrire l'équipe." else b for b in BLOCS]
    ao("Cadre.docx", cadre(*blocs), texte=TEXTE)
    libre = _longueur(client)
    assert libre["dessins_retires"] == [] and b"<pic:pic" in _corps(word(client))
    _limiter(db_session, "Cadre.docx")
    assert _longueur(client)["dessins_retires"] == ["le dessin des matériels"] and b"<pic:pic" not in _corps(word(client))


@pytest.mark.parametrize("limite, retires", [(0, ["le dessin des matériels"]), (3, [])])
def test_un_chapitre_limite_ne_perd_que_ses_dessins(client, ao, db_session, test_org, limite, retires):
    """Une page pour la méthode n'ôte rien au chapitre des moyens, qui porte le dessin."""
    db_session.add(MemoireConfig(organization_id=test_org.id, materiel="2 échafaudages de pied\nNacelle articulée", vehicules="Fourgon atelier"))
    texte = TEXTE.replace(BLOCS[limite], f"{BLOCS[limite]} : 1 page maximum")
    ao("Cadre.docx", cadre(*(f"{b} : 1 page maximum" if n == limite else b for n, b in enumerate(BLOCS))), texte=texte)
    db_session.get(MemoireTechnique, MID).content_json = memoire_pour(*listes_du_memoire([{"texte": texte, "source": {}, "cadre": True}]))
    db_session.commit()
    assert _longueur(client)["dessins_retires"] == retires and (b"<pic:pic" in _corps(word(client))) == (not retires)


def _corps(docx: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        return archive.read("word/document.xml")


def test_la_mise_en_page_habituelle_vaut_pour_les_deux(client, deux_cadres):
    assert client.put(f"{URL}/memoire/mise-en-page", json={"cadre": False}).status_code == 204
    assert etat(client) == {"documents": list(ANNEXES), "rempli": False, "raison": "choix", "a_completer": []}
    assert Document(io.BytesIO(word(client)))
    assert len([p for p in client.get(f"{URL}/export/detail").json()["pieces_zip"] if p["genre"] == "memoire"]) == 1


def test_un_ancien_word_parmi_eux_que_libreoffice_ne_lit_pas_le_dossier_part_en_un_fichier(client, deux_cadres, libreoffice, db_session, tmp_path):
    """Le plan du dossier ne l'ouvre pas : il annonce les deux, l'archive porte le mémoire sous son nom."""
    piece = db_session.query(ProjectDocument).filter_by(file_name="Annexe critère 3.docx").one()
    piece.file_name, piece.file_url = "Annexe critère 3.doc", "/uploads/Annexe critère 3.doc"
    (tmp_path / "Annexe critère 3.doc").write_bytes(b"\xd0\xcf\x11\xe0 un ancien Word")
    db_session.commit()
    libreoffice("abandon")
    fichiers = [n.split("/", 2)[2] for n in _fichiers(client.get(f"{URL}/export/zip").content) if "02_Offre" in n]
    assert [n.rpartition(".")[0] for n in fichiers] == ["01_Memoire_technique"]


def test_les_annexes_choisies_sont_nommees_celles_d_un_autre_jamais(client, deux_cadres, db_session, test_org):
    db_session.add(Organization(id="autre-org", name="Une autre"))
    for ident, org, nom in (("fiche", test_org.id, "Fiche produit.pdf"), ("ailleurs", "autre-org", "Secret.pdf")):
        db_session.add(VaultDocument(id=ident, organization_id=org, type="autre", file_name=nom, file_url=f"/uploads/{nom}"))
    memoire = db_session.get(MemoireTechnique, MID)
    memoire.variables = {"annexe_document_ids": ["ailleurs", "fiche", "inconnue"]}
    db_session.commit()
    fichiers = _fichiers(client.get(f"{URL}/memoire/export-docx").content)
    lignes = [l for octets in fichiers.values() for l in lu(octets) if isinstance(l, str) and "Annexes associées" in l]
    assert len(lignes) == 4 and all(l.endswith("pages : Fiche produit.pdf") for l in lignes)


def _memoire_du_zip(client) -> tuple[bytes, str]:
    r = client.get(f"{URL}/export/zip")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        nom = next(n for n in archive.namelist() if "emoire_technique" in n)
        return archive.read(nom), r.headers.get("X-Export-Warnings", "")


def test_le_dossier_porte_le_cadre_rempli_et_part_meme_si_libreoffice_est_occupe(client, ao, libreoffice, monkeypatch):
    def pas_de_pdf(*_a, **_k):
        raise PdfConversionError("Conversion indisponible.", "indisponible")
    monkeypatch.setattr("routers.export.docx_to_pdf", pas_de_pdf)        # le ZIP porte alors le Word
    ao("Cadre.doc", b"\xd0\xcf\x11\xe0 un ancien Word")
    libreoffice(None)
    memoire, avertis = _memoire_du_zip(client)
    assert dans_le_cadre(memoire) and "habituelle" not in avertis
    cadre_acheteur._converti.cache_clear()
    libreoffice("attente")
    memoire, avertis = _memoire_du_zip(client)
    assert not dans_le_cadre(memoire) and EFFECTIF in "\n".join(p.text for p in Document(io.BytesIO(memoire)).paragraphs)
    assert "habituelle" in avertis


def test_le_pdf_d_un_cadre_rempli_se_fait_en_une_fois(client, ao, monkeypatch):
    """Ses titres et ses sauts de page sont ceux de l'acheteur : la reprise du sommaire et des titres laissés seuls ne le touche pas."""
    from services import pdf_export
    from tests.test_word_sommaire import _pdf
    recus = []

    def convertir(docx, *_a):
        recus.append(docx)
        return _pdf(["Un texte.", "2. Méthodologie d'exécution"], ["La suite."], signets=[("2. Méthodologie d'exécution", 1)])
    monkeypatch.setattr(pdf_export, "_convertir", convertir)

    def en_titres(doc):
        for p in doc.paragraphs:
            if p.text[:2] in ("1.", "2.", "3."):
                p.style = "Heading 1"
    ao("Cadre.docx", cadre(*BLOCS, preparer=en_titres))
    docx = word(client)
    recus.clear()
    assert pdf_export.docx_to_pdf(docx) and recus == [docx]


def test_l_export_de_toutes_les_donnees_ne_depend_pas_de_libreoffice(client, ao, libreoffice, db_session, test_org):
    appels = libreoffice("attente")
    ao("Cadre.doc", b"\xd0\xcf\x11\xe0 un ancien Word")
    projet, memoire = db_session.get(Project, PID), db_session.get(MemoireTechnique, MID)
    from routers.memoire import build_project_memoire_docx
    assert build_project_memoire_docx(projet, memoire, test_org, db_session, carte=False) and appels == []
    assert "build_project_memoire_docx(" in open(export_donnees.__file__, encoding="utf-8").read()


@reel
def test_un_vrai_ancien_word_rempli_puis_en_pdf(client, ao, tmp_path):
    """LibreOffice écrit le cadre en .odt, le relit, et le mémoire rempli passe en PDF : tous les textes y sont."""
    source = tmp_path / "source.docx"
    source.write_bytes(cadre(*BLOCS))
    import subprocess
    subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp_path}/profil", "--headless", "--convert-to", "odt", "--outdir", str(tmp_path),
                    str(source)], check=True, capture_output=True, timeout=90)
    assert lu(convertir_en_docx(tmp_path / "source.odt", ".odt"))
    ao("Cadre.odt", (tmp_path / "source.odt").read_bytes())
    assert etat(client)["rempli"] and dans_le_cadre(word(client))
    r = client.get(f"{URL}/memoire/export-pdf")
    assert r.status_code == 200, r.text
    from pypdf import PdfReader
    texte = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages).split())
    for mots in ("Décrire l'équipe.", EFFECTIF, "Nous suivons trois phases.", "3. Démarche environnementale", "Notre engagement."):
        assert mots in texte, mots


@pytest.mark.parametrize("profil, dit", [
    ({"effectifs_par_categorie": [{"categorie": "ouvrier", "effectif": 9}, {"categorie": "encadrement", "effectif": "2"}]}, "11"),
    ({"chiffre_affaires": [{"annee": "2024", "montant": "1", "effectif_moyen": 7}, {"annee": "2025", "montant": "2", "effectif_moyen": 8}]}, "8"),
    ({"effectifs_par_categorie": [{"categorie": "ouvrier", "effectif": 9}], "chiffre_affaires": [{"annee": "2025", "effectif_moyen": 8}]}, "9"),
    ({"effectifs_par_categorie": [{"categorie": "ouvrier", "effectif": None}]}, ""), ({}, "")])
def test_l_effectif_vient_de_mon_entreprise(db_session, test_org, profil, dit):
    db_session.query(MemoireConfig).filter(MemoireConfig.organization_id == test_org.id).delete()
    db_session.add(MemoireConfig(organization_id=test_org.id, **profil))
    db_session.flush()
    assert dict(cadre_acheteur.candidat(test_org, db_session))["effectif"] == dit


def test_le_representant_vient_de_mon_entreprise(db_session, test_org):
    def dit() -> str:
        return dict(cadre_acheteur.candidat(test_org, db_session))["representant"]
    db_session.query(MemoireConfig).filter(MemoireConfig.organization_id == test_org.id).delete()
    assert dit() == ""
    profil = MemoireConfig(organization_id=test_org.id, gerant_titre="Gérante")
    db_session.add(profil)
    db_session.flush()
    assert dit() == ""                              # une fonction sans nom ne nomme personne
    profil.gerant_nom = " Alix Exemple "
    db_session.flush()
    assert dit() == "Alix Exemple, Gérante"
