"""Un mémoire qui a une limite de pages, de bout en bout côté serveur : ce que la rédaction et « Refaire » demandent à l'IA, et les dessins
que le Word laisse de côté. Le calcul : test_longueur_redaction.py ; la consigne : test_memoire_appels.py ; le plan suivi :
test_plan_dossier.py. Aucun appel réel ; données inventées."""
import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from database import engine
from models.checklist_item import ChecklistItem
from models.memoire import MemoireTechnique
from models.memoire_config import MemoireConfig
from models.plan_memoire import PlanMemoire
from models.project import Project, ProjectDocument
from models.reference import Reference
from routers.memoire import _debout
from services import plan_memoire as pm
from services import planning_remis
from services.docx_exporter import dessins_poses
from services.structure_memoire import plan_range
from tests.test_connexion_rendue_avant_envoi import _liberer_la_session_du_test
from tests.test_memoire_plan_suivi import (  # noqa: F401 — un AO, son mémoire, et la rédaction et « Refaire » sans IA
    CONTENU, PID, _faux_refaire, _joindre, _lancer_la_generation, _pas_de_limite, _plan_stocke, _projet,
)

DOUZE = "Le mémoire technique est limité à 12 pages, hors page de garde."
CINQ = DOUZE.replace("12", "5")          # pour un mémoire de quatre parties, qui n'en remplirait pas douze


def _dossier(db, org_id, reglement=DOUZE, contenu=None, **plus):
    """L'AO dont le règlement limite le mémoire ; ``contenu`` : le mémoire déjà écrit, sinon aucun."""
    _projet(db, org_id, avec_refs=False, **plus)
    db.query(ProjectDocument).filter_by(project_id=PID).update({"extracted_text": reglement})
    if contenu is None:
        db.query(MemoireTechnique).delete()
    else:
        db.query(MemoireTechnique).one().content_json = json.loads(json.dumps(contenu))
    db.commit()


# ── La rédaction ──────────────────────────────────────────────────────────────

def test_la_redaction_recoit_les_mots_de_chaque_partie_du_plan_montre(client, db_session, test_org, monkeypatch):
    _dossier(db_session, test_org.id, plan=_plan_stocke(), valide=False)
    recus = _lancer_la_generation(client, monkeypatch)
    longueur = recus["longueur"]
    assert (longueur.limite["pages"], longueur.limite["sans"], longueur.limite["source"]["document"]) == (12, ["garde"], "rc.pdf")
    assert set(longueur.mots) == {"preambule", *(f"{p['partie']}.{p['sous_cle']}" for p in recus["plan"])}
    assert 1_500 < longueur.au_plus(longueur.mots) < 5_000


@pytest.mark.parametrize("reglement, choix", [
    ("Règlement de la consultation.", None), ("Le mémoire technique est limité à 200 pages.", None), (DOUZE, {"pages": 0, "dossier": 12})])
def test_sans_limite_qui_compte_rien_n_est_demande(client, db_session, test_org, monkeypatch, reglement, choix):
    _dossier(db_session, test_org.id, reglement, plan=_plan_stocke())
    db_session.query(PlanMemoire).one().longueur = choix
    db_session.commit()
    assert _lancer_la_generation(client, monkeypatch)["longueur"] is None


def test_la_longueur_que_l_entreprise_a_choisie(client, db_session, test_org, monkeypatch):
    _dossier(db_session, test_org.id, plan=_plan_stocke())
    du_dossier = _lancer_la_generation(client, monkeypatch)["longueur"]
    db_session.query(PlanMemoire).one().longueur = {"pages": 20, "dossier": 12}
    db_session.commit()
    choisie = _lancer_la_generation(client, monkeypatch)["longueur"]
    assert (choisie.limite["pages"], choisie.limite["source"]) == (20, None)
    assert choisie.au_plus(choisie.mots) > du_dossier.au_plus(du_dossier.mots) + 1_000


def test_les_dessins_choisis_a_l_etape_rediger_prennent_leur_place(client, db_session, test_org, monkeypatch):
    _dossier(db_session, test_org.id, DOUZE.replace("12", "10"), plan=_plan_stocke())
    test_org.address = None
    db_session.commit()
    sans = _lancer_la_generation(client, monkeypatch)["longueur"]
    test_org.address = "12 rue des Tilleuls, 49000 Clairval"                            # la carte de situation
    db_session.add(MemoireConfig(organization_id=test_org.id, materiel=MATERIEL, vehicules="Fourgon"))
    db_session.commit()
    phases = [{"nom": "Installation", "duree_semaines": 1}, {"nom": "Ravalement", "duree_semaines": 9}]
    avec = _lancer_la_generation(client, monkeypatch, gantt_phases=phases, include_organigramme=True)["longueur"]
    assert avec.au_plus(avec.mots) < sans.au_plus(sans.mots) - 300
    # sans matériel dans le profil de ce mémoire-là, son dessin n'y est pas
    local = _lancer_la_generation(client, monkeypatch, gantt_phases=phases, include_organigramme=True,
                                  profile_overrides={"materiel": "", "vehicules": ""})["longueur"]
    assert local.au_plus(local.mots) > avec.au_plus(avec.mots) + 100


def test_seules_les_references_retenues_font_le_tableau_du_word(client, db_session, test_org, monkeypatch):
    _dossier(db_session, test_org.id, plan=_plan_stocke())
    db_session.add_all([Reference(id=f"r{n}", organization_id=test_org.id, annee=2024, is_reference=True, montant_ht=80_000,
                                  adresse="12 rue des Tilleuls, 49000 Clairval", maitre_ouvrage="Commune de Clairval",
                                  intitule=f"Ravalement et isolation par l'extérieur des façades de l'école n° {n}, en site occupé") for n in range(24)])
    db_session.commit()
    une, toutes = (_lancer_la_generation(client, monkeypatch, reference_ids=choisies)["longueur"] for choisies in (["r3"], [f"r{n}" for n in range(24)]))
    assert une.au_plus(une.mots) > toutes.au_plus(toutes.mots) + 200


def _montrent(plan):
    return {f"{p['partie']}.{p['sous_cle']}" for p in plan if p.get("montre")}


def test_le_texte_ne_redit_pas_ce_que_montre_le_dessin_imprime_dessous(client, db_session, test_org, monkeypatch):
    """Trois pages, et les références y étaient écrites deux fois : en liste, puis en tableau."""
    _dossier(db_session, test_org.id, "Le mémoire technique est limité à 200 pages.", plan=_plan_stocke())
    lances = {"gantt_phases": [{"nom": "Ravalement", "duree_semaines": 9}], "reference_ids": ["r1"]}
    assert _montrent(_lancer_la_generation(client, monkeypatch)["plan"]) == set()
    db_session.add_all([Reference(id="r1", organization_id=test_org.id, annee=2024, is_reference=True, intitule="Ravalement de l'école"),
                        MemoireConfig(organization_id=test_org.id, materiel=MATERIEL)])
    db_session.commit()
    dessines = {"partie_a.references", "partie_c.materiels", "partie_c.delai"}
    assert _montrent(_lancer_la_generation(client, monkeypatch, **lances)["plan"]) == dessines
    db_session.query(ProjectDocument).filter_by(project_id=PID).update({"extracted_text": "Le mémoire technique est limité à 2 pages."})
    db_session.commit()                                                                 # le dessin des matériels n'y tient plus : le texte les dit
    assert _montrent(_lancer_la_generation(client, monkeypatch, **lances)["plan"]) == dessines - {"partie_c.materiels"}
    db_session.query(ProjectDocument).filter_by(project_id=PID).update({"extracted_text": "Règlement."})
    db_session.commit()                                                                 # sans limite de pages, il ne se redit pas davantage
    assert _montrent(_lancer_la_generation(client, monkeypatch, **lances)["plan"]) == dessines


# ── « Refaire » ───────────────────────────────────────────────────────────────

def _refaire(client, monkeypatch, partie="partie_b", cle="dechets"):
    appels = _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/{partie}/{cle}/refaire").status_code == 200
    _joindre()
    return appels[-1][2]


def test_refaire_recoit_la_place_que_les_autres_parties_laissent(client, db_session, test_org, monkeypatch):
    _dossier(db_session, test_org.id, CINQ, contenu=CONTENU)
    longueur = _refaire(client, monkeypatch)["longueur"]
    assert longueur.limite["pages"] == 5
    assert set(longueur.mots) == {"preambule", "partie_a.historique", "partie_a.implantation", "partie_b.dechets", "partie_c.ajout_1"}
    db_session.expire_all()
    db_session.query(MemoireTechnique).one().content_json = {**CONTENU, "partie_a": {"historique": "Fondée en 1999. " * 2_500, "implantation": "Caen."}}
    db_session.commit()
    serree = _refaire(client, monkeypatch)["longueur"]
    assert serree.mots["partie_b.dechets"][1] == pytest.approx(longueur.mots["partie_b.dechets"][1] / 2, abs=10)      # de 4/3 à 2/3 de sa part


def test_refaire_dans_un_memoire_ecrit_sans_plan(client, db_session, test_org, monkeypatch):
    """Les 25 sections du modèle, même si l'entreprise a depuis un plan qui n'en garde pas certaines."""
    sans_plan = {**{k: v for k, v in CONTENU.items() if k != "_plan"}, "partie_c": {"delai": "Quatre mois."}}
    plan = pm.proposer([], [])
    next(p for p in plan if p["cle"] == "partie_c.delai")["retiree"] = True
    _dossier(db_session, test_org.id, contenu=sans_plan, plan=pm.valider(plan))
    longueur = _refaire(client, monkeypatch, "partie_c", "delai")["longueur"]
    assert len(longueur.mots) == 26 and longueur.mots["partie_c.delai"][1] > 40


@pytest.mark.parametrize("reglement", ["Règlement de la consultation.", "Le mémoire technique est limité à 200 pages."])
def test_refaire_sans_limite_qui_compte(client, db_session, test_org, monkeypatch, reglement):
    _dossier(db_session, test_org.id, reglement, contenu=CONTENU)
    assert _refaire(client, monkeypatch)["longueur"] is None


def test_aucune_connexion_n_est_tenue_pendant_que_l_ia_ecrit(client, db_session, test_org, test_user, monkeypatch):
    """Le compte des pages lit la base avant l'appel, jamais pendant."""
    import routers.memoire as memoire_mod
    _dossier(db_session, test_org.id, CINQ, contenu=CONTENU)
    _liberer_la_session_du_test(db_session, test_user)
    tenues = []

    async def generer(self, longueur=None, **kwargs):
        tenues.append((bool(longueur), engine.pool.checkedout()))
        return {"preambule": "ok", "partie_a": {}, "partie_b": {}, "partie_c": {}}

    async def refaire(self, contenu, part, cle, longueur=None, **kwargs):
        tenues.append((bool(longueur), engine.pool.checkedout()))
        return "Texte refait.", {}
    monkeypatch.setattr(memoire_mod.MemoireGenerator, "refaire_section", refaire)
    monkeypatch.setattr(memoire_mod.MemoireGenerator, "generate", generer)
    memoire_mod._run_refaire_job_corps(PID, "org-test-1", "user-test-1", "partie_b", "dechets", "lot1")
    memoire_mod._run_memoire_job_corps(PID, "org-test-1", "user-test-1", {}, None, None, "lot1")
    assert tenues == [(True, 0)] * 2


def test_refaire_sait_ce_que_montre_le_dessin_imprime_dessous(client, db_session, test_org, monkeypatch):
    _dossier(db_session, test_org.id, "Règlement.", contenu={"preambule": "", "partie_a": {}, "partie_b": {}, "partie_c": {"materiels": "Nos matériels."}},
             plan=_plan_stocke())
    db_session.add(MemoireConfig(organization_id=test_org.id, materiel=MATERIEL))
    db_session.commit()
    assert _montrent(_refaire(client, monkeypatch, "partie_c", "materiels")["plan"]) == {"partie_c.materiels"}


# ── Les dessins laissés de côté ───────────────────────────────────────────────

MATERIEL = "\n".join(f"{nom} n° {n}" for n in range(1, 7) for nom in ("Échafaudage de pied", "Nacelle", "Ponceuse"))
ECRIT = {"preambule": "Préambule.", "partie_a": {"implantation": "Notre siège."}, "partie_b": {},
         "partie_c": {"materiels": "Nos matériels.", "effectifs": "Nos équipes."}}
SANS_GARDE = ["la page de garde", "le sommaire"]


@pytest.fixture
def memoire_illustre(db_session, test_org):
    """Un mémoire qui porte la carte et le dessin des matériels ; rend de quoi en changer la limite."""
    _dossier(db_session, test_org.id, "Règlement.", contenu=ECRIT)
    test_org.address = "12 rue des Tilleuls, 49000 Clairval"
    db_session.add(MemoireConfig(organization_id=test_org.id, materiel=MATERIEL, vehicules="Fourgon"))
    db_session.commit()

    def limiter_a(pages):
        db_session.query(ProjectDocument).filter_by(project_id=PID).update({"extracted_text": f"Le mémoire technique est limité à {pages} pages."})
        db_session.commit()
    return limiter_a


def _retires(client):
    lues = [client.get(f"/api/projects/{PID}/{route}").json() for route in ("export/memoire-info", "memoire/relecture")]
    lues.append(client.get(f"/api/projects/{PID}/export/detail").json()["memoire_info"])
    assert len({json.dumps(lue["dessins_retires"]) for lue in lues}) == len({lue["pages"] for lue in lues}) == 1
    return lues[0]["dessins_retires"]


def _word(client):
    reponse = client.get(f"/api/projects/{PID}/memoire/export-docx")
    assert reponse.status_code == 200, reponse.text
    return zipfile.ZipFile(io.BytesIO(reponse.content)).read("word/document.xml").decode("utf-8")


def test_le_word_ne_porte_pas_ce_que_l_ecran_dit_laisser_de_cote(client, db_session, memoire_illustre, monkeypatch):
    cartes = []
    monkeypatch.setattr("routers.memoire.generate_location_map", lambda *a, **k: cartes.append(a) or (None, None))
    vus = []
    for pages in (30, 7, 6, 2):
        memoire_illustre(pages)
        vus.append((_retires(client), _word(client).count("<w:drawing>"), len(cartes)))
    # à deux pages, la carte n'est même plus demandée à l'IGN
    assert vus == [([], 1, 1), ([], 1, 2), ([*SANS_GARDE, "le dessin des matériels"], 0, 3), ([*SANS_GARDE, "la carte", "le dessin des matériels"], 0, 3)]


def test_un_long_planning_ne_coute_pas_deux_pages_a_un_memoire_de_trois(client, db_session, memoire_illustre, monkeypatch):
    """Une page couchée coupe celles qui l'entourent. Demandé dans son propre fichier, il n'est plus dans le mémoire."""
    monkeypatch.setattr("routers.memoire.generate_location_map", lambda *a, **k: (None, None))
    db_session.query(MemoireTechnique).one().variables = {"gantt_phases": [{"nom": "Maçonneries", "duree_semaines": 39}]}
    A_PART = "le planning, remis dans son propre fichier"

    def vu(pages):
        memoire_illustre(pages)
        word, compte = _word(client), client.get(f"/api/projects/{PID}/export/memoire-info").json()["pages"]
        return compte, "Maçonneries (S1 à S39" in word, "landscape" in word, A_PART in _retires(client)
    assert [vu(pages) for pages in (30, 7, 6, 3)] == [(5, True, True, False), (4, True, True, False), (2, True, False, False), (1, True, False, False)]
    db_session.add(ChecklistItem(project_id=PID, document_type_required="planning", source_kind="dce_template", status="non_applicable", details="Planning"))
    assert [vu(pages) for pages in (30, 6)] == [(5, True, True, False), (1, False, False, True)]


def test_le_planning_dessine_d_apres_le_texte_ne_fait_jamais_depasser_la_limite(client, db_session, memoire_illustre, monkeypatch):
    """Personne ne l'a saisi : sa place n'a pas été gardée avant d'écrire. Il ne reste que si le mémoire tient avec lui, à l'écran comme dans le Word."""
    monkeypatch.setattr("routers.memoire.generate_location_map", lambda *a, **k: (None, None))
    calendrier = "| Phase | Semaines |\n|---|---|\n" + "\n".join(f"| Façade {n} | S{n} à S{n + 1} |" for n in range(1, 9))
    texte = [calendrier, *["Nous tenons ce délai avec une équipe de quatre compagnons, présents du premier au dernier jour."] * 120]

    def vu(pages, phrases):
        memoire_illustre(pages)
        db_session.query(MemoireTechnique).one().content_json = {**ECRIT, "partie_c": {**ECRIT["partie_c"], "delai": "\n\n".join(texte[:phrases])}}
        db_session.commit()
        return client.get(f"/api/projects/{PID}/export/memoire-info").json()["pages"], "Façade 8 (S8 à S9" in _word(client), "le dessin du planning" in _retires(client)
    assert [vu(30, 115), vu(7, 115), vu(7, 100)] == [(8, True, False), (7, False, True), (7, True, False)]


def test_un_planning_reste_debout_des_que_l_acheteur_compte_les_pages_d_un_chapitre():
    par_chapitre = {"pages": 20, "chapitres": [{"id": "att_1", "nom": "Méthodologie", "pages": 20}]}
    assert [_debout(limite, None) for limite in (None, {"pages": 20}, {"pages": 6}, par_chapitre)] == [False, False, True, True]


@pytest.mark.parametrize("ligne, demande", [({}, True), ({"lot": "lot1"}, True), ({"lot": "lot2"}, False), ({"quand": "attribution"}, False),
                                            ({"document_type_required": "notice"}, False), ({"project_id": "autre"}, False)])
def test_le_planning_demande_a_part_est_celui_du_lot_et_du_depot(db_session, test_org, ligne, demande):
    _dossier(db_session, test_org.id, "Règlement.")
    db_session.add(Project(id="autre", organization_id=test_org.id, name="Un autre"))
    db_session.flush()
    db_session.add(ChecklistItem(**{"project_id": PID, "document_type_required": "planning", "source_kind": "dce_template", "status": "manquant", **ligne}))
    db_session.commit()
    assert planning_remis.demande(db_session, PID, "lot1") is demande
    assert planning_remis.demande(db_session, PID, None) is (demande or "lot" in ligne)


def test_ce_que_le_memoire_n_aurait_pas_porte_ne_se_dit_pas_laisse_de_cote(client, db_session, memoire_illustre):
    """Son plan n'a gardé ni l'implantation ni les matériels : ni la carte ni leur dessin n'y étaient."""
    memoire_illustre(3)
    parties = [{"partie": "partie_c", "sous_cle": "effectifs", "titre": "Effectifs"}]
    db_session.query(MemoireTechnique).one().content_json = {"preambule": "Préambule.", "partie_c": {"effectifs": "Nos équipes."}, "_plan": plan_range(parties)}
    db_session.commit()
    assert _retires(client) == SANS_GARDE


def test_les_dessins_poses_sont_ceux_des_parties_du_memoire():
    visuels = [SimpleNamespace(section=("partie_c", cle)) for cle in ("materiels", "effectifs")]
    assert dessins_poses(ECRIT, visuels, carte=True) == (visuels, True) and dessins_poses(ECRIT, visuels, carte=False) == (visuels, False)
    garde = {**ECRIT, "_plan": plan_range([{"partie": "partie_c", "sous_cle": "effectifs", "titre": "Effectifs"}])}
    assert dessins_poses(garde, visuels, carte=True) == (visuels[1:], False)
    assert dessins_poses({}, visuels, carte=True) == (visuels, False)          # un dessin fait imprimer sa partie, la carte non


def test_un_chapitre_et_tout_le_memoire_ont_chacun_leur_limite():
    """Le cadre limite un chapitre, le règlement tout le mémoire : chaque dépassement se dit, et les pages comptées sont celles du mémoire."""
    from routers.memoire import _face_a_la_limite
    borne = {"conseil": False, "precision": "", "sans": [], "avec": [], "source": {"document": "RC.pdf", "page": None, "extrait": "…"}}
    deux = {**borne, "pages": 12, "en_tout": {**borne, "pages": 12}, "fichiers": [{**borne, "pages": 3, "nom": "Moyens", "chapitres": ["c1"]}]}

    def compter(contenu, chapitres=None):
        return contenu["tout"] if chapitres is None else contenu["c1"]
    pages = lambda n: type("P", (), {"comptees": lambda self, sans: n})()     # noqa: E731
    assert [(n, dit) for n, _, dit in _face_a_la_limite(compter, {"c1": pages(4), "tout": pages(13)}, deux)] == [
        (4, "4 pages pour 3 au plus dans «\u00a0Moyens\u00a0»"), (13, "13 pages pour 12 au plus")]
    assert [n for n, *_ in _face_a_la_limite(compter, {"c1": pages(2), "tout": pages(9)}, {**deux, "en_tout": None})] == [2]
