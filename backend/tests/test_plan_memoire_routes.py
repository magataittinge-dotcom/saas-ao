"""B1 — routes du plan du mémoire : proposition, enregistrement, validation, isolement entre organisations."""
import pytest

from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.organization import Organization
from models.plan_memoire import PlanMemoire
from models.project import Project, ProjectDocument
from services.pages_memoire import Pages
from services.visuels.modele import Visuel

PID = "proj-plan"
URL = f"/api/projects/{PID}/plan-memoire"

CRITERES = [{"nom": "Valeur technique", "poids": 60, "sous_criteres": [
    {"nom": "Gestion et valorisation des déchets", "poids": 30}, {"nom": "Moyens humains et matériels", "poids": 30}]},
    {"nom": "Prix", "poids": 40}]
NOTES = ["Gestion et valorisation des déchets", "Moyens humains et matériels"]     # un chapitre chacun, quand la liste du règlement les tait

RC = ("Article 5. Le mémoire technique comprendra :\n- la présentation de l'organisation du chantier ;\n"
      "- un zorglub quantique inventé ;\nArticle 6. Jugement.")


@pytest.fixture(autouse=True)
def _pas_de_limite(monkeypatch):
    import routers.plan_memoire as m
    monkeypatch.setattr(m.limiter, "enabled", False, raising=False)


def _projet(db, org_id, pid=PID):
    db.add(Project(id=pid, organization_id=org_id, name="AO plan", selected_lot="lot1", selected_lot_name="Lot 1",
                   current_step=4, status="en_cours", processing_status="ready", criteres_jugement=CRITERES))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="rc.pdf", extracted_text=RC))
    db.commit()


def test_proposition_sans_enregistrement(client, db_session, test_org):
    _projet(db_session, test_org.id)
    r = client.get(URL)
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["enregistre"] is False and c["valide"] is False and c["version"] == 0
    # plan court par défaut : les parties qui servent un sous-critère, celles que le RC annonce, et ses 2 parties nouvelles
    assert c["resume"]["parties"] + c["resume"]["retirees"] == 26     # 25 + « zorglub quantique »
    assert 0 < c["resume"]["parties"] < 26 and c["resume"]["retirees"] > 0
    gardees = {p["cle"]: p for p in c["parties"] if not p["retiree"]}
    assert {"partie_b.dechets", "partie_c.effectifs"} <= set(gardees)
    assert gardees["partie_b.demarrage"]["source"]["document"] == "rc.pdf"      # « l'organisation du chantier » : le modèle l'a
    assert all(p["retiree"] for p in c["parties"] if p["cle"] == "partie_a.historique")
    assert c["resume"]["sous_criteres_total"] == 2 and c["resume"]["sous_criteres_servis"] == 2
    assert c["a_couvrir"] == []
    ajout = [p for p in c["parties"] if ".ajout_" in p["cle"]]
    assert [p["titre"] for p in ajout] == ["Un zorglub quantique inventé"]
    assert all(p["source"]["document"] == "rc.pdf" for p in ajout)
    assert c["chapitres"] == [] and c["plan_acheteur"] is None        # deux éléments ne font pas un plan
    # rien n'est écrit par une simple lecture
    assert db_session.query(PlanMemoire).count() == 0
    # le critère prix n'apparaît dans aucune partie
    assert "Prix" not in str(c["parties"]) and "Prix" not in str(c["a_couvrir"])


def test_enregistrer_puis_valider(client, db_session, test_org):
    _projet(db_session, test_org.id)
    plan = client.get(URL).json()["parties"]
    corps = {"parties": [{"cle": p["cle"], "titre": p["titre"], "retiree": p["cle"] in ("partie_b.dechets", "partie_c.mesures_environnementales"),
                          "attendue": p["attendue"]} for p in plan]}
    r = client.put(URL, json=corps)
    assert r.status_code == 200, r.text
    assert r.json()["enregistre"] and not r.json()["valide"] and r.json()["version"] == 1
    assert [s["nom"] for s in r.json()["a_couvrir"]] == ["Gestion et valorisation des déchets"]

    # même plan, enregistré de nouveau : la version ne bouge pas
    assert client.put(URL, json=corps).json()["version"] == 1

    v = client.post(URL + "/valider")
    assert v.status_code == 200 and v.json()["valide"] and v.json()["valide_le"]
    # une modification remet le plan à valider
    corps["parties"][0]["titre"] = "Notre implantation"
    r = client.put(URL, json=corps)
    assert r.json()["valide"] is False and r.json()["version"] == 2
    assert r.json()["parties"][0]["titre"] == "Notre implantation"
    assert r.json()["parties"][0]["titre_modele"] == "Implantation géographique"


def test_l_ao_dit_si_le_plan_du_lot_ouvert_est_valide(client, db_session, test_org):
    """Le fil des étapes coche « Plan » dès la validation : le serveur range le plan et le mémoire derrière la même étape."""
    _projet(db_session, test_org.id)
    lu = lambda: client.get(f"/api/projects/{PID}").json()["plan_valide"]  # noqa: E731
    assert lu() is False
    corps = {"parties": [{"cle": p["cle"], "titre": p["titre"]} for p in client.get(URL).json()["parties"]]}
    assert client.put(URL, json=corps).status_code == 200
    assert lu() is False
    assert client.post(f"{URL}/valider").status_code == 200
    assert lu() is True
    corps["parties"][0]["titre"] = "Notre implantation"     # changé : à valider de nouveau
    assert client.put(URL, json=corps).status_code == 200
    assert lu() is False
    client.post(f"{URL}/valider")
    db_session.get(Project, PID).selected_lot = "lot2"                            # un autre lot a son propre plan
    db_session.commit()
    assert lu() is False
    assert [p["plan_valide"] for p in client.get("/api/projects").json()] == [None]


def test_valider_sans_rien_enregistrer_valide_la_proposition(client, db_session, test_org):
    _projet(db_session, test_org.id)
    v = client.post(URL + "/valider")
    assert v.status_code == 200 and v.json()["valide"]
    proposition = client.get(URL).json()
    assert v.json()["resume"]["parties"] == proposition["resume"]["parties"] < 27      # le plan court est celui qui est validé
    assert db_session.query(PlanMemoire).count() == 1


# ── Le plan de l'acheteur ─────────────────────────────────────────────────────

CADRE = ("CADRE DE RÉPONSE\n1 – Mode opératoire\nDécrivez votre méthode.\n- Analyse des contraintes du site\n- Analyse des risques\n"
         "2 – Moyens humains et matériels\n3 – Planning\n")
RC_TROIS = "Le mémoire technique comprendra :\n- la méthodologie ;\n- les références ;\n- le planning.\nArticle 6. Jugement."


def _piece(db, type_, nom, texte, tags=None, **plus):
    db.add(ProjectDocument(project_id=PID, type=type_, file_url="x", file_name=nom, extracted_text=texte, related_lots=tags, **plus))
    db.commit()


def _exigence(id_, texte, document):
    return ComplianceItem(id=id_, project_id=PID, lot="lot1", exigence_text=texte, source_document=document, source_page=3, category="offre",
                          status="non_couvert", source_excerpt="« Mémoire : 35 p. maximum »")


def _corps(parties):
    return {"parties": [{k: p[k] for k in ("cle", "titre", "retiree", "attendue", "chapitre", "fiche")} for p in parties]}


def _titres(reponse):
    vue = reponse.json()
    gardes = {p["chapitre"]["id"] for p in vue["parties"] if p["chapitre"] and not p["retiree"]}
    return [c["titre"] for c in vue["chapitres"] if c["id"] in gardes]


def test_le_cadre_de_l_acheteur_donne_les_chapitres(client, db_session, test_org):
    _projet(db_session, test_org.id)
    _piece(db_session, "cadre_reponse", "Cadre mémoire.docx", CADRE)
    r = client.get(URL)
    assert _titres(r) == ["Mode opératoire", "Moyens humains et matériels", "Planning"]
    c = r.json()
    assert c["plan_acheteur"]["chapitres"] == 3 and c["plan_acheteur"]["suivi"] is True
    assert c["plan_acheteur"]["source"].items() >= {"type": "cadre", "document": "Cadre mémoire.docx"}.items()
    assert c["chapitres"][0]["demande"]["source"]["extrait"] == "1 – Mode opératoire"
    assert set(c["chapitres"][0]["demande"]) == {"id", "libelle", "numero", "source"}    # le reste ne sert qu'à la rédaction
    assert [x["demande"]["numero"] for x in c["chapitres"]] == ["1", "2", "3"]           # ceux du mémoire, que l'écran montre
    # enregistré tel quel, relu tel quel, puis validé
    assert client.put(URL, json=_corps(c["parties"])).json()["version"] == 1
    relu = client.get(URL)
    assert relu.json()["parties"] == c["parties"] and _titres(relu) == _titres(r)
    v = client.post(URL + "/valider", json=_corps(c["parties"]))
    assert v.json()["valide"] and v.json()["version"] == 1


def test_ce_que_coute_un_memoire_ecrit_autrement_se_dit_avec_le_plan(client, db_session, test_org):
    phrase = "En cas de non-respect de cette trame dans le mémoire technique, l'entreprise sera pénalisée de 2 points."
    _projet(db_session, test_org.id)
    _piece(db_session, "cadre_reponse", "Cadre mémoire.docx", CADRE)
    assert client.get(URL).json()["plan_acheteur"]["sanction"] is None
    _piece(db_session, "rc", "RC.pdf", f"8.2 - Jugement des offres\n{phrase}\n")
    assert client.get(URL).json()["plan_acheteur"]["sanction"] == phrase


def test_un_chapitre_se_renomme_et_un_autre_s_ajoute(client, db_session, test_org):
    _projet(db_session, test_org.id)
    _piece(db_session, "cadre_reponse", "Cadre.docx", CADRE)
    corps = _corps(client.get(URL).json()["parties"])
    premier = corps["parties"][0]["chapitre"]["id"]
    for p in corps["parties"]:
        if p["chapitre"]["id"] == premier:
            p["chapitre"]["titre"] = "Notre mode opératoire"
    corps["parties"].append({"cle": "partie_a.ajout_40", "titre": "Nos labels", "chapitre": {"id": "chap_1", "titre": "Nos engagements"}})
    r = client.put(URL, json=corps)
    assert _titres(r) == ["Notre mode opératoire", "Moyens humains et matériels", "Planning", "Nos engagements"]
    assert r.json()["chapitres"][0]["demande"]["libelle"] == "Mode opératoire"           # toujours celui que l'acheteur demande
    assert r.json()["chapitres"][3]["demande"] is None
    assert r.json()["plan_acheteur"]["suivi"] is True                                    # les siens y sont, un de plus ne change rien


def test_le_plan_habituel_reste_a_un_geste(client, db_session, test_org):
    _projet(db_session, test_org.id)
    _piece(db_session, "cadre_reponse", "Cadre.docx", CADRE)
    corps = _corps(client.get(URL).json()["parties"])
    dechets = next(p for p in corps["parties"] if p["cle"] == "partie_b.dechets")
    dechets.update(retiree=False, fiche={"voulu": "Nos bennes"})
    client.put(URL, json=corps)
    habituel = client.get(URL + "?modele=habituel")
    assert _titres(habituel) == [] and habituel.json()["plan_acheteur"]["chapitres"] == 3
    assert habituel.json()["plan_acheteur"]["suivi"] is False
    assert next(p for p in habituel.json()["parties"] if p["cle"] == "partie_b.dechets")["fiche"]["voulu"] == "Nos bennes"
    assert _titres(client.get(URL)) == ["Mode opératoire", "Moyens humains et matériels", "Planning"]     # rien n'est écrit par là
    client.put(URL, json=_corps(habituel.json()["parties"]))
    assert _titres(client.get(URL)) == []                                                # son choix, jamais recalculé
    assert client.get(URL).json()["plan_acheteur"]["suivi"] is False
    acheteur = client.get(URL + "?modele=acheteur")
    assert len(_titres(acheteur)) == 3 and acheteur.json()["plan_acheteur"]["suivi"] is True
    assert client.get(URL + "?modele=autre").status_code == 422


def test_un_cadre_remplace_par_l_acheteur_n_est_plus_suivi(client, db_session, test_org):
    """Le plan enregistré ne se recalcule pas ; l'écran sait que l'acheteur en demande maintenant un autre."""
    _projet(db_session, test_org.id)
    _piece(db_session, "cadre_reponse", "Cadre.docx", CADRE, ["all"])
    assert client.post(URL + "/valider").json()["plan_acheteur"]["suivi"] is True
    _piece(db_session, "cadre_reponse", "Cadre du lot 1.docx", CADRE.replace("Planning", "Délais"), ["1"])
    c = client.get(URL)
    assert _titres(c) == ["Mode opératoire", "Moyens humains et matériels", "Planning"] and c.json()["valide"] is True
    assert c.json()["plan_acheteur"]["suivi"] is False
    assert _titres(client.get(URL + "?modele=acheteur")) == ["Mode opératoire", "Moyens humains et matériels", "Délais"]


def test_quelle_piece_donne_le_plan(client, db_session, test_org):
    """Le règlement, puis l'additif qui le remplace, puis le cadre commun, puis celui du lot ; jamais une pièce technique."""
    _projet(db_session, test_org.id)
    db_session.query(Project).filter(Project.id == PID).update({
        "lots_detectes": [{"id": "lot1"}, {"id": "lot2"}], "lots_suivis": {"lot2": {"nom": "Lot 2", "etape": 4, "faites": ["3"]}}})
    _piece(db_session, "cctp", "CCTP.pdf", RC_TROIS.replace("la méthodologie", "les fiches techniques"), ["all"])
    assert _titres(client.get(URL)) == []
    _piece(db_session, "rc", "RC 2.pdf", RC_TROIS, ["all"])
    assert _titres(client.get(URL)) == ["Méthodologie", "Références", "Planning", *NOTES]
    _piece(db_session, "additif", "Additif n°1.pdf", RC_TROIS.replace("les références", "les moyens humains"), ["all"])
    _piece(db_session, "additif", "Additif n°2.pdf", RC_TROIS.replace("les références", "les moyens matériels"), ["all"])
    assert _titres(client.get(URL)) == ["Méthodologie", "Moyens matériels", "Planning", NOTES[0]]
    _piece(db_session, "cadre_reponse", "Cadre.docx", CADRE, ["all"])
    _piece(db_session, "cadre_reponse", "Cadre lot 2.docx", CADRE.replace("Planning", "Qualité"), ["2"])
    assert _titres(client.get(URL)) == ["Mode opératoire", "Moyens humains et matériels", "Planning"]
    _piece(db_session, "cadre_reponse", "Cadre lot 1.docx", CADRE.replace("Planning", "Délais"), ["1"])
    assert _titres(client.get(URL)) == ["Mode opératoire", "Moyens humains et matériels", "Délais"]
    assert _titres(client.get(URL + "?lot=lot2")) == ["Mode opératoire", "Moyens humains et matériels", "Qualité"]


def _limite(client, suffixe=""):
    limite = client.get(URL + suffixe).json()["limite_pages"]
    return limite and (limite["pages"], limite["source"]["type"], limite["source"]["document"], limite["source"]["extrait"])


def test_quelle_piece_donne_la_limite_de_pages(client, db_session, test_org):
    """Lue dans les pièces elles-mêmes : le règlement, puis le cadre, puis le dernier additif. Une pièce technique ne sert qu'à défaut."""
    _projet(db_session, test_org.id)
    assert _limite(client) is None
    _piece(db_session, "cctp", "CCTP.pdf", "Le mémoire technique est limité à 40 pages.")
    assert _limite(client) == (40, "champ", "CCTP.pdf", "Le mémoire technique est limité à 40 pages.")
    db_session.add(_exigence("exi-1", "Le mémoire technique ne dépassera pas 35 pages.", "Annonce.pdf"))
    db_session.commit()
    assert _limite(client) == (35, "exigence", "Annonce.pdf", "« Mémoire : 35 p. maximum »")       # les mots de la pièce, pas ceux de l'IA
    _piece(db_session, "rc", "RC 2.pdf", "Article 5.\nLe mémoire technique est limité\nà 30 pages.")
    assert _limite(client) == (30, "champ", "RC 2.pdf", "Le mémoire technique est limité à 30 pages.")
    _piece(db_session, "cadre_reponse", "Cadre.docx", CADRE + "\nLe présent document est limité à 25 pages, annexes comprises.")
    assert _limite(client)[:3] == (25, "cadre", "Cadre.docx")
    assert client.get(URL).json()["limite_pages"]["avec"] == ["annexes"]
    _piece(db_session, "additif", "Additif n°1.pdf", "Le mémoire technique est porté à 45 pages au maximum.")
    assert _limite(client)[0] == 45
    _piece(db_session, "additif", "Additif n°2.pdf", "Réponse 1 : voir le mémoire technique.")
    db_session.add(_exigence("exi-2", "Le mémoire technique ne dépassera pas 50 pages.", "Additif n°2.pdf"))
    db_session.commit()
    assert _limite(client)[:3] == (50, "exigence", "Additif n°2.pdf")        # le plus récent, même quand seule l'analyse l'y a relevée


def test_la_limite_de_pages_du_lot_ouvert(client, db_session, test_org):
    _projet(db_session, test_org.id)
    db_session.query(Project).filter(Project.id == PID).update({
        "lots_detectes": [{"id": "lot1"}, {"id": "lot2"}], "lots_suivis": {"lot2": {"nom": "Lot 2", "etape": 4, "faites": ["3"]}}})
    _piece(db_session, "rc", "RC 2.pdf", "Mémoire technique : 25 pages maximum pour le lot 1, 15 pages maximum pour le lot 2.")
    assert (_limite(client)[0], _limite(client, "?lot=lot2")[0]) == (25, 15)
    db_session.add(MemoireTechnique(project_id=PID, lot="lot1", content_json={"preambule": "mot " * 30_000}))
    db_session.commit()
    ligne = next(l for l in client.get(f"/api/projects/{PID}/memoire/relecture").json()["lignes"] if l["type"] == "longueur")
    assert ligne["texte"].endswith("pages pour 25 au plus") and ligne["source"] == {
        "type": "champ", "document": "RC 2.pdf", "page": None, "excerpt": "Mémoire technique : 25 pages maximum pour le lot 1, 15 pages maximum pour le lot 2."}


def test_un_depassement_renvoie_a_l_exigence_qui_fixe_la_limite(client, db_session, test_org):
    _projet(db_session, test_org.id)
    db_session.add(_exigence("exi-1", "Le mémoire technique ne dépassera pas 5 pages.", "RC.pdf"))
    db_session.add(MemoireTechnique(project_id=PID, lot="lot1", content_json={"preambule": "mot " * 9_000}))
    db_session.commit()
    ligne = next(l for l in client.get(f"/api/projects/{PID}/memoire/relecture").json()["lignes"] if l["type"] == "longueur")
    assert ligne["texte"].endswith("pages pour 5 au plus") and ligne["source"] == {"type": "exigence", "id": "exi-1"}


def _longueurs(client) -> list[dict]:
    """La longueur du mémoire telle que la disent Rédiger, la relecture et l'export."""
    lues = [client.get(f"/api/projects/{PID}/{route}").json() for route in ("export/memoire-info", "memoire/relecture", "export/detail")]
    lues[2] = lues[2]["memoire_info"]
    return [{cle: lue[cle] for cle in ("pages", "pages_comptees", "limite_pages", "limite_dossier", "depassement")} for lue in lues]


def test_la_longueur_est_la_meme_sur_les_trois_ecrans(client, db_session, test_org):
    _projet(db_session, test_org.id)
    db_session.add(MemoireTechnique(project_id=PID, lot="lot1", content_json={"preambule": "mot " * 9_000}))
    db_session.commit()
    rediger, relecture, export = _longueurs(client)
    n = rediger["pages"]
    sans_limite = {"limite_pages": None, "limite_dossier": None, "depassement": None}
    assert rediger == relecture == export == {"pages": n, "pages_comptees": n, **sans_limite} and n > 9
    phrase = f"Mémoire technique : {n - 3} pages maximum, hors page de garde et sommaire."
    _piece(db_session, "rc", "RC 2.pdf", phrase)
    limite = {"pages": n - 3, "conseil": False, "precision": "hors page de garde et sommaire",
              "source": {"document": "RC 2.pdf", "page": None, "extrait": phrase}, "chapitres": [], "en_tout": None}
    rediger, relecture, export = _longueurs(client)
    assert rediger == relecture == export == {
        "pages": n, "pages_comptees": n - 2, "depassement": f"{n - 2} pages pour {n - 3} au plus, hors page de garde et sommaire",
        "limite_pages": limite, "limite_dossier": limite}


def test_les_dessins_et_la_carte_comptent_sans_etre_dessines(client, db_session, test_org, monkeypatch):
    """Ouvrir l'export ne calcule aucune image et n'appelle pas l'IGN."""
    vus = []
    monkeypatch.setattr("routers.memoire.pages_du_memoire", lambda contenu, **plus: vus.append(plus) or Pages(1, 5))
    monkeypatch.setattr("routers.memoire.generate_location_map", lambda *a, **k: pytest.fail("la carte est demandée à l'IGN"))
    monkeypatch.setattr(Visuel, "png", property(lambda self: pytest.fail("une image est calculée")))
    _projet(db_session, test_org.id)
    db_session.add(MemoireTechnique(project_id=PID, lot="lot1", content_json={"partie_a": {"implantation": "Notre siège."}},
                                    variables={"gantt_phases": [{"nom": "Ravalement", "duree_semaines": 9}]}))
    test_org.address = None
    db_session.commit()
    assert _longueurs(client)[0]["pages"] == 7
    test_org.address = "12 rue des Tilleuls, 49000 Clairval"
    db_session.commit()
    _longueurs(client)
    test_org.address = " "
    db_session.query(Project).filter(Project.id == PID).update({"infos_marche": {"lieu_execution": {
        "adresse": "rue des Tisserands", "document": "RC", "extrait": "Les travaux se situent rue des Tisserands."}}})
    db_session.commit()
    _longueurs(client)
    assert [plus["carte"] for plus in vus] == [False] * 3 + [True] * 6           # le siège ou le chantier suffit
    assert [[v.section for v in plus["visuels"]] for plus in vus] == [[("partie_c", "delai")]] * 9


def test_le_cadre_rempli_par_l_entreprise_n_est_pas_celui_de_l_acheteur(client, db_session, test_org):
    _projet(db_session, test_org.id)
    _piece(db_session, "cadre_reponse", "Cadre rempli.docx", CADRE, is_user_completed=True)
    assert client.get(URL).json()["plan_acheteur"] is None


def test_valider_avec_le_plan_envoye(client, db_session, test_org):
    _projet(db_session, test_org.id)
    corps = {"parties": [{"cle": "partie_a.historique", "titre": "Notre histoire"},
                         {"cle": "partie_c.ajout_1", "titre": "Une partie à nous"}]}
    v = client.post(URL + "/valider", json=corps)
    assert v.status_code == 200 and v.json()["valide"]
    assert [p["cle"] for p in v.json()["parties"]] == ["partie_a.historique", "partie_c.ajout_1"]


@pytest.mark.parametrize("corps", [
    {"parties": []},
    {"parties": [{"cle": "partie_a.inconnue"}]},
    {"parties": [{"cle": "partie_a.historique"}, {"cle": "partie_a.historique"}]},
    {"parties": [{"cle": "partie_a.historique", "retiree": True}]},
    {"parties": [{"cle": "partie_a.ajout_1", "titre": ""}]},
    {"parties": [{"cle": "partie_a.ajout_1", "titre": "x" * 161}]},
    {"parties": [{"cle": "partie_a.historique", "fiche": {"voulu": "x" * 1001}}]},
    {"parties": [{"cle": "partie_a.historique", "fiche": {"references": ["r"] * 51}}]},
    {"parties": [{"cle": "partie_a.historique", "fiche": {"secret": "x"}}]},
    {"parties": [{"cle": "partie_a.historique", "attendue": "n'importe quoi"}]},
    {"parties": [{"cle": "partie_a.historique", "role": "admin"}]},
    {"parties": [{"cle": "partie_a.historique", "chapitre": {"id": "autre", "titre": "T"}}]},
    {"parties": [{"cle": "partie_a.historique", "chapitre": {"id": "chap_1", "titre": "x" * 161}}]},
    {"parties": [{"cle": "partie_a.historique", "chapitre": {"id": "chap_1", "titre": " "}}]},
    {"parties": [{"cle": "partie_a.historique", "chapitre": {"id": "chap_1", "titre": "T", "role": "admin"}}]},
    {"parties": [{"cle": "partie_a.historique", "chapitre": {"id": "chap_1", "titre": "T"}}, {"cle": "partie_b.dechets"}]},
    {"parties": [{"cle": "partie_a.ajout_%d" % i, "titre": "T"} for i in range(1, 62)]},
])
def test_plan_invalide_refuse(client, db_session, test_org, corps):
    _projet(db_session, test_org.id)
    assert client.put(URL, json=corps).status_code == 422
    assert db_session.query(PlanMemoire).count() == 0


def test_autre_organisation_404_partout(client, db_session, test_org):
    db_session.add(Organization(id="org-autre", name="Autre BTP"))
    db_session.commit()
    _projet(db_session, "org-autre")
    corps = {"parties": [{"cle": "partie_a.historique"}]}
    assert client.get(URL).status_code == 404
    assert client.put(URL, json=corps).status_code == 404
    assert client.post(URL + "/valider").status_code == 404
    assert client.post(URL + "/valider", json=corps).status_code == 404
    assert db_session.query(PlanMemoire).count() == 0


def test_un_plan_d_une_autre_organisation_n_est_jamais_lu(client, db_session, test_org):
    """Même si une ligne de plan existe pour le dossier avec une autre organisation, elle n'est ni lue ni modifiée."""
    _projet(db_session, test_org.id)
    db_session.add(Organization(id="org-autre", name="Autre BTP"))
    db_session.add(PlanMemoire(project_id=PID, organization_id="org-autre", lot="lot1", version=7,
                               parties=[{"cle": "partie_a.historique", "partie": "partie_a", "titre": "Espion", "retiree": False,
                                         "attendue": None, "fiche": {}}]))
    db_session.commit()
    c = client.get(URL).json()
    assert c["enregistre"] is False and "Espion" not in str(c)


# ── B2 : la fiche de chaque partie ────────────────────────────────────────────

def test_la_fiche_porte_exigences_sources_et_cases_proposees(client, db_session, test_org):
    from models.reference import Reference
    from models.team_member import TeamMember
    _projet(db_session, test_org.id)
    db_session.add(ComplianceItem(project_id=PID, exigence_text="Les déchets sont triés puis évacués en benne agréée.",
                                  source_document="CCTP.pdf", source_page=14, source_excerpt="déchets triés, évacués en benne agréée",
                                  category="technique", lot="_commun"))
    db_session.add(ComplianceItem(project_id=PID, exigence_text="Fournir les attestations de déchets triés.",
                                  category="candidature", lot="_commun"))
    db_session.add(Reference(id="ref-1", organization_id=test_org.id, intitule="ITE d'une école inventée", annee=2024,
                             is_reference=True))
    db_session.add(Organization(id="org-autre", name="Autre BTP"))
    db_session.add(Reference(id="ref-2", organization_id="org-autre", intitule="Chantier d'ailleurs", is_reference=True))
    db_session.add(TeamMember(id="tm-1", organization_id=test_org.id, name="Camille Martin", role="Conducteur de travaux"))
    db_session.add(TeamMember(id="tm-2", organization_id="org-autre", name="Espion Autre", role="Conducteur"))
    db_session.commit()
    # le patron a gardé toutes les parties du modèle (le plan proposé est plus court : les cases ne vivent que sur les gardées)
    tout = client.get(URL).json()["parties"]
    assert client.put(URL, json={"parties": [{"cle": p["cle"], "titre": p["titre"], "retiree": False, "attendue": p["attendue"]}
                                             for p in tout]}).status_code == 200
    c = client.get(URL).json()
    d = next(p for p in c["parties"] if p["cle"] == "partie_b.dechets")
    assert [e["source"]["document"] for e in d["exigences"]] == ["CCTP.pdf"] and d["exigences"][0]["source"]["page"] == 14
    assert d["exigences"][0]["source"]["extrait"] == "déchets triés, évacués en benne agréée"     # le passage à surligner
    assert len(d["exigences"]) == 1                              # la pièce de candidature n'est pas rattachée
    assert [r["id"] for r in next(p for p in c["parties"] if p["cle"] == "partie_a.references")["propose"]["references"]] == ["ref-1"]
    assert [x["id"] for x in next(p for p in c["parties"] if p["cle"] == "partie_a.organigramme")["propose"]["personnes"]] == ["tm-1"]
    assert "Espion" not in str(c) and "ailleurs" not in str(c)    # rien d'une autre organisation


def test_la_fiche_enregistree_revient_telle_quelle(client, db_session, test_org):
    _projet(db_session, test_org.id)
    corps = {"parties": [{"cle": "partie_b.dechets", "fiche": {"references": ["r-1"], "personnes": [], "voulu": "Tri sur site."}},
                         {"cle": "partie_a.historique"}]}
    r = client.put(URL, json=corps).json()
    d = next(p for p in r["parties"] if p["cle"] == "partie_b.dechets")
    assert d["fiche"] == {"references": ["r-1"], "personnes": [], "materiel": None, "voulu": "Tri sur site."}
    assert r["resume"]["fiches_remplies"] == 1
    # une fiche non touchée le reste : ce que l'écran coche d'avance continue de s'appliquer
    assert next(p for p in r["parties"] if p["cle"] == "partie_a.historique")["fiche"]["references"] is None


def test_un_plan_enregistre_par_le_patron_n_est_jamais_recalcule(client, db_session, test_org):
    """Le plan court ne vaut que pour la PROPOSITION : un plan enregistré revient tel que le patron l'a laissé."""
    _projet(db_session, test_org.id)
    propose = client.get(URL).json()["parties"]
    tout_garde = [{"cle": p["cle"], "titre": p["titre"], "retiree": False, "attendue": p["attendue"]} for p in propose]
    assert any(p["retiree"] for p in propose)                        # la proposition a des parties décochées
    assert client.put(URL, json={"parties": tout_garde}).status_code == 200
    relu = client.get(URL).json()
    assert relu["enregistre"] is True and not any(p["retiree"] for p in relu["parties"])
    # un autre choix du patron (une partie sans critère retirée) est lui aussi respecté
    un_choix = [{**p, "retiree": p["cle"] == "partie_a.historique"} for p in tout_garde]
    assert client.put(URL, json={"parties": un_choix}).status_code == 200
    relu = client.get(URL).json()
    assert [p["cle"] for p in relu["parties"] if p["retiree"]] == ["partie_a.historique"]
