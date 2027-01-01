"""Une exigence commune qui ne vise que d'autres lots n'est ni montrée, ni confirmée, ni demandée, ni envoyée à la rédaction.

Vu sur un vrai règlement de neuf lots : le lot 2 recevait les qualifications des huit autres (« Lot 3 : justifier de la qualification
Qualibat 3211 »), et sa liste de pièces citait celle du lot 1. Rien n'est effacé : le lot 3, analysé plus tard, retrouve la sienne sans
que le règlement soit relu."""
import time

import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.notification import Notification
from models.project import Project, ProjectDocument
from services.exigences import exigences_pour_memoire
from services.exigences_du_lot import criteres_du_lot, du_lot, question_du_lot, texte_du_lot
from services.lots_cites import EnTete, en_tete
from services.relecture_memoire import sous_criteres_du_rc
from tests.test_dossier_modifie import AO, REGLEMENT, _analyser, _exigences, _remplacer, ao, ia  # noqa: F401

NEUF = [{"id": f"lot{n}", "nom": f"Lot {n} — {nom}"} for n, nom in enumerate(
    ("Terrassement / VRD", "Maçonnerie / Gros Œuvre", "Étanchéité", "Façade", "Menuiseries extérieures / Serrurerie"), 1)]
RC = REGLEMENT + """
Article 11 : Lot 1 : justifier de la qualification Qualibat 2112
Article 12 : Lot 2 (Façades) : justifier de la qualification Qualibat 6111
Article 13 : Lots autres que le lot 1 : disposer d'un effectif d'au moins 3 personnes
Article 14 : Tous les lots : fournir l'attestation d'assurance décennale"""


@pytest.mark.parametrize("phrase,lots,sauf", [
    ("Lot 3 : justifier", ["3"], False), ("Lots 4 et 5 : justifier", ["4", "5"], False), ("Lots 1, 3 et 5 : x", ["1", "3", "5"], False),
    ("Lots 1 à 4 : x", ["1", "2", "3", "4"], False), ("Lots 1, 2 ou 3 : x", ["1", "2", "3"], False), ("LOT N° 03 — Étanchéité : x", ["3"], False),
    ("Pour le lot n°3 (étanchéité), fournir", ["3"], False), ("Lot 1a : x", ["1a"], False), ("Lot B : x", ["2"], False), ("• Lot(s) 4 : x", ["4"], False),
    ("Lots autres que le lot 2 : x", ["2"], True), ("Tous les lots sauf le lot 2 : x", ["2"], True), ("À l'exception des lots 2 et 3 : x", ["2", "3"], True),
    ("Hors lot 2 : x", ["2"], True), ("Lot 1 uniquement : DPGF", ["1"], False), ("Lots 1 et 3 seulement (façades) : x", ["1", "3"], False),
    # Le nom de chacun entre deux numéros : vu sur un vrai règlement, un certificat réservé aux lots 1 et 4 était demandé au lot 6.
    ("Lots 1 (Dépose) et 4 (Couverture) : x", ["1", "4"], False), ("Pour le lot 01 – Dépose et 04 – Couverture ardoise : x", ["1", "4"], False),
    ("Lots 00 (Dépose), 01 (VRD/terrassement), 02 (Installation de chantier, démolition, gros œuvre et maçonnerie, ravalement enduit, planchers) et 03 (Zinc) : x",
     ["0", "1", "2", "3"], False), ("Lot 2 – Menuiseries et 2 portes : x", ["2"], False), ("Tous les lots sauf les lots 1 (Gros œuvre) et 2 (Bois) : x", ["1", "2"], True)])
def test_les_lots_qu_une_exigence_nomme_d_abord(phrase, lots, sauf):
    assert en_tete(phrase) == EnTete(lots, sauf)


@pytest.mark.parametrize("question,lot,reste", [
    ("Pourriez-vous préciser, pour le lot 4, si les deux qualifications sont exigées ?", "lot1", False),
    ("Pourriez-vous préciser, pour le lot 4, si les deux qualifications sont exigées ?", "lot4", True),
    ("Pourriez-vous préciser, pour le lot 4, si les deux qualifications sont exigées ?", None, True),
    ("Pour les lots 2 et 3, le délai est-il le même ?", "lot1", False), ("Pour les lots 2 et 3, le délai est-il le même ?", "lot3", True),
    ("Le piquetage est-il au lot 1 ou au lot 2 ?", "lot5", True), ("Le lot 3 alimente-t-il les autres lots ?", "lot1", True),
    ("Le délai vaut-il pour tous les lots ?", "lot1", True), ("Quel est le délai d'exécution ?", "lot1", True)])
def test_une_question_qui_ne_vise_qu_un_autre_lot(question, lot, reste):
    assert question_du_lot(lot, NEUF)(question) is reste


GRILLE = [{"nom": "Prix", "poids": 50, "sous_criteres": [{"nom": "Lot 1 uniquement : BPU (apprécié sur le DQE)", "poids": 45},
                                                         {"nom": "Lot 1 uniquement : DPGF", "poids": 5}]},
          {"nom": "Valeur technique", "poids": 40, "sous_criteres": [{"nom": "Moyens humains", "poids": 15}, {"nom": "Lots 2 et 3 : échantillons", "poids": 25}]},
          {"nom": "Lot 4 : délai", "poids": 10}, "illisible"]


def test_un_critere_reserve_a_un_autre_lot_ne_note_pas_celui_ci():
    def noms(lot):
        return [(c["nom"], [s["nom"] for s in c.get("sous_criteres", ())]) for c in criteres_du_lot(GRILLE, lot, NEUF) if isinstance(c, dict)]
    assert noms("lot5") == [("Prix", []), ("Valeur technique", ["Moyens humains"])]
    assert noms("lot4") == [("Prix", []), ("Valeur technique", ["Moyens humains"]), ("Lot 4 : délai", [])]
    assert noms("lot1")[0] == ("Prix", ["Lot 1 uniquement : BPU (apprécié sur le DQE)", "Lot 1 uniquement : DPGF"])
    assert criteres_du_lot(GRILLE, None, NEUF) == GRILLE and criteres_du_lot(None, "lot1", NEUF) is None       # dossier entier : tout


@pytest.mark.parametrize("nom, lots, dit", [
    ("Prix (lots 1, 3 et 5)", "135", "Prix"), ("Valeur technique – lot 4", "4", "Valeur technique"), ("Délai [Lots 1 à 3]", "123", "Délai"),
    ("Environnement (tous les lots sauf le lot 2)", "1345", "Environnement"), ("Prix : lots 2 et 4", "24", "Prix"), ("Prix (pour le lot 5)", "5", "Prix"),
    ("Lot 2 – Logistique et garanties", "2", "Logistique et garanties"), ("Lots 1 et 3 - Garanties / durabilité", "13", "Garanties / durabilité"),
    ("Lot 2 – Délai : 10 points", "2", "Lot 2 – Délai : 10 points"), ("Lot 4 – 30", "12345", "Lot 4 – 30"), ("Lots techniques – qualité", "12345", "Lots techniques – qualité"),
    ("Moyens du lot", "12345", "Moyens du lot"), ("Coordination (interfaces entre lots)", "12345", "Coordination (interfaces entre lots)"),
    ("Prix des prestations du lot 3", "12345", "Prix des prestations du lot 3"),
])
def test_une_grille_par_groupe_de_lots_ne_garde_que_celle_du_lot(nom, lots, dit):
    """Vu sur un vrai marché de 18 lots : huit grilles, une par groupe, et l'écran en montrait vingt-quatre critères."""
    lus = {l["id"][3:]: criteres_du_lot([{"nom": nom, "poids": 60, "sous_criteres": []}], l["id"], NEUF) for l in NEUF}
    assert {n for n, c in lus.items() if c} == set(lots)
    assert {c[0]["nom"] for c in lus.values() if c} == {dit}
    assert criteres_du_lot([{"nom": nom}], None, NEUF) == [{"nom": nom}]


def test_les_ecrans_et_la_relecture_lisent_les_criteres_du_lot_ouvert(client, db_session, test_org):
    db_session.add(Project(id="p-crit", organization_id=test_org.id, name="AO", lots_detectes=NEUF, selected_lot="lot5", selected_lot_name=NEUF[4]["nom"],
                           criteres_jugement=GRILLE, critical_fields={"lot5": {"criteres": {"value": GRILLE, "source": None}}}, current_step=6))
    db_session.add(MemoireTechnique(project_id="p-crit", lot="lot5", version=1, content_json={"preambule": "Bonjour."}, variables={}))
    db_session.commit()

    def noms(criteres):
        return [(c["nom"], len(c.get("sous_criteres", ()))) for c in criteres if isinstance(c, dict)]
    attendu = [("Prix", 0), ("Valeur technique", 1)]
    assert noms(client.get("/api/projects/p-crit").json()["criteres_jugement"]) == attendu
    assert noms(client.get("/api/projects/p-crit/critical-fields").json()["fields"]["criteres"]["value"]) == attendu
    notes = client.get("/api/projects/p-crit/memoire/criteres").json()["sous_criteres"]
    assert [s["nom"] for s in notes] == ["Moyens humains"]
    lignes = client.get("/api/projects/p-crit/memoire/relecture").json()["lignes"]
    assert [l["texte"] for l in lignes if l["type"] == "sous_critere"] == ["Moyens humains"]


def test_la_relecture_ne_cherche_jamais_un_sous_critere_de_prix():
    grille = [{"nom": "Prix", "sous_criteres": [{"nom": "BPU"}, {"nom": "DPGF"}]}, {"nom": "Offre", "sous_criteres": [{"nom": "Coût global"}, {"nom": "Phasage"}]}]
    assert sous_criteres_du_rc(grille) == [("Offre", "Phasage")]


@pytest.mark.parametrize("phrase", [
    None, "", "Tous les lots : x", "Lots concernés : 3", "Lot unique : x", "Remettre la DPGF du lot 3 : x", "Lot 3, assurer l'étanchéité : x",
    "Le lot 1 installe la base vie : les autres lots s'y raccordent", "Lot 3 et réception : x", "Lots 1 à douze : x", "Lot 4, 2 : x", "Fournir le DC1 (lot 3)",
    "Lots 5 (Menuiseries), 6 (Fluides) et lots comportant de l'isolation : x"])
def test_sans_lot_en_tete_elle_vaut_pour_tous(phrase):
    assert en_tete(phrase) is None


@pytest.mark.parametrize("texte,extrait,lots", [
    ("Lot 3 : justifier", None, "3"), ("Lots 4 et 5 : justifier", None, "45"), ("Lots autres que le lot 2 : x", None, "1345"), ("Fournir le DC1", None, "12345"),
    # Vu au CCAP du même dossier : « les piquetages sont intégrés à l'offre du lot 1 : Maçonnerie / Gros œuvre », où c'est le lot 2.
    ("Lot 1 (Maçonnerie / Gros œuvre) : intégrer les piquetages à l'offre", None, "12"),
    ("Lot 1 : intégrer les piquetages à l'offre", "Les piquetages sont intégrés à l’offre du lot 1: Maçonnerie / Gros œuvre.", "12"),
    ("Lot 1 : intégrer les piquetages à l'offre du terrassement", "Les piquetages sont dus par le lot 1.", "1")])
def test_a_quels_lots_vaut_une_exigence_commune(texte, extrait, lots):
    assert "".join(n for n in "12345" if du_lot(f"lot{n}", NEUF)(texte, extrait)) == lots
    assert all(du_lot(tout, NEUF)(texte, extrait) for tout in (None, "", "all")), "le dossier entier les a toutes"


@pytest.mark.parametrize("du_rc,ouvert,cite,vaut", [
    (["lot1", "lot2"], "lot1", "1a", True), (["lot1a", "lot1b"], "lot1a", "1", True), (["lot1a", "lot1b"], "lot1a", "1b", False),
    ([], "lot9", "9", True), ([], "lot9", "8", False)])
def test_les_sous_lots_et_les_lots_ajoutes_a_la_main(du_rc, ouvert, cite, vaut):
    assert du_lot(ouvert, [{"id": i, "nom": i} for i in du_rc])(f"Lot {cite} : justifier") is vaut


PAR_LOT = """1.1 Objet
Construction d'un gymnase en cinq lots ; le lot 1 installe la base de vie.
7.2 Contenu du mémoire
Pour tous : les moyens.
7.3 Mémoire spécifique au lot 01 : Terrassement
Ce mémoire comprend le plan de la base de vie.
7.3.1 Sanitaires
Leur nettoyage.
7.4 Critères des lots 2, 3 et 4
La façade.
7.5 Délais du lot 1 et du lot 5
Deux mois.
7.6 Pièces de tous les lots sauf le lot 2
Une fiche."""


@pytest.mark.parametrize("lot, absents", [
    ("lot1", {"La façade."}), ("lot2", {"Ce mémoire comprend le plan de la base de vie.", "Leur nettoyage."}),
    ("lot5", {"Ce mémoire comprend le plan de la base de vie.", "Leur nettoyage.", "La façade."}), ("all", set()), (None, set())])
def test_une_piece_commune_sans_les_articles_titres_pour_d_autres_lots(lot, absents):
    """Vu sur un vrai règlement : le lot 10 recevait dans son plan les sanitaires et la base de vie du « Mémoire spécifique au lot 01 »."""
    lu = texte_du_lot(PAR_LOT, lot, NEUF)
    phrases = {ligne for ligne in PAR_LOT.split("\n") if ligne.endswith(".")}
    assert {phrase for phrase in phrases if phrase not in lu} == absents
    assert lot not in ("all", None) or lu == PAR_LOT


def test_un_texte_hostile_se_juge_vite():
    debut = time.perf_counter()
    for texte in ("Lots " + "1, " * 5_000, "lot " * 5_000, "Lot 1 (" * 3_000, "Tous les lots sauf " * 1_000, "Lot 1 : " + "lot 1 (a" * 5_000):
        du_lot("lot2", NEUF)(texte, texte)
    for texte in ("7.3 Mémoire du lot 1\n" * 20_000, "lot 1\n" + "\n".join(f"{i % 90}.{i % 7} Article du lot {i % 9}" for i in range(20_000))):
        texte_du_lot(texte, "lot2", NEUF)
    assert time.perf_counter() - debut < 5


def _pieces(db, *champs) -> set:
    db.expire_all()
    return {(l.document_type_required, l.lot, l.source_in_rc) for l in db.query(ChecklistItem).filter_by(project_id=AO)
            if l.document_type_required in champs}


def test_chaque_lot_n_a_que_ses_exigences(client, ao):  # noqa: F811
    _remplacer(ao, "RC.pdf", RC)
    assert _analyser(client, "lot1") == ["passe1-admin", "passe2-lot1"]
    commun = {"Article 5", "Article 6", "Article 7", "Article 2"}
    # `_exigences` ne garde que neuf signes : « Article 11 » et « Article 12 » n’en feraient qu’un.
    lues = lambda lot: {e["source_excerpt"][:10].strip(" :") for e in client.get(f"/api/projects/{AO}/compliance?lot={lot}").json()}  # noqa: E731
    assert lues("lot1") == commun | {"Article 11", "Article 14"}
    projet = ao.query(Project).filter_by(id=AO).one()
    assert "Lot 1 : justifier de la qualification Qualibat 2112" in {e.exigence_text for e in exigences_pour_memoire(ao, projet)}
    assert not any("6111" in e.exigence_text or "3 personnes" in e.exigence_text for e in exigences_pour_memoire(ao, projet))
    assert _pieces(ao, "qualibat_rge", "effectifs") == {("qualibat_rge", "lot1", "Article 11 : Lot 1 : justifier de la qualification Qualibat 2112")}

    # Le lot 2 : le règlement n'est pas relu, ses demandes l'attendaient.
    assert _analyser(client, "lot2") == ["passe2-lot2"]
    assert lues("lot2") == commun | {"Article 12", "Article 13", "Article 14"} and lues("lot1") == commun | {"Article 11", "Article 14"}
    assert {(lot, source[:10]) for _, lot, source in _pieces(ao, "qualibat_rge")} == {("lot1", "Article 11"), ("lot2", "Article 12")}
    assert ao.query(ComplianceItem).filter_by(project_id=AO, lot="_commun").count() == 7, "rien n'est effacé"


def test_tout_confirmer_ne_confirme_pas_ce_qu_on_ne_voit_pas(client, ao):  # noqa: F811
    _remplacer(ao, "RC.pdf", RC)
    _analyser(client, "lot1")
    reponse = client.post(f"/api/projects/{AO}/compliance/confirmer-groupe", json={"groupe": "candidature"}).json()
    ao.expire_all()
    confirmees = {e.exigence_text[:5] for e in ao.query(ComplianceItem).filter_by(project_id=AO, status="couvert")}
    assert reponse["exigences"] == len(_exigences(client)) and "Lot 1" in confirmees and "Lot 2" not in confirmees


def test_le_message_compte_ce_que_l_ecran_montre(client, ao):  # noqa: F811
    _remplacer(ao, "RC.pdf", RC)
    _analyser(client, "lot1")
    visibles = len(client.get(f"/api/projects/{AO}/compliance?lot=lot1").json())
    corps = ao.query(Notification).filter_by(project_id=AO, type="analysis_ready").one().corps
    assert visibles == 6 and f"{visibles} exigences relevées" in corps


def test_ce_que_dit_le_cahier_du_lot_n_est_pas_ecarte_par_la_demande_d_un_autre(client, ao):  # noqa: F811
    """Le même passage, lu pour un autre lot au règlement et pour celui-ci dans son cahier."""
    demande = "Lot 2 : fournir le plan de calepinage"
    _remplacer(ao, "RC.pdf", REGLEMENT + f"\nArticle 11 : {demande}")
    _remplacer(ao, "CCTP lot 1.pdf", f"CCTP du lot 1.\nArticle 11 : {demande}")
    _analyser(client, "lot1")
    assert [e.lot for e in ao.query(ComplianceItem).filter(ComplianceItem.source_excerpt.like("Article 11%"))] == ["_commun", "lot1"]


def test_les_reponses_de_l_acheteur_aux_autres_lots_ne_s_y_melent_pas(db_session, test_org):
    """Salle de sports, janvier 2027 : trente-six réponses de l'acheteur, lues aussi pour le lot 2, y mettaient quarante exigences des dix autres."""
    lots = [{"id": f"lot{n}", "nom": f"Lot {n} — {nom}"} for n, nom in ((1, "Désamiantage"), (2, "Terrassements"), (9, "Chauffage"))]
    db_session.add(Project(id="ao-rep", organization_id=test_org.id, name="AO", selected_lot="lot2", lots_detectes=lots))
    db_session.add_all(ProjectDocument(id=f"p{n}", project_id="ao-rep", type=type_, file_url="x", file_name=nom, related_lots=siens) for n, (type_, nom, siens) in enumerate((
        ("additif", "Questions.pdf", ["all"]), ("cctp", "CCTP LOT 02.pdf", ["2"]))))
    db_session.add_all(ComplianceItem(project_id="ao-rep", lot=lot, category="technique", exigence_text=texte, source_document=piece) for lot, texte, piece in (
        ("lot2", "Lot 09 : fixer le caisson sur la paroi", "Questions.pdf"), ("lot2", "Lot 02 : planéité de 6 mm sous la règle de 3 m", "Questions.pdf"),
        ("lot2", "Les lots 01 et 02 sont exclus du compte prorata", "Questions.pdf"), ("lot2", "Lot 09 : laisser libre la tranchée du réseau de chaleur", "CCTP LOT 02.pdf")))
    db_session.commit()
    dites = {e.exigence_text[:12] for e in exigences_pour_memoire(db_session, db_session.get(Project, "ao-rep"))}
    assert dites == {"Lot 02 : pla", "Les lots 01 ", "Lot 09 : lai"}
