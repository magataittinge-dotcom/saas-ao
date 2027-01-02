"""Le plan que suit la rédaction (services/plan_dossier.py) : celui que l'écran du plan montre, tant qu'il compte. Sans IA ; données inventées.
Ce que l'écran montre, et quelle pièce donne le plan : test_plan_memoire_routes.py."""
import io

import pytest

from models.organization import Organization
from models.plan_memoire import PlanMemoire
from models.project import Project, ProjectDocument
from services.document_processor import texte_docx
from services.exigences import exigences_pour_memoire
from services.plan_dossier import ChoixDuPlan, choix_du_plan, limites_du_memoire, plan_de_la_redaction
from tests.cadre_fabrique import ENVIRONNEMENT, TECHNIQUE, cadre_par_critere
from tests.test_parties_annoncees import A_PART
from tests.test_plan_memoire_routes import (  # noqa: F401 — un dossier dont le règlement ne donne pas de plan, et des pièces qui en donnent un
    CADRE, NOTES, PID, RC_TROIS, URL, _corps, _exigence, _pas_de_limite, _piece, _projet,
)


def _redaction(db, lot="lot1"):
    """(le plan que suit la rédaction, sa limite de pages)."""
    db.expire_all()
    projet = db.query(Project).filter(Project.id == PID).one()
    return plan_de_la_redaction(db, projet, lot, exigences_pour_memoire(db, projet, lot))


def _suivi(db, lot="lot1"):
    return _redaction(db, lot)[0]


def _parties(plan):
    return [(f"{p['partie']}.{p['sous_cle']}", p["titre"], p["chapitre"]["titre"]) for p in plan]


def _a_l_ecran(client, suffixe=""):
    return [(p["cle"], p["titre"], p["chapitre"]["titre"]) for p in client.get(URL + suffixe).json()["parties"] if not p["retiree"]]


@pytest.fixture
def dossier(db_session, test_org):
    _projet(db_session, test_org.id)
    return db_session


@pytest.fixture
def avec_cadre(dossier):
    _piece(dossier, "cadre_reponse", "Cadre.docx", CADRE)
    return dossier


def test_sans_rien_enregistrer_la_redaction_suit_le_plan_que_l_ecran_montre(client, avec_cadre):
    plan = _suivi(avec_cadre)
    assert _parties(plan) == _a_l_ecran(client) and [p["chapitre"]["numero"] for p in plan][::len(plan) - 1] == ["1", "3"]
    # les mots de l'acheteur, que l'écran ne montre pas entiers
    assert plan[0]["chapitre"]["demande"]["details"].startswith("Décrivez votre méthode.\n- Analyse des contraintes du site")


def test_l_acheteur_ne_donne_pas_de_plan_le_modele_entier_est_redige(dossier):
    assert _suivi(dossier) is None


def test_un_plan_par_chapitres_modifie_est_suivi_sans_attendre_sa_validation(client, avec_cadre):
    corps = _corps(client.get(URL).json()["parties"])
    corps["parties"] = corps["parties"][::-1]
    corps["parties"].insert(0, {"cle": "partie_a.ajout_40", "titre": "Nos labels", "chapitre": {"id": "chap_1", "titre": "Nos engagements"}})
    assert client.put(URL, json=corps).json()["valide"] is False
    plan = _suivi(avec_cadre)
    assert _parties(plan) == _a_l_ecran(client) and _parties(plan)[0] == ("partie_a.ajout_40", "Nos labels", "Nos engagements")
    assert client.post(URL + "/valider").json()["valide"] is True and _suivi(avec_cadre) == plan


def test_le_plan_habituel_choisi_malgre_celui_de_l_acheteur(client, avec_cadre):
    """Un choix de l'entreprise : jamais défait. Non validé, il ne change rien au modèle, comme avant."""
    habituel = client.get(URL + "?modele=habituel").json()["parties"]
    client.put(URL, json=_corps(habituel))
    assert _suivi(avec_cadre) is None
    client.post(URL + "/valider")
    plan = _suivi(avec_cadre)
    assert [f"{p['partie']}.{p['sous_cle']}" for p in plan] == [p["cle"] for p in habituel if not p["retiree"]]
    assert not any("chapitre" in p or "numero" in p for p in plan)


@pytest.mark.parametrize("parties", [[], [{"cle": "partie_z.delai"}], ["texte"], [None], {"cle": "partie_a.historique"}])
def test_un_plan_enregistre_illisible_ne_compte_pas(client, avec_cadre, test_org, caplog, parties):
    attendu = _suivi(avec_cadre)
    avec_cadre.add(PlanMemoire(project_id=PID, organization_id=test_org.id, lot="lot1", parties=parties, version=1))
    avec_cadre.commit()
    assert _suivi(avec_cadre) == attendu and attendu
    assert [r.getMessage() for r in caplog.records if "illisible" in r.getMessage()] == [f"Plan du mémoire illisible pour {PID} : ignoré"]


def test_ni_le_plan_d_une_autre_organisation_ni_celui_d_un_autre_lot(client, avec_cadre, test_org):
    attendu = _suivi(avec_cadre)
    autre = [{"cle": "partie_a.historique", "titre": "Espion", "chapitre": {"id": "chap_1", "titre": "Ailleurs"}}]
    avec_cadre.add(Organization(id="org-autre", name="Autre BTP"))
    avec_cadre.add(PlanMemoire(project_id=PID, organization_id="org-autre", lot="lot1", parties=autre, version=1))
    avec_cadre.add(PlanMemoire(project_id=PID, organization_id=test_org.id, lot="lot9", parties=autre, version=1))
    avec_cadre.commit()
    assert _suivi(avec_cadre) == attendu
    assert _parties(_suivi(avec_cadre, "lot9")) == [("partie_a.historique", "Espion", "Ailleurs")]


def test_chaque_lot_suit_le_cadre_du_sien(client, avec_cadre):
    avec_cadre.query(Project).filter(Project.id == PID).update({"lots_detectes": [{"id": "lot1"}, {"id": "lot2"}]})
    _piece(avec_cadre, "cadre_reponse", "Cadre lot 2.docx", CADRE.replace("Planning", "Qualité"), ["2"])
    assert _suivi(avec_cadre)[-1]["chapitre"]["titre"] == "Planning" and _suivi(avec_cadre, "lot2")[-1]["chapitre"]["titre"] == "Qualité"


CRITERES = {nom: texte_docx(io.BytesIO(cadre_par_critere(*critere))) for nom, critere in (("Critère 2.docx", TECHNIQUE), ("Critère 3.docx", ENVIRONNEMENT))}
CHAPITRES = [s[1].split(" : ")[0] for critere in (TECHNIQUE, ENVIRONNEMENT) for s in critere[2:]]


def _chapitres(db, lot="lot1"):
    return [t.split(" : ")[0] for t in dict.fromkeys(p["chapitre"]["titre"] for p in _suivi(db, lot))]


def _sources(client):
    return [c["demande"]["source"]["document"] for c in client.get(URL).json()["chapitres"] if c["demande"]]


def test_les_cadres_que_l_acheteur_donne_un_par_critere_font_un_seul_plan(client, dossier):
    for nom in sorted(CRITERES, reverse=True):                                  # déposés dans le désordre
        _piece(dossier, "cadre_reponse", nom, CRITERES[nom])
    assert _chapitres(dossier) == CHAPITRES and _parties(_suivi(dossier)) == _a_l_ecran(client)
    assert _sources(client) == ["Critère 2.docx"] * 2 + ["Critère 3.docx"] * 2


def test_un_critere_qui_note_un_cadre_entier_est_dit_a_chacune_de_ses_parties(client, dossier):
    for nom, texte in zip(("26-032 CRT.docx", "26-032 PAE.docx"), CRITERES.values()):
        _piece(dossier, "cadre_reponse", nom, texte)
    dossier.query(Project).one().criteres_jugement = [{"nom": "Zorglub quantique (PAE)", "poids": 10}, {"nom": "Prix", "poids": 90}]
    dossier.commit()
    servis = dict.fromkeys(p["chapitre"]["titre"] for p in _suivi(dossier) if p["criteres"])
    assert list(servis) == CHAPITRES[2:] and _parties(_suivi(dossier)) == _a_l_ecran(client)


@pytest.mark.parametrize("nom, tags", [("Critère 3.docx", ["1"]), ("Critère 3.xlsx", None)], ids=["celui du lot", "un tableur, remis à part"])
def test_deux_cadres_qui_ne_vont_pas_ensemble_ne_font_pas_un_plan(dossier, nom, tags):
    _piece(dossier, "cadre_reponse", "Critère 2.docx", CRITERES["Critère 2.docx"], ["all"])
    _piece(dossier, "cadre_reponse", nom, CRITERES["Critère 3.docx"], tags or ["all"])
    assert _chapitres(dossier) == (CHAPITRES[2:] if tags else CHAPITRES[:2])


def test_le_cadre_en_word_passe_avant_son_pdf(client, dossier):
    """Le mémoire s'écrit dans le premier."""
    _piece(dossier, "cadre_reponse", "Critère 2.pdf", CRITERES["Critère 2.docx"])
    _piece(dossier, "cadre_reponse", "Critère 2.docx", CRITERES["Critère 2.docx"])
    assert _sources(client) == ["Critère 2.docx"] * 2 and _chapitres(dossier) == CHAPITRES[:2]


def test_ce_qu_une_autre_piece_demande_va_a_la_partie_qui_le_traite(avec_cadre):
    """Le cadre donne le plan ; le cahier des charges demande une note de plus : la rédaction la reçoit dans les mots de l'acheteur."""
    _piece(avec_cadre, "cctp", "CCTP.pdf", "Le mémoire technique comprendra :\n- les moyens humains affectés, avec leurs habilitations ;\n- le planning.\n")
    demandes = [d["details"] or d["libelle"] for p in _suivi(avec_cadre) for d in p["demandes"]]
    assert any("habilitations" in d for d in demandes)


def test_ce_que_le_ccap_demande_dans_une_note_a_part_a_ses_parties(dossier):
    """Le CCAP dit ce que doit contenir le « mémoire environnemental » : un chapitre à lui ; ceux du mémoire ne changent pas."""
    _piece(dossier, "rc", "RC 2.pdf", RC_TROIS)
    avant = [c for _cle, _titre, c in _parties(_suivi(dossier))]
    _piece(dossier, "ccap", "CCAP.pdf", A_PART + "\nLe mémoire technique est limité à 12 pages.")
    plan, limite = _redaction(dossier)
    titres = {titre for _cle, titre, chapitre in _parties(plan) if chapitre == "Mémoire environnemental"}
    assert {"Durabilité des équipements", "Réparabilité des équipements"} <= titres
    autres = [c for c in dict.fromkeys(c for _cle, _titre, c in _parties(plan)) if c != "Mémoire environnemental"]
    assert autres == [c for c in dict.fromkeys(avant) if c in autres] and limite is None       # la longueur ne se lit pas dans le CCAP
    demandes = {d["libelle"] for p in plan for d in p["demandes"]}
    assert {"La composition et la provenance des matériaux", "La durabilité des équipements (durée de vie)"} <= demandes


def test_un_reglement_qui_annonce_les_parties_donne_aussi_le_plan(dossier):
    _piece(dossier, "rc", "RC 2.pdf", RC_TROIS)
    assert list(dict.fromkeys(p["chapitre"]["titre"] for p in _suivi(dossier))) == [
        "Méthodologie", "Références", "Planning", *NOTES]


def test_un_reglement_limite_les_parties_qu_il_annonce_une_par_une(dossier):
    _piece(dossier, "rc", "RC.pdf", "Le mémoire technique comprendra :\n1. Organisation du chantier (5 pages maximum)\n2. Moyens humains affectés au chantier\n"
           "3. Démarche environnementale (2 pages maximum)\n", ["all"])
    project = dossier.get(Project, PID)
    suivie, du_dossier = limites_du_memoire(dossier, project, "lot1", [])
    assert suivie == du_dossier == plan_de_la_redaction(dossier, project, "lot1", [])[1]
    assert [(c["nom"], c["pages"]) for c in suivie["chapitres"]] == [("Organisation du chantier", 5), ("Démarche environnementale", 2)]
    assert set(c["id"] for c in suivie["chapitres"]) <= {p["chapitre"]["id"] for p in _suivi(dossier)}
    _piece(dossier, "rc", "RC 2.pdf", "Le mémoire technique est limité à 12 pages.", ["all"])
    les_deux, _ = limites_du_memoire(dossier, project, "lot1", [])
    assert les_deux["pages"] == les_deux["en_tout"]["pages"] == 12 and les_deux["chapitres"] == suivie["chapitres"]      # celle du tout ne lève pas les leurs
    assert plan_de_la_redaction(dossier, project, "lot1", [])[1] == les_deux


def test_le_memoire_demande_a_un_autre_lot_ne_donne_pas_de_partie(dossier):
    dossier.query(Project).filter(Project.id == PID).update({"lots_detectes": [{"id": "lot1", "nom": "Lot 1 — Voirie"}, {"id": "lot2", "nom": "Lot 2 — Gros œuvre"}]})
    _piece(dossier, "rc", "RC 2.pdf", "7.3 Mémoire spécifique au lot 02 : Gros œuvre\nCe mémoire technique comprend notamment :\n- le nettoyage des sanitaires ;\n"
                                      "- le compte prorata ;\n- la base de vie.\n7.4 Durée de validité\nCent vingt jours.")
    assert "sanitaires" not in str(_suivi(dossier)) and "sanitaires" in str(_suivi(dossier, "lot2"))


def test_les_prestations_supplementaires_du_lot_ont_leur_partie_quand_le_reglement_le_demande(client, avec_cadre):
    """Vu sur un vrai règlement : « le mémoire précise également les dispositions relatives aux PSE », et le plan n'en disait rien."""
    _piece(avec_cadre, "rc", "RC 2.pdf", "7.2 Mémoire\nLe mémoire technique précise également les dispositions relatives aux PSE applicables au lot concerné.")
    avec_cadre.query(Project).filter(Project.id == PID).update({
        "lots_detectes": [{"id": "lot1", "nom": "Lot 1 — Voirie"}, {"id": "lot2", "nom": "Lot 2 — Gros œuvre"}],
        "critical_fields": {lot: {"prestations_supplementaires": {"value": {"prestations": [
            {"code": "PSE 1-1", "nom": "Enrobés drainants", "lot": "lot1"}], "ecartee": True}, "source": {}}} for lot in ("lot1", "lot2")}})
    avec_cadre.commit()
    pse = "PSE 1-1 (Enrobés drainants)"
    partie = next(p for p in client.get(URL).json()["parties"] if p["titre"] == pse)
    assert not partie["retiree"] and "dispositions relatives aux PSE" in partie["source"]["extrait"]
    ecrite = next(p for p in _suivi(avec_cadre) if p["titre"] == pse)
    assert ecrite["chapitre"]["titre"] != pse, "un cadre imposé ne reçoit pas de chapitre de plus"
    assert pse not in str(_suivi(avec_cadre, "lot2")), "le lot 2 n'en a aucune"


def _notes(db, *noms):
    db.query(Project).filter(Project.id == PID).update({"criteres_jugement": [
        {"nom": "Valeur technique", "poids": 60, "sous_criteres": [{"nom": n, "poids": 20} for n in noms]}, {"nom": "Prix", "poids": 40}]})
    db.commit()


def test_sans_plan_demande_la_redaction_suit_les_criteres_notes(client, dossier):
    """Un chapitre par sous-critère, sous ses mots et avec l'endroit où le règlement le note ; le plan habituel reste au choix."""
    _notes(dossier, "Moyens humains", "Gestion des déchets", "Visite sur site")
    _piece(dossier, "rc", "RC 2.pdf", "Jugement des offres\n- Moyens humains (20 points)\n- La gestion des déchets du chantier (20 points)\n")
    dossier.add(_exigence("e-visite", "Rendre compte de la visite sur site", "RC 2.pdf"))
    dossier.commit()
    vu = client.get(URL).json()
    assert vu["plan_acheteur"] == {"origine": "criteres", "chapitres": 3, "suivi": True, "sanction": None, "source": {
        "type": "critere", "document": "RC 2.pdf", "page": None, "extrait": "- Moyens humains (20 points)"}}
    # « Visite sur site » n'est pas dans le règlement : les mots que l'IA en a relevés ne passent pas pour ceux de l'acheteur
    demandes = [(c["titre"], c["demande"]["poids"], c["demande"]["source"]["document"]) for c in vu["chapitres"] if c["demande"]]
    assert demandes == [("Moyens humains", 20, "RC 2.pdf"), ("Gestion des déchets", 20, "RC 2.pdf"), ("Visite sur site", 20, None)]
    plan = _suivi(dossier)
    assert _parties(plan) == _a_l_ecran(client) and list(dict.fromkeys(p["chapitre"]["titre"] for p in plan)) == [d[0] for d in demandes]
    # le plan habituel, sur demande : ni chapitre, ni sous-critère pris pour une demande du dossier
    habituel = client.get(URL + "?modele=habituel").json()
    assert habituel["chapitres"] == [] and habituel["plan_acheteur"]["suivi"] is False and habituel["a_couvrir"] == []
    assert [(p["titre"], p["attendue"]) for p in habituel["parties"] if ".ajout_" in p["cle"]] == [
        ("Un zorglub quantique inventé", habituel["parties"][-2]["attendue"]), ("Visite sur site", None)]
    assert not [a for p in habituel["parties"] for a in p["attendues"] if a["source"]["type"] == "critere"]
    client.post(URL + "/valider", json=_corps(habituel["parties"]))
    assert not any("chapitre" in p for p in _suivi(dossier))


def test_les_points_notes_sous_un_critere_ont_leur_partie_sauf_ceux_des_autres_lots(client, dossier):
    _notes(dossier, "Moyens humains", "Gestion des déchets", "Planning")
    _piece(dossier, "rc", "RC 2.pdf", "Jugement des offres\n1.1 Moyens humains\n- Personne référente au chantier\n- CV de l'équipe\n"
                                      "- Plongeurs, pour les lots 2 et 3\n20\n1.2 Gestion des déchets\n20\n")
    plan = _parties(_suivi(dossier))
    assert plan == _a_l_ecran(client)
    titres = [titre for _cle, titre, chapitre in plan if chapitre == "Moyens humains"]
    assert titres[:2] == ["Personne référente au chantier", "CV de l'équipe"] and "Plongeurs" not in str(titres)


def test_un_plan_demande_par_le_dossier_passe_avant_les_criteres(client, avec_cadre):
    _notes(avec_cadre, "Moyens humains", "Gestion des déchets", "Visite sur site")
    vu = client.get(URL).json()
    assert vu["plan_acheteur"]["origine"] == "dossier" and vu["plan_acheteur"]["source"]["type"] == "cadre"
    assert [c["titre"] for c in vu["chapitres"] if c["demande"]] == ["Mode opératoire", "Moyens humains et matériels", "Planning"] and vu["a_couvrir"] == []


def test_le_cahier_des_charges_n_est_pas_l_endroit_ou_le_sous_critere_est_note(client, dossier):
    _notes(dossier, "Moyens humains", "Gestion des déchets", "Visite sur site")
    _piece(dossier, "cctp", "CCTP.pdf", "Article 4 : gestion des déchets (3 points de collecte)")
    assert {c["demande"]["source"]["document"] for c in client.get(URL).json()["chapitres"] if c["demande"]} == {None}


# ── Un mémoire qui a une limite de pages ──────────────────────────────────────

def _cles(plan):
    return plan and [f"{p['partie']}.{p['sous_cle']}" for p in plan]


def test_une_limite_de_pages_fait_suivre_le_plan_montre_meme_sans_validation(client, dossier):
    """Dans douze pages, les 25 sections du modèle se réduiraient à quelques phrases chacune."""
    assert _redaction(dossier) == (None, None)
    _piece(dossier, "rc", "RC 2.pdf", "Le mémoire technique est limité à 12 pages.")
    parties = client.get(URL).json()["parties"]
    montrees = [p["cle"] for p in parties if not p["retiree"]]
    plan, limite = _redaction(dossier)
    assert _cles(plan) == montrees and 0 < len(montrees) < 25 and (limite["pages"], limite["source"]["document"]) == (12, "RC 2.pdf")
    # celui que l'entreprise a changé, pas encore validé
    corps = _corps(parties)
    next(p for p in corps["parties"] if p["cle"] == montrees[0])["retiree"] = True
    assert client.put(URL, json=corps).json()["valide"] is False
    assert _cles(_suivi(dossier)) == montrees[1:]


def test_la_limite_suivie_est_celle_de_l_entreprise(client, dossier):
    _piece(dossier, "rc", "RC 2.pdf", "Le mémoire technique est limité à 12 pages.")
    corps = _corps(client.get(URL).json()["parties"])
    client.put(URL, json={**corps, "longueur": {"pages": 8, "dossier": 12}})
    plan, limite = _redaction(dossier)
    assert plan and (limite["pages"], limite["source"]) == (8, None)
    # aucune limite retenue : un plan habituel que personne n'a validé ne compte pas, comme avant
    client.put(URL, json={**corps, "longueur": {"pages": 0, "dossier": 12}})
    assert _redaction(dossier) == (None, None)
    # l'entreprise en donne une que le dossier n'a pas
    dossier.query(PlanMemoire).delete()
    dossier.query(ProjectDocument).filter_by(file_name="RC 2.pdf").delete()
    dossier.commit()
    client.put(URL, json={**corps, "longueur": {"pages": 15, "dossier": None}})
    assert _redaction(dossier)[1]["pages"] == 15 and _suivi(dossier)


def test_la_limite_se_dit_aussi_quand_le_plan_est_valide_ou_celui_de_l_acheteur(client, avec_cadre):
    _piece(avec_cadre, "rc", "RC 2.pdf", "Le mémoire technique est limité à 12 pages.")
    attendu = _cles(_suivi(avec_cadre))
    assert _redaction(avec_cadre)[1]["pages"] == 12 and _parties(_suivi(avec_cadre))
    client.post(URL + "/valider")
    plan, limite = _redaction(avec_cadre)
    assert limite["pages"] == 12 and _cles(plan) == attendu


def test_les_references_cochees_d_avance_viennent_du_meme_plan(client, dossier):
    projet = dossier.query(Project).filter(Project.id == PID).one()
    assert choix_du_plan(dossier, projet, "lot1") == ChoixDuPlan()
    _piece(dossier, "rc", "RC 2.pdf", "Le mémoire technique est limité à 12 pages, avec vos références.")
    assert choix_du_plan(dossier, projet, "lot1").references is not None


@pytest.mark.parametrize("piece, type_, donne", [("CCAP.pdf", "ccap", False), ("CCTP.pdf", "cctp", False), ("Annexe au règlement.pdf", "autre", True)])
def test_une_clause_du_contrat_ne_donne_pas_le_plan(client, dossier, piece, type_, donne):
    """« Le titulaire remettra un mémoire comprenant… » lu au CCAP se demande à celui qui a le marché : les critères notés gardent leur plan."""
    _piece(dossier, type_, piece, "Article 1.")
    dossier.add(_exigence("exi-clause", "Le mémoire technique comprendra : la gestion des déchets ; les nuisances sonores ; la protection des eaux ; "
                                        "le planning des travaux ; les moyens humains.", piece))
    dossier.commit()
    assert bool(client.get(URL).json()["chapitres"]) is donne
