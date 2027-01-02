"""Une note que le règlement veut à côté du mémoire a parfois sa propre limite de pages (services/limite_des_notes.py) : la lire, la faire tenir à la
rédaction, dire quand elle est dépassée. 30e dossier joué : un mémoire environnemental de huit pages, un point perdu au-delà. Textes inventés."""
import pytest

from models.checklist_item import ChecklistItem
from models.project import Project
from services import longueur_redaction as lr
from services import notes_remises, plan_dossier
from services import plan_fiches as pf
from services import plan_memoire as pm
from services.ai.memoire_appels import consigne_de_longueur
from services.checklist_typology import AJOUTEES
from services.limite_des_notes import limite_de_la_note, note_trop_longue
from services.pages_memoire import pages_du_memoire
from services.structure_memoire import plan_range
from tests.test_memoire_limite_de_pages import _dossier
from tests.test_memoire_plan_suivi import (  # noqa: F401
    CONTENU, PID, _faux_refaire, _joindre, _lancer_la_generation, _pas_de_limite, _plan_stocke,
)

NOTE = "Mémoire environnemental"
REGLEMENT = ("Article 8. Le mémoire technique du candidat doit respecter le cadre et un nombre de pages maximum de QUARANTE (40).\n\n"
             "Le mémoire environnemental du candidat doit respecter le cadre fourni ci-dessous et un nombre de pages\nmaximum de HUIT (8). "
             "Une page en recto/verso compte pour deux.\n")
DEUX = "Le mémoire environnemental ne dépassera pas 2 pages."


def _lue(texte, nom=NOTE, lot=None):
    return limite_de_la_note(nom, [{"texte": texte, "source": {"document": "RC.pdf"}}], lot)


def test_la_limite_de_la_note_n_est_pas_celle_du_memoire():
    limite = _lue(REGLEMENT)
    assert (limite["nom"], limite["pages"], limite["source"]["document"]) == (NOTE, 8, "RC.pdf")
    assert limite["source"]["extrait"].startswith("Le mémoire environnemental du candidat") and limite["source"]["extrait"].endswith("HUIT (8).")


@pytest.mark.parametrize("nom, texte, pages", [
    (NOTE, "- Un mémoire technique de 20 pages maximum\n- Un mémoire environnemental (6 pages maximum)\n", 6),
    (NOTE, "Nombre de pages : 8 pages maximum pour le mémoire environnemental.", 8),
    (NOTE, "La note environnementale ne dépassera pas 5 pages, hors annexes.", 5),
    ("SOGED", "Le SOGED est limité à 4 pages.", 4),
    ("Note méthodologique", "La note méthodologique fait 10 pages au plus.", 10),
    # dans le doute, rien
    (NOTE, "Le mémoire technique et le mémoire environnemental ne dépasseront pas 30 pages.", None),
    (NOTE, "Une note de présentation du mémoire environnemental (2 pages maximum) est admise.", None),
    (NOTE, "Le mémoire technique est limité à 30 pages.", None),
    (NOTE, "Le mémoire environnemental comporte au moins 8 pages.", None),
    ("SOGED", "La note environnementale ne dépassera pas 5 pages.", None),
    ("Planning", "Le planning tient sur 2 pages maximum.", None),
])
def test_la_phrase_doit_nommer_cette_note_et_elle_seule(nom, texte, pages):
    assert (_lue(texte, nom) or {}).get("pages") == pages


def test_celle_du_lot_ouvert_et_la_plus_petite():
    par_lot = "Lot 1 : le mémoire environnemental est limité à 4 pages.\nLot 2 : le mémoire environnemental est limité à 6 pages.\n"
    assert [_lue(par_lot, lot=lot)["pages"] for lot in ("lot1", "lot2")] == [4, 6]
    assert _lue("Le mémoire environnemental est limité à 9 pages. " + DEUX)["pages"] == 2
    additif = {"texte": "Le mémoire environnemental est limité à 9 pages.", "source": {"document": "Additif.pdf"}}
    assert limite_de_la_note(NOTE, [additif, {"texte": DEUX}])["source"]["document"] == "Additif.pdf"


def test_ce_que_dit_une_note_trop_longue():
    limite = _lue("La note environnementale ne dépassera pas 5 pages, hors annexes.")
    assert note_trop_longue(5, limite) is None
    assert note_trop_longue(6, limite) == "«\u00a0Mémoire environnemental\u00a0»\u00a0: 6 pages pour 5 au plus, hors annexes"


# ── Dans un dossier ───────────────────────────────────────────────────────────

def _demandee(db, org_id, reglement=DEUX, contenu=None, **plus):
    _dossier(db, org_id, reglement, contenu, **plus)
    db.add(ChecklistItem(id="ligne-note", project_id=PID, document_type_required=notes_remises.EXTRAIT, source_kind="dce_template",
                         status="non_applicable", details=NOTE))
    db.commit()


def _sections(longueur):
    return {s for s in longueur.mots if s.split(".")[-1] in ("dechets", "environnement", "mesures_environnementales")}


@pytest.mark.parametrize("reglement, du_memoire", [(DEUX, None), (f"Le mémoire technique est limité à 20 pages. {DEUX}", 20)])
def test_la_redaction_fait_tenir_la_note(client, db_session, test_org, monkeypatch, reglement, du_memoire):
    _demandee(db_session, test_org.id, reglement, plan=_plan_stocke())
    recus = _lancer_la_generation(client, monkeypatch)
    longueur = recus["longueur"]
    assert (longueur.limite and longueur.limite["pages"]) == du_memoire and [n["pages"] for n in longueur.notes] == [2]
    assert set(longueur.mots) == {"preambule", *(f"{p['partie']}.{p['sous_cle']}" for p in recus["plan"])}
    siennes = _sections(longueur)
    assert len(siennes) == 3 and 400 < longueur.au_plus(siennes) < 1_000
    ecrit = lr._contenu(recus["plan"], lambda section: lr._remplissage(longueur.mots[section][1]))
    assert pages_du_memoire(notes_remises.du_memoire(ecrit, NOTE), sommaire=False, bandeau=()).comptees(["garde", "sommaire"]) <= 2
    consigne = consigne_de_longueur(longueur)
    assert "2 pages au plus pour « Mémoire environnemental », que le dossier remet à part" in consigne
    assert ("20 pages au plus pour tout le mémoire" in consigne) is bool(du_memoire)


def test_un_memoire_deja_plus_court_que_sa_note_garde_ses_mots(client, db_session, test_org, monkeypatch):
    _demandee(db_session, test_org.id, "Le mémoire technique est limité à 6 pages. Le mémoire environnemental ne dépassera pas 5 pages.", plan=_plan_stocke())
    longueur = _lancer_la_generation(client, monkeypatch)["longueur"]
    assert longueur.limite["pages"] == 6 and longueur.notes == () and longueur.au_plus(_sections(longueur)) < 1_000


@pytest.mark.parametrize("lot, tenues", [("lot1", [NOTE]), (None, [NOTE]), ("lot2", [])])
def test_la_note_d_un_autre_lot_ne_resserre_rien(client, db_session, test_org, lot, tenues):
    _demandee(db_session, test_org.id, contenu=_memoire("Tri sur site et benne dédiée."))
    db_session.get(ChecklistItem, "ligne-note").lot = lot
    db_session.commit()
    assert [n["nom"] for n in client.get(f"/api/projects/{PID}/export/memoire-info").json()["notes"]] == tenues


@pytest.mark.parametrize("reglement, demandee", [("Le mémoire environnemental est limité à 60 pages.", True), (DEUX, False)])
def test_une_note_assez_large_ou_absente_de_la_liste_ne_change_rien(client, db_session, test_org, monkeypatch, reglement, demandee):
    (_demandee if demandee else _dossier)(db_session, test_org.id, reglement, plan=_plan_stocke())
    assert _lancer_la_generation(client, monkeypatch)["longueur"] is None


@pytest.mark.parametrize("cle, tenue", [("dechets", True), ("historique", False)])
def test_refaire_une_partie_de_la_note_y_tient_encore(client, db_session, test_org, monkeypatch, cle, tenue):
    """Le mémoire n'a pas de limite : les autres parties n'ont que leur taille ordinaire."""
    contenu = {**CONTENU, "_plan": plan_range(pf.pour_generation(plan := _plan_stocke(), pm.rattacher_criteres(plan, [])))}
    _demandee(db_session, test_org.id, contenu=contenu)
    appels = _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_{'b' if tenue else 'a'}/{cle}/refaire").status_code == 200
    _joindre()
    longueur = appels[-1][2]["longueur"]
    assert longueur.au_plus(_sections(longueur)) < 1_000 and [n["nom"] for n in longueur.notes] == [NOTE]


LONG = "Tri des terres et des enrobés sur le chantier, bennes couvertes et bordereaux de suivi remis chaque semaine au maître d'œuvre. " * 90


def _memoire(texte):
    return {"preambule": "Préambule.", "partie_a": {}, "partie_b": {"dechets": texte}, "partie_c": {},
            "_plan": {"parties": [{"partie": "partie_b", "sous_cle": "dechets", "titre": "Gestion des déchets"}]}}


def test_une_note_trop_longue_se_dit_a_la_relecture_et_a_l_export(client, db_session, test_org):
    _demandee(db_session, test_org.id, contenu=_memoire(LONG))
    info = client.get(f"/api/projects/{PID}/export/memoire-info").json()
    (note,) = info["notes"]
    assert info["depassement"] is None and info["limite_pages"] is None
    assert note["nom"] == NOTE and note["pages"] > 2 and note["depassement"].endswith(f"{note['pages']} pages pour 2 au plus")
    (ligne,) = [l for l in client.get(f"/api/projects/{PID}/memoire/relecture").json()["lignes"] if l["type"] == "longueur"]
    assert ligne["texte"] == note["depassement"] and ligne["source"]["document"] == "rc.pdf" and "2 pages" in ligne["source"]["excerpt"]


def test_une_note_courte_ou_remplacee_ne_signale_rien(client, db_session, test_org):
    _demandee(db_session, test_org.id, contenu=_memoire("Tri sur site et benne dédiée."))
    (note,) = client.get(f"/api/projects/{PID}/export/memoire-info").json()["notes"]
    assert (note["pages"], note["depassement"]) == (1, None)
    assert not [l for l in client.get(f"/api/projects/{PID}/memoire/relecture").json()["lignes"] if l["type"] == "longueur"]
    db_session.add(ChecklistItem(project_id=PID, document_type_required="ajout_offre", source_kind="dce_template", status="present",
                                 details="Mémoire environnemental", completed_project_doc_id="le-mien"))
    db_session.commit()
    assert client.get(f"/api/projects/{PID}/export/memoire-info").json()["notes"] == []


def test_le_plan_propose_garde_la_partie_d_une_piece_tiree_du_memoire(client, db_session, test_org):
    """Plérin : un SOPAQ exigé, aucun critère sur la qualité. L'entreprise qui donne le sien n'en a plus besoin au mémoire."""
    reglement = ("Le mémoire technique comprendra :\n- la méthodologie de réalisation ;\n- les moyens humains et matériels ;\n"
                 "- le recyclage des matériaux.\nArticle 7. Jugement")

    def gardee():
        plan = plan_dossier.plan_propose(db_session, db_session.get(Project, PID), "")
        return next(not p["retiree"] for p in plan if p["cle"] == "partie_b.qualite_ouvrages")

    _demandee(db_session, test_org.id, reglement)
    assert not gardee()
    db_session.get(ChecklistItem, "ligne-note").details = "SOPAQ"
    db_session.commit()
    assert gardee()
    db_session.add(ChecklistItem(id="la-sienne", project_id=PID, document_type_required=AJOUTEES["offre"], source_kind="vault",
                                 status="present", details="SOPAQ", linked_document_id="doc-sopaq"))
    db_session.commit()
    assert not gardee()
