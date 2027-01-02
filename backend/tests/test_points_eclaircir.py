"""« Points à éclaircir » : questions à l'acheteur. Aucun appel réel (le modèle est simulé), textes INVENTÉS."""
from types import SimpleNamespace

import pytest

from models.audit_log import AuditLog
from models.depot_entreprise import CoutIA
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import jetons, points_eclaircir as pe
from services.ai import modeles
from services.ai.prompts import DCE_PASS1_SYSTEM

PID = "proj-points"
RC = ("Règlement de la consultation (texte inventé). Article 3 : le délai d'exécution est à préciser selon le phasage retenu avec le "
      "maître d'ouvrage. " + "Les candidats remettent leur offre par voie électronique. " * 5)
CCAP = ("CCAP (texte inventé). Article 7 : les travaux supplémentaires éventuels sont réglés selon les besoins du chantier. "
        "La durée du préavis est de quinze jours. " * 3)
Q1 = {"question": "Pourriez-vous préciser le phasage retenu pour fixer le délai d'exécution ?", "pourquoi": "Le délai dépend d'un phasage non décrit.",
      "source_document": "RC-demo.pdf", "source_page": None, "extrait": "le délai d'exécution est à préciser selon le phasage retenu"}
Q_PRIX = {"question": "Pourriez-vous confirmer le montant estimé de l'opération ?", "pourquoi": "Le budget n'est pas lisible.",
          "source_document": "RC-demo.pdf", "source_page": None, "extrait": "le délai d'exécution est à préciser"}
Q_FAUSSE_SOURCE = {"question": "Pourriez-vous confirmer la couleur des menuiseries retenue ?", "pourquoi": "Non précisée.",
                   "source_document": "RC-demo.pdf", "source_page": None, "extrait": "zzz qqq xxx www jjj kkk"}
USAGE = {"input_tokens": 4200, "output_tokens": 600, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}


# ── Le service, sans base ni réseau ───────────────────────────────────────────

def test_normaliser_borne_dedoublonne_et_ecarte_le_prix():
    bruts = [Q1, dict(Q1), Q_PRIX, "pas un dict", {"question": "court"}, {"question": "x" * 1000 + " ?", "source_page": "4"}]
    bruts += [{"question": f"Pourriez-vous préciser le point numéro {i} du dossier ?"} for i in range(20)]
    sortie = pe.normaliser(bruts)
    assert len(sortie) == pe.MAX_POINTS == 8
    assert sum(p["question"] == Q1["question"] for p in sortie) == 1            # doublon retiré
    assert not any("montant" in p["question"].lower() for p in sortie)            # jamais le prix
    assert all(len(p["question"]) <= pe.MAX_QUESTION for p in sortie)
    assert all(p["source_page"] is None for p in sortie)                          # une page en texte n'est pas gardée
    assert pe.normaliser("n'importe quoi") == [] and pe.normaliser(None) == []


@pytest.mark.parametrize("texte", ["Quel est le prix unitaire ?", "Pourriez-vous préciser le budget ?", "Le tarif de la prestation ?",
                                   "Quel forfait est prévu ?", "Le bordereau est-il modifiable ?", "Une rémunération est-elle due ?"])
def test_aucune_question_sur_le_prix_ne_passe(texte):
    assert pe.normaliser([{"question": texte + " Merci de préciser."}]) == []


def test_fusionner_les_tranches_garde_huit_au_plus():
    a = [{"question": f"Pourriez-vous préciser le premier point {i} ?"} for i in range(6)]
    b = [{"question": f"Pourriez-vous préciser le second point {i} ?"} for i in range(6)]
    assert len(pe.fusionner(a, b)) == 8 and pe.fusionner(None, []) == []


def test_la_meme_phrase_ne_fait_pas_deux_fois_la_meme_question():
    """Vu sur un vrai règlement : une phrase au bord de deux morceaux y est lue deux fois."""
    phrase = "Chaque démarche sera notée d’un point jusqu’à 5 points maxi."
    un = {"question": "Pourriez-vous préciser comment sont attribués les points des démarches environnementales selon le nombre d’actions ?", "extrait": phrase}
    deux = {"question": "Pourriez-vous préciser si le volet social, les achats responsables et la gestion des déchets rapportent chacun un point par démarche "
                        "environnementale, ou un seul ?", "extrait": phrase.replace("’", "'")}
    autre = {"question": "Pourriez-vous préciser si une entreprise nouvelle peut présenter celles de son dirigeant ?", "extrait": phrase}
    assert [p["question"] for p in pe.fusionner([un, autre], [deux])] == [un["question"], autre["question"]]
    assert len(pe.fusionner([un], [{**deux, "extrait": "Les actions sont notées selon la grille."}])) == 2
    assert len(pe.fusionner([{**un, "extrait": None}], [{**deux, "extrait": ""}])) == 2


def test_la_meme_question_en_d_autres_mots_ne_se_pose_qu_une_fois_meme_tiree_d_une_autre_phrase():
    """Vu sur un vrai dossier : les points d'une démarche, demandés sur le règlement puis sur son annexe."""
    un = {"question": "Pourriez-vous préciser comment sont attribués les points des démarches environnementales selon le nombre d’actions ?",
          "extrait": "Chaque démarche sera notée d’un point."}
    deux = {"question": "Pourriez-vous préciser si le point d’une démarche environnementale dépend du nombre des actions menées dans l’année ou de leur suivi ?",
            "extrait": "Les actions sont notées selon la grille."}
    references = {"question": "Pourriez-vous préciser si les références attendues portent sur des travaux d’entretien réalisés par l’entreprise ?"}
    qualifs = {"question": "Pourriez-vous préciser si les qualifications attendues portent sur les travaux d’entretien de l’année ou sur leur suivi ?"}
    assert [p["question"] for p in pe.fusionner([un], [deux])] == [un["question"]]
    assert len(pe.fusionner([references], [qualifs])) == 2      # quatre mots communs ne font pas la même question


@pytest.mark.parametrize("un, deux, combien", [
    ("Pourriez-vous préciser le délai d'exécution des travaux pour chaque lot et la date prévisionnelle de démarrage ?",
     "Pourriez-vous préciser le délai global d'exécution et les délais propres à chaque lot, et communiquer le calendrier prévisionnel ?", 1),
    ("Pourriez-vous préciser si le délai global de 4 mois vaut pour chacun des lots ou pour l'ensemble de l'opération ?",
     "Pourriez-vous préciser si les délais de 4 mois des lots 1 et 2 courent en parallèle ou l'un après l'autre ?", 1),
    ("Pourriez-vous préciser si le délai de 4 mois vaut pour chacun des lots ?", "Pourriez-vous préciser si le délai de 5 mois du lot 2 est ferme ?", 2),
    ("Pourriez-vous préciser si le délai de 2 mois pour lever les réserves est ferme ?",
     "Pourriez-vous préciser si le délai de 2 mois pour remettre les plans court dès la réception ?", 2),
    ("Pourriez-vous préciser si un délai d'exécution plus court que 8 mois peut être proposé ?",
     "Pourriez-vous préciser si la durée de 21 mois s'ajoute au délai d'exécution des travaux ?", 2),
    ("Pourriez-vous préciser si les 7 mois estimatifs incluent la période de préparation de 6 semaines, et quel calendrier suivre ?",
     "Pourriez-vous préciser si la durée de 7 mois inclut la période de préparation de chantier, et quelle est sa durée ?", 1),
    ("Pourriez-vous préciser si les 7 mois comprennent la préparation ?", "Pourriez-vous préciser si la préparation du lot 2 dure 4 semaines ?", 2),
    ("Pourriez-vous préciser l'identité du maître d'œuvre et, le cas échéant, de l'OPC ?",
     "Pourriez-vous préciser l’identité du maître d’œuvre chargé de la réception ?", 1),
    ("Pourriez-vous préciser l'identité du maître d'œuvre ?", "Pourriez-vous préciser le nom du coordonnateur SPS ?", 2)])
def test_deux_questions_sur_le_meme_delai_n_en_font_qu_une(un, deux, combien):
    """Vu sur deux vrais dossiers : le délai demandé sur le règlement, puis sur le CCAP."""
    assert len(pe.fusionner([{"question": un}], [{"question": deux}])) == combien


def test_les_fichiers_deja_recus_sont_nommes_a_l_ia():
    """Vu sur un vrai dossier : « les annexes des critères 2 et 3 sont-elles jointes ? », alors qu'elles y étaient."""
    noms = ["RC.pdf", "Annexe critère 2.docx", "RC.pdf", "Planning\nprévisionnel.pdf"]
    assert pe.fichiers_recus(noms).splitlines()[1:] == ["- RC.pdf", "- Annexe critère 2.docx", "- Planning prévisionnel.pdf"]
    assert pe.fichiers_recus([]) == ""
    longue = pe.fichiers_recus(f"Plan d'exécution numéro {n}.pdf" for n in range(2_000))
    assert pe.MAX_FICHIERS - 100 < len(longue) < pe.MAX_FICHIERS + 100 and longue.endswith(".pdf")
    assert "FICHIERS DU DOSSIER" in pe._SYSTEM and "FICHIERS DU DOSSIER" in DCE_PASS1_SYSTEM


def test_une_analyse_ancienne_sans_le_champ_se_lit_sans_erreur():
    assert pe.lire_points(None) == [] and pe.lire_points({}) == [] and pe.lire_points({"objet": "x"}) == []
    assert pe.lire_points({pe.CLE_INFOS: "abîmé"}) == []


def test_extraits_plafonnes_rc_et_ccap_avant_le_cctp_et_aucun_texte_brut():
    gros = ("Phrase neutre sans importance pour le test. " * 400 + "La quantité est à préciser. ") * 20      # ~ 360 000 caractères
    sans_signal = "Texte administratif banal sans aucune ambiguïté. " * 500
    pieces = [("CCTP-demo.pdf", "cctp", gros), ("RC-demo.pdf", "rc", gros), ("CCAP-demo.pdf", "ccap", sans_signal)]
    extraits = pe.selectionner_extraits(pieces)
    assert [n for n, _ in extraits] == ["RC-demo.pdf", "CCTP-demo.pdf"]           # RC d'abord ; le CCAP sans mot signal n'envoie rien
    assert sum(len(t) for _, t in extraits) <= pe.BUDGET_CARACTERES
    assert all("à préciser" in t for _, t in extraits)
    petit = pe.selectionner_extraits(pieces, budget=2_000)
    assert sum(len(t) for _, t in petit) <= 2_000


# ── Ce que le texte dit à lui seul ───────────────────────────────────────────

CLAUSES = "Clauses techniques communes (texte inventé). 0.6 Les entreprises ont l'obligation de visiter les lieux avant de remettre leur offre. " * 2


def _pieces(rc="1.4 Visite du site : la visite du site est conseillée."):
    return [SimpleNamespace(file_name=nom, type=type_, extracted_text=texte) for nom, type_, texte in
            (("Clauses communes.pdf", "cctp", CLAUSES), ("RC-demo.pdf", "rc", rc))]


@pytest.mark.parametrize("rc,debut", [
    ("1.4 La visite du site est conseillée.", "Le règlement conseille la visite du site, "), ("La visite du site est facultative.", "Le règlement dit la visite du site facultative, "),
    ("Aucune visite du site n'est prévue.", "Le règlement ne prévoit pas de visite du site, "),
])
def test_la_visite_exigee_par_une_piece_et_pas_par_le_reglement_est_une_question(rc, debut):
    [point] = pe.normaliser(pe.du_texte(_pieces(rc)), faits={"visite": "facultative"})
    assert point["question"] == (debut + "alors que la pièce « Clauses communes » l'exige avant la remise de l'offre : pourriez-vous préciser si elle est "
                                         "obligatoire et comment la faire attester ?")
    assert point["source_document"] == "RC-demo.pdf" and point["extrait"] in rc and point["pourquoi"]


def test_aucune_question_quand_les_pieces_disent_la_meme_chose():
    assert pe.du_texte(_pieces("La visite du site est obligatoire.")) == pe.du_texte(_pieces()[1:]) == pe.du_texte(_pieces("Rien.")) == []


def test_elle_passe_la_premiere_et_remplace_celle_du_modele():
    du_modele = [{"question": f"Pourriez-vous préciser le point numéro {i} du dossier ?"} for i in range(8)]
    sienne = {"question": "Pourriez-vous confirmer que la visite est facultative ?"}
    fondus = pe.precedes([sienne, *du_modele], pe.du_texte(_pieces()))
    assert [p["question"][:20] for p in fondus] == ["Le règlement conseil"] + ["Pourriez-vous précis"] * 7
    assert pe.precedes([sienne], []) == [sienne]


@pytest.mark.parametrize("ccap, duree", [
    ("Le contrat prévoit une période de\npréparation de 2 semaines à compter d'un ordre de service.", "2 semaine"),
    ("La période de préparation est de deux (2) mois.", "2 mois"), ("Période de préparation : 30 jours", "30 jour"),
    ("Une période de préparation est prévue.", None), ("Période de préparation de 2 semaines. Phase de préparation de 30 jours.", None),
])
def test_la_duree_de_la_preparation_ne_se_demande_pas_quand_le_dossier_l_ecrit(ccap, duree):
    """« 14 semaines (hors congés et prépa) » au règlement, « une période de préparation de 2 semaines » au CCAP."""
    pieces = [SimpleNamespace(extracted_text="Délai 14 semaines (hors congés et prépa)"), SimpleNamespace(extracted_text=ccap), SimpleNamespace(extracted_text=None)]
    assert pe.preparation_ecrite(pieces) == duree
    demandee = {"question": "Pourriez-vous préciser la durée de la période de préparation exclue du délai de 14 semaines ?"}
    autre = {"question": "Pourriez-vous préciser si la préparation se fait sur site occupé ?"}
    assert pe.sans_reponse_ecrite([demandee, autre], duree) == ([autre] if duree else [demandee, autre])
    contredite = {"question": "Pourriez-vous préciser la durée de la période de préparation, 2 semaines au CCAP et 2 mois au planning ?"}
    assert duree == "30 jour" or pe.sans_reponse_ecrite([contredite], duree) == [contredite]


# ── La route ─────────────────────────────────────────────────────────────────

@pytest.fixture
def modele(monkeypatch):
    """Le modèle simulé : enregistre les messages reçus, se fait payer, renvoie les points demandés."""
    etat = {"appels": [], "sortie": [Q1], "erreur": None}

    def _faux(message):
        etat["appels"].append(message)
        jetons.ligne_jetons("points_a_eclaircir", modeles.modele_pour(pe._ROLE), USAGE)
        if etat["erreur"]:
            raise etat["erreur"]
        return list(etat["sortie"])
    monkeypatch.setattr(pe, "interroger", _faux)
    return etat


def _projet(db, org_id, pid=PID, infos=None, docs=True):
    db.add(Project(id=pid, organization_id=org_id, name="AO points", status="analyzed", processing_status="ready",
                   selected_lot="lot1", infos_marche=infos))
    if docs:
        db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="RC-demo.pdf", extracted_text=RC))
        db.add(ProjectDocument(project_id=pid, type="ccap", file_url="y", file_name="CCAP-demo.pdf", extracted_text=CCAP))
        db.add(ProjectDocument(project_id=pid, type="dpgf_template", file_url="z", file_name="DPGF-demo.xlsx",
                               extracted_text="Poste 1 ; quantité à préciser ; prix unitaire 120 € " * 10))
    db.commit()


def _infos(db, pid=PID):
    db.expire_all()
    return db.get(Project, pid).infos_marche


def test_preparer_enregistre_ancre_et_ne_decompte_aucune_unite(client, db_session, test_org, modele):
    _projet(db_session, test_org.id, infos={"objet": "Réhabilitation (inventé)", "source_avis": "avis-1"})
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert r.status_code == 200, r.text
    corps = r.json()
    assert corps["cout_unites"] == 0 and len(corps["points"]) == 1
    p = corps["points"][0]
    assert p["question"] == Q1["question"] and p["source_document"] == "RC-demo.pdf"
    assert p["extrait"] in RC and "phasage" in p["extrait"]                        # verbatim du dossier
    # enregistré, sans toucher au reste de l'analyse
    infos = _infos(db_session)
    assert infos["points_a_eclaircir"] == corps["points"] and infos["objet"] == "Réhabilitation (inventé)" and infos["source_avis"] == "avis-1"
    # aucune unité décomptée ; le coût est tracé (jetons, pas d'euros à l'écran)
    assert db_session.query(QuotaConsumption).count() == 0
    ligne = db_session.query(CoutIA).filter(CoutIA.usage == "points_a_eclaircir").one()
    assert (ligne.modele, ligne.jetons_entree, ligne.jetons_sortie, ligne.reference) == (modeles.modele_pour(pe._ROLE), 4200, 600, PID)


def test_la_question_dont_le_dossier_donne_la_reponse_n_est_pas_gardee(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    ccap = db_session.query(ProjectDocument).filter_by(type="ccap").one()
    ccap.extracted_text += "\nLe contrat prévoit une période de préparation de 2 semaines."
    db_session.commit()
    modele["sortie"] = [Q1, {**Q1, "question": "Pourriez-vous préciser la durée de la période de préparation ?"}]
    assert [p["question"] for p in client.post(f"/api/projects/{PID}/points-a-eclaircir").json()["points"]] == [Q1["question"]]


def test_seuls_les_extraits_utiles_partent_au_modele_jamais_la_grille_de_prix(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    assert client.post(f"/api/projects/{PID}/points-a-eclaircir").status_code == 200
    message = modele["appels"][0]
    assert "=== PIÈCE : RC-demo.pdf ===" in message and "=== PIÈCE : CCAP-demo.pdf ===" in message
    assert "=== PIÈCE : DPGF-demo" not in message and "prix unitaire" not in message
    assert message.startswith("FICHIERS DU DOSSIER") and "\n- DPGF-demo.xlsx\n" in message        # son nom, jamais son contenu
    assert len(message) <= pe.BUDGET_CARACTERES + 2_000


def test_une_question_sur_le_prix_et_une_source_introuvable_sont_ecartees(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    modele["sortie"] = [Q_PRIX, Q_FAUSSE_SOURCE, Q1]
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert [p["question"] for p in r.json()["points"]] == [Q1["question"]]


def test_la_visite_exigee_d_autres_lots_n_est_pas_une_question_du_notre():
    _, rc = _pieces()
    ccap = SimpleNamespace(type="ccap", file_name="CCAP.pdf", related_lots=["all"], extracted_text="Les entreprises des lots suivants :\n- Lot n°01 : Gros-œuvre\n- Lot n°02 : Terrassements\ndevront obligatoirement effectuer une "
                         "visite du site avant la remise de leur offre.\n")
    assert [p["question"] for p in pe.du_texte([rc, ccap], ["lot10"])] == []
    assert len(pe.du_texte([rc, ccap], ["lot1"])) == len(pe.du_texte([rc, ccap], ["lot10", "lot2"])) == len(pe.du_texte([rc, ccap])) == 1


def test_la_question_de_la_visite_s_enregistre_avec_sa_source(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    db_session.query(ProjectDocument).filter_by(file_name="RC-demo.pdf").update({"extracted_text": RC + "1.4 La visite du site est conseillée."})
    db_session.add(ProjectDocument(project_id=PID, type="cctp", file_url="/x", file_name="Clauses communes.pdf", extracted_text=CLAUSES, related_lots=["all"]))
    db_session.commit()
    points = client.post(f"/api/projects/{PID}/points-a-eclaircir").json()["points"]
    assert [p["question"][:28] for p in points] == ["Le règlement conseille la vi", Q1["question"][:28]]
    assert points[0]["source_document"] == "RC-demo.pdf" and "La visite du site est conseillée." in points[0]["extrait"]


def test_un_dossier_sans_passage_ambigu_n_appelle_pas_le_modele(client, db_session, test_org, modele):
    _projet(db_session, test_org.id, docs=False)
    db_session.add(ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="RC-demo.pdf", extracted_text="Texte administratif banal. " * 30))
    db_session.commit()
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert r.status_code == 200 and r.json()["points"] == [] and modele["appels"] == []
    assert _infos(db_session)["points_a_eclaircir"] == []                          # « préparé, rien à poser » : le bouton ne revient pas


def test_sans_aucune_piece_lisible_409(client, db_session, test_org, modele):
    _projet(db_session, test_org.id, docs=False)
    assert client.post(f"/api/projects/{PID}/points-a-eclaircir").status_code == 409 and modele["appels"] == []


def test_panne_du_modele_503_rien_n_est_enregistre_et_on_peut_recommencer(client, db_session, test_org, modele):
    _projet(db_session, test_org.id, infos={"objet": "x"})
    modele["erreur"] = RuntimeError("panne simulée")
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert r.status_code == 503 and "indisponible" in r.json()["detail"]
    assert _infos(db_session) == {"objet": "x"}
    assert db_session.query(CoutIA).filter(CoutIA.usage == "points_a_eclaircir").count() == 1      # payé, même sans réponse lisible
    modele["erreur"] = None
    assert client.post(f"/api/projects/{PID}/points-a-eclaircir").status_code == 200    # le verrou est bien rendu


def test_un_seul_appel_a_la_fois_par_projet(client, db_session, test_org, modele):
    import routers.points_eclaircir as route
    _projet(db_session, test_org.id)
    route._en_cours.add(PID)
    try:
        r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    finally:
        route._en_cours.discard(PID)
    assert r.status_code == 409 and "en préparation" in r.json()["detail"] and modele["appels"] == []


def test_plafond_de_dix_par_organisation_sur_24_heures(client, db_session, test_org, test_user, modele):
    import routers.points_eclaircir as route
    _projet(db_session, test_org.id)
    for _ in range(route.MAX_PAR_JOUR):
        db_session.add(AuditLog(organization_id=test_org.id, user_id=test_user.id, action=route.ACTION))
    db_session.commit()
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert r.status_code == 429 and "plafond" in r.json()["detail"] and modele["appels"] == []


def test_autre_organisation_404_pour_les_deux_routes(client, db_session, modele):
    db_session.add(Organization(id="org-autre", name="Autre entreprise (inventée)"))
    db_session.commit()
    _projet(db_session, "org-autre", pid="proj-autre")
    assert client.post("/api/projects/proj-autre/points-a-eclaircir").status_code == 404
    assert client.get("/api/projects/proj-autre/date-limite-questions").status_code == 404
    assert modele["appels"] == [] and _infos(db_session, "proj-autre") is None


def test_la_date_limite_des_questions_est_lue_sans_ia_et_calculee(client, db_session, test_org, modele):
    _projet(db_session, test_org.id, infos={"date_limite_reponse": "2027-03-22"}, docs=False)
    db_session.add(ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="RC-demo.pdf",
                                   extracted_text="Les questions parviennent à l'acheteur au plus tard 10 jours avant la date limite de dépôt des plis. " * 2))
    db_session.commit()
    r = client.get(f"/api/projects/{PID}/date-limite-questions")
    assert r.status_code == 200
    corps = r.json()
    assert (corps["statut"], corps["date"], corps["regle"], corps["document"]) == ("trouvee", "2027-03-12", "relative", "RC-demo.pdf")
    assert "R2132-6" in corps["rappel"] and modele["appels"] == []


def test_date_limite_des_questions_absente_a_verifier(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    corps = client.get(f"/api/projects/{PID}/date-limite-questions").json()
    assert corps["statut"] == "a_verifier" and corps["date"] is None and corps["motif"]


@pytest.mark.parametrize("jour,attendu", [("12/03/2027", ("trouvee", "2027-03-12", "17h00")), ("11/03/2027", ("a_verifier", None, None)),
                                          (None, ("a_verifier", None, None))])
def test_la_date_de_l_analyse_ne_s_affiche_que_si_le_reglement_l_ecrit(client, db_session, test_org, modele, jour, attendu):
    _projet(db_session, test_org.id, infos={"date_limite_reponse": "2027-03-22", "date_limite_questions": jour}, docs=False)
    db_session.add(ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="RC-demo.pdf",
                                   extracted_text="Le module d'échange avec l'acheteur ferme le vendredi 12 mars 2027 à 17h00."))
    db_session.commit()
    corps = client.get(f"/api/projects/{PID}/date-limite-questions").json()
    assert (corps["statut"], corps["date"], corps["heure"]) == attendu and modele["appels"] == []


# ── Retour de l'essai réel (2/11) : extraits partiels, faits déjà lus, page absente, réponse de l'acheteur ─────

@pytest.mark.parametrize("question", [
    "Le contenu de l'article 4 est tronqué : pourriez-vous nous transmettre le texte complet ?",
    "Le passage relatif au phasage semble coupé : pourriez-vous le compléter ?",
    "Pourriez-vous fournir la suite de l'extrait concernant les installations de chantier ?",
    "Le texte du paragraphe est partiel : pourriez-vous préciser la fin de la phrase ?",
    "Le passage est illisible : pourriez-vous le renvoyer sous une autre forme ?",
])
def test_une_question_sur_un_texte_tronque_ou_un_extrait_est_ecartee(question):
    assert pe.normaliser([{"question": question, "pourquoi": "Flou."}]) == []
    assert pe.normaliser([{"question": "Pourriez-vous préciser le phasage des travaux ?", "pourquoi": "Le passage est tronqué."}]) == []


def test_la_consigne_dit_que_les_passages_sont_des_extraits_et_demande_un_francais_correct():
    consigne = pe._SYSTEM.replace("Ne signale", "ne signale")
    assert "EXTRAITS" in consigne and "ne signale jamais une coupure" in consigne
    assert "vouvoiement" in consigne and "français correct" in consigne


def test_une_question_sur_un_fait_deja_lu_est_ecartee_seulement_si_l_analyse_a_la_valeur():
    q_crit = {"question": "Pourriez-vous préciser les critères de jugement des offres et leur pondération ?", "pourquoi": "Non détaillés."}
    q_valid = {"question": "Pourriez-vous confirmer la durée de validité des offres ?", "pourquoi": "Non lue."}
    q_autre = {"question": "Pourriez-vous préciser le phasage retenu pour la salle voisine ?", "pourquoi": "Flou."}
    sans = pe.normaliser([q_crit, q_valid, q_autre])
    assert len(sans) == 3                                                    # rien de connu : toutes gardées
    faits = {"criteres": [{"nom": "Valeur technique", "poids": 60}], "validite_offres_jours": 120}
    assert [p["question"] for p in pe.normaliser([q_crit, q_valid, q_autre], faits=faits)] == [q_autre["question"]]
    assert len(pe.normaliser([q_crit, q_valid, q_autre], faits={"criteres": [{"nom": "Prix", "poids": 100}]})) == 2   # la validité n'est pas connue


def test_les_faits_deja_lus_partent_au_modele_avec_la_consigne_de_ne_pas_les_demander(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    p = db_session.get(Project, PID)
    p.criteres_jugement = [{"nom": "Valeur technique", "poids": 60}, {"nom": "Autre critère inventé", "poids": 40}]
    p.infos_marche = {"validite_offres_jours": 120, "variantes_autorisees": False, "duree_marche": "8 mois (inventé)"}
    db_session.commit()
    modele["sortie"] = [{"question": "Pourriez-vous confirmer les critères de jugement retenus ?", "pourquoi": "x", "source_document": "RC-demo.pdf", "extrait": Q1["extrait"]}, Q1]
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert r.status_code == 200
    message = modele["appels"][0]
    assert "FAITS DÉJÀ LUS" in message and "Valeur technique 60 %" in message and "120 jours" in message and "8 mois (inventé)" in message
    assert [x["question"] for x in r.json()["points"]] == [Q1["question"]]


def test_une_question_sans_page_garde_sa_piece_comme_source_sans_page_inventee(client, db_session, test_org, modele):
    _projet(db_session, test_org.id)
    points = client.post(f"/api/projects/{PID}/points-a-eclaircir").json()["points"]
    assert points[0]["source_document"] == "RC-demo.pdf" and points[0]["source_page"] is None     # pièce sans PDF : pas de page, jamais « None » à l'écran


def test_la_lecture_filtre_les_points_deja_enregistres_sans_reecrire_la_base(client, db_session, test_org):
    """Les questions enregistrées avant les correctifs (tronqué, fait déjà lu, prix) s'affichent filtrées ; la base n'est pas touchée."""
    enregistres = [
        {"question": "Le contenu de l'article 4 est tronqué : pourriez-vous nous transmettre le texte complet ?", "pourquoi": "Coupé.", "source_document": "RC-demo.pdf", "source_page": 4, "extrait": "extrait"},
        {"question": "Pourriez-vous préciser les critères de jugement des offres ?", "pourquoi": "Non détaillés.", "source_document": "RC-demo.pdf", "source_page": 5, "extrait": "extrait"},
        {"question": "Pourriez-vous confirmer le montant estimé de l'opération ?", "pourquoi": "Budget.", "source_document": "RC-demo.pdf", "source_page": 6, "extrait": "extrait"},
        Q1,
    ]
    _projet(db_session, test_org.id, infos={"objet": "AO inventé", "points_a_eclaircir": enregistres})
    p = db_session.get(Project, PID)
    p.criteres_jugement = [{"nom": "Valeur technique", "poids": 100}]
    db_session.commit()

    corps = client.get(f"/api/projects/{PID}").json()
    assert [x["question"] for x in corps["infos_marche"]["points_a_eclaircir"]] == [Q1["question"]]
    assert corps["infos_marche"]["objet"] == "AO inventé"
    assert len(_infos(db_session)["points_a_eclaircir"]) == 4                     # la base garde tout : filtrage à la lecture seulement
    liste = client.get("/api/projects").json()
    assert next(x for x in liste if x["id"] == PID)["avancement"]["questions"] == 1


def test_la_question_d_un_autre_lot_attend_qu_on_l_ouvre(client, db_session, test_org):
    lot2 = {**Q1, "question": "Pourriez-vous préciser, pour le lot 2, le niveau de la qualification demandée ?"}
    _projet(db_session, test_org.id, infos={"points_a_eclaircir": [lot2, Q1]})
    p = db_session.get(Project, PID)
    p.lots_detectes = [{"id": "lot1", "nom": "Lot 1 — Gros œuvre"}, {"id": "lot2", "nom": "Lot 2 — Façades"}]
    db_session.commit()

    def posees():
        return [x["question"] for x in client.get(f"/api/projects/{PID}").json()["infos_marche"]["points_a_eclaircir"]]
    assert posees() == [Q1["question"]]
    p.selected_lot = "lot2"
    db_session.commit()
    assert posees() == [lot2["question"], Q1["question"]]


def test_la_lecture_d_une_analyse_ancienne_sans_points_ne_change_rien(client, db_session, test_org):
    _projet(db_session, test_org.id, infos={"objet": "AO inventé"})
    assert client.get(f"/api/projects/{PID}").json()["infos_marche"] == {"objet": "AO inventé"}


# ── 3/11 : plus de question sur ce que NOS extraits ne contiennent pas ──────────────────────────────────────────

@pytest.mark.parametrize("question,pourquoi", [
    ("Pourriez-vous préciser le nombre de pièces de la fourniture ?", "Les passages fournis ne donnent pas ce nombre."),
    ("Pourriez-vous confirmer la durée des prolongations ?", "Cette durée n'est pas fournie dans les passages."),
    ("Pourriez-vous préciser le calendrier des visites ?", "Le passage fourni ne mentionne aucune date."),
    ("Pourriez-vous indiquer la liste des locaux concernés ?", "Les extraits ne contiennent pas cette liste."),
    ("Les passages transmis ne précisent pas l'ordre des tâches : pourriez-vous le préciser ?", "Flou."),
    ("Pourriez-vous préciser l'accès au site ?", "L'information n'est pas donnée dans les passages disponibles."),
    ("Pourriez-vous préciser l'accès au site ?", "Ces passages ne présentent pas de plan d'accès."),
])
def test_une_question_sur_ce_que_les_passages_ou_extraits_ne_contiennent_pas_est_ecartee(question, pourquoi):
    assert pe.normaliser([{"question": question, "pourquoi": pourquoi}]) == []


def test_une_vraie_contradiction_du_dossier_reste_posee():
    vraie = {"question": "Le règlement indique 3 lots et le cahier des charges 2 lots ; pourriez-vous confirmer le nombre de lots ?",
             "pourquoi": "Le règlement et le cahier des charges se contredisent sur le nombre de lots."}
    assert len(pe.normaliser([vraie])) == 1
    assert len(pe.normaliser([{"question": "Pourriez-vous préciser le phasage du passage piéton provisoire ?", "pourquoi": "Deux pièces donnent des phases différentes."}])) == 1


def test_la_consigne_interdit_de_questionner_ce_que_les_extraits_ne_contiennent_pas():
    assert ("Ne pose une question que sur une ambiguïté ou une contradiction du dossier, "
            "jamais sur ce que les extraits ne contiennent pas.") in pe._SYSTEM


def test_plafond_jour_questions_se_regle_comme_les_autres_plafonds_du_jour(client, db_session, test_org, test_user, modele, monkeypatch):
    """PLAFOND_JOUR_QUESTIONS (rapport E2E-2) : lu à chaque demande comme PLAFOND_JOUR_ANALYSES / _MEMOIRES (services/plafonds_ia),
    10 par défaut (inchangé), 0 = pas de plafond ; la phrase dit le plafond réglé."""
    import routers.points_eclaircir as route
    from services import plafonds_ia
    assert plafonds_ia._PLAFONDS[plafonds_ia.ACTION_QUESTIONS] == ("PLAFOND_JOUR_QUESTIONS", 10)
    assert route.ACTION == plafonds_ia.ACTION_QUESTIONS
    _projet(db_session, test_org.id)
    for _ in range(2):
        db_session.add(AuditLog(organization_id=test_org.id, user_id=test_user.id, action=route.ACTION))
    db_session.commit()
    monkeypatch.setenv("PLAFOND_JOUR_QUESTIONS", "2")
    r = client.post(f"/api/projects/{PID}/points-a-eclaircir")
    assert r.status_code == 429 and "2 listes de questions" in r.json()["detail"] and modele["appels"] == []
    monkeypatch.setenv("PLAFOND_JOUR_QUESTIONS", "0")
    assert client.post(f"/api/projects/{PID}/points-a-eclaircir").status_code == 200, "0 coupe le plafond"


def test_date_limite_des_questions_lit_la_remise_d_un_lot_jamais_range(client, db_session, test_org, modele):
    """RESTES-3 — depuis D-05, `GET /critical-fields` ne range plus les champs : la date des questions relit la remise
    par la même lecture que l'écran (calculée depuis le RC), pas seulement `project.critical_fields`. Texte inventé."""
    _projet(db_session, test_org.id, docs=False)
    db_session.add(ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="RC-demo.pdf", extracted_text=(
        "Les offres doivent parvenir au plus tard le 22/03/2027 à 12h00. "
        "Les questions parviennent à l'acheteur au plus tard 10 jours avant la date limite de dépôt des plis. ")))
    db_session.commit()
    assert db_session.get(Project, PID).critical_fields is None
    corps = client.get(f"/api/projects/{PID}/date-limite-questions").json()
    assert (corps["statut"], corps["date"], corps["regle"]) == ("trouvee", "2027-03-12", "relative")
    db_session.expire_all()
    assert db_session.get(Project, PID).critical_fields is None       # lecture pure
