"""Le planning joint par l'acheteur : les dates du lot à côté du délai que l'entreprise annonce, ou l'aveu qu'aucune ne s'y relève.

Deux formes vues dans de vrais dossiers, réécrites ici : le tableau d'un logiciel, plusieurs lignes collées sur une seule, et le dessin dont il ne
reste que des étiquettes."""
import time
from datetime import date
from types import SimpleNamespace

import pytest

from models.project import TEXTE_PROVISOIRE, Project, ProjectDocument
from schemas.memoire import PlanningRequest
from services.planning_acheteur import pour_le_lot, taches

LOGICIEL = (
    "N° Nom de la tâche Durée Début Fin 1 PERIODE DE PREPARATION 5 semaines Lun 01/03/27 Ven 02/04/27\n2\n"
    "3 LOT 01 - VOIRIE 45 jours Lun 05/04/27 Ven 04/06/27 4 Phase 1 (base) 20 jours Lun 05/04/27 Ven 30/04/27 "
    "5 Enrobés 2 semaines Lun 24/05/27 Ven 04/06/27\n6 LOT 02 - SERRURERIE 30 jours Lun 10/05/27 Ven 18/06/27\n"
    "7 Réception 1 jour Mer 30/06/27 Mer 30/06/27\n"
    "L M M J V S D L M M J V S D 01 Mar 27 08 Mar 27 15 Mar 27 22 Mar 27 29 Mar 27 05 Avr 27 12 Avr 27 19 Avr 27\n")
DESSINE = "PLANNING PREVISIONNEL\nPréparation\nLot 1 Gros œuvre\nLot 2 Façades\nLot 3 Menuiseries\nsept. oct. nov. déc. janv.\nOPR\nRéception"


# Des cases qui se touchent, un nom replié sur deux lignes, les études de l'acheteur en tête, aucun lot nommé.
OUVRAGES = (
    "N° Nom de la tâche Durée Début Fin\n1 Etudes 95 jours Lun 29/06/26Ven 06/11/26\n"
    "2 Validation 5 jours Lun 09/11/26Ven 13/11/26 3 Consultation 26 jours Lun 16/11/26Lun 04/01/27\n4 Analyse et notification 35 jours Mar 05/01/27Lun 22/02/27\n"
    "5 Préparation de chantier et \nvalidation\n20 jours Mar \n23/02/27\nLun \n22/03/27 6 Dépose faux plafond 5 jours Jeu 01/04/27Mer 07/04/27\n"
    "7 Décapage des anciennes conduites5 jours Mar 23/03/27Mar 30/03/27\n8 Pose des faux plafonds 10 jours Mar 15/06/27Lun 28/06/27\n9\nEtudes\nConsultation\n"
    "26 02 09 16 23 30\nNov 26 Déc 26 Jan 27 Fév 27 Mar 27 Avr 27 Mai 27 Jui 27 Jul 27\n")


def _piece(texte, nom="Planning.pdf", lots=("all",)):
    return SimpleNamespace(file_name=nom, extracted_text=texte, related_lots=list(lots))


def test_chaque_ligne_du_tableau_se_lit_meme_collee_a_la_precedente():
    assert [(t.nom, t.debut, t.fin) for t in taches(LOGICIEL)] == [
        ("PERIODE DE PREPARATION", date(2027, 3, 1), date(2027, 4, 2)),
        ("LOT 01 - VOIRIE", date(2027, 4, 5), date(2027, 6, 4)),
        ("Phase 1 (base)", date(2027, 4, 5), date(2027, 4, 30)),
        ("Enrobés", date(2027, 5, 24), date(2027, 6, 4)),
        ("LOT 02 - SERRURERIE", date(2027, 5, 10), date(2027, 6, 18)),
        ("Réception", date(2027, 6, 30), date(2027, 6, 30)),
    ]


@pytest.mark.parametrize("ligne, attendue", [
    ("Lot 2 Façades 01/03/2027 30/04/2027", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("Lot 2 Façades du 1er mars 2027 au 30 avril 2027", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("Lot 2 Façades\t43 j\t01.03.27 - 30.04.27", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("Lot 2 Façades\t2027-03-01 00:00:00\t2027-04-30 00:00:00", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("1.2.3 12 14FD+2 jours Lot 2 Façades 1,5 mois lundi 1 mars 2027 vendredi 30 avril 2027", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("54FD-2 jrs 56 Lot 2 Façades 43 jrs Lun 01/03/27 Ven 30/04/27", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("30FD+1 jr 32 Lot 2 Façades 43 jrs Lun 01/03/27 Ven 30/04/27", ("Lot 2 Façades", date(2027, 3, 1), date(2027, 4, 30))),
    ("Lot 2 Façades 2 mois 01 Juil 27 31 Aoû 27", ("Lot 2 Façades", date(2027, 7, 1), date(2027, 8, 31))),
    ("Lot 2 Façades 2 mois 01 Jul 27 31 déc. 27", ("Lot 2 Façades", date(2027, 7, 1), date(2027, 12, 31))),
])
def test_une_date_s_ecrit_de_plusieurs_facons(ligne, attendue):
    assert [t[:3] for t in taches(ligne)] == [attendue]


@pytest.mark.parametrize("ligne", [
    "Phase 1 Début 02/09 Fin 27/09",                                       # sans l'année
    "Lot 2 Façades 31/02/2027 30/04/2027",                                 # un jour qui n'existe pas
    "Lot 2 Façades 30/04/2027 01/03/2027",                                 # une fin avant le début
    "Lot 2 Façades 01/03/2027 30/04/2087",                                 # soixante ans de travaux : une faute de frappe
    "01/03/2027 30/04/2027",                                               # rien qui dise de quoi
    "Déc 26 Jan 27 Fév 27 Mar 27 Avr 27 Mai 27",                             # celle des mois
    "Semaines 01/03/27 08/03/27 15/03/27 22/03/27 29/03/27 05/04/27",      # la frise du haut
    "Lot 2 Façades 2027-03-01-12 2027-04-30-12",                           # des références
])
def test_ce_qui_n_est_pas_une_tache_ne_donne_pas_de_dates(ligne):
    assert list(taches(ligne)) == []


def test_une_ligne_que_deux_lots_partagent_est_aussi_la_sienne():
    """« LOT 09 / 10 - Neutralisation et consignation », trois semaines avant : l'électricien l'apprenait au chantier."""
    lignes = ["LOT 09 / 10 - Consignation 5 jours 26/04/2027 30/04/2027", "LOT 10 - ELECTRICITE 50 jours 17/05/2027 23/07/2027",
              "Réseaux 25 jours 17/05/2027 18/06/2027", "Lots 9 et 10 : opérations préalables à la réception 5 jours 26/07/2027 30/07/2027",
              "Lots 8, 9 et 10 : nettoyage 5 jours 02/08/2027 06/08/2027"]
    lots = [f"lot{n}" for n in range(1, 11)]
    lu = pour_le_lot([_piece("\n".join(lignes))], "lot10", lots)
    assert (lu["debut"], lu["fin"], lu["semaines"]) == ("2027-04-26", "2027-07-23", 13) and "Consignation" in lu["source"]["excerpt"]
    assert [(p["nom"], p["debut_semaine"], p["duree_semaines"]) for p in lu["phases"]] == [("Consignation", 1, 1), ("Réseaux", 4, 5)]
    assert pour_le_lot([_piece("\n".join(lignes))], "lot9", lots)["du_lot"] is False        # aucune ligne n'est au lot 9 seul
    assert pour_le_lot([_piece("\n".join(lignes[1:]))], "lot10", lots)["debut"] == "2027-05-17"
    deux = "Lots 1 et 2 : installation 5 jours 01/03/2027 05/03/2027\nLot 2 Façades 20 jours 08/03/2027 02/04/2027"
    assert pour_le_lot([_piece(deux)], "lot2", ["lot1", "lot2"])["debut"] == "2027-03-08"      # deux lots en tout : c'est une ligne de tous


def test_les_dates_du_lot_avec_la_ligne_qui_les_dit():
    lu = pour_le_lot([_piece(LOGICIEL)], "lot2", ["lot1", "lot2"])
    assert lu == {"debut": "2027-05-10", "fin": "2027-06-18", "numeros": None, "mois": None, "semaines": 6, "du_lot": True,
                  "phases": [{"nom": "SERRURERIE", "debut_semaine": 1, "duree_semaines": 6}], "taches": [], "source": {
        "document": "Planning.pdf", "page": None, "excerpt": "LOT 02 - SERRURERIE 30 jours Lun 10/05/27 Ven 18/06/27"}}


def test_les_travaux_commencent_apres_la_notification():
    """Vu sur un vrai dossier : la notification, seule sur sa ligne, faisait commencer le chantier deux semaines trop tôt."""
    lu = pour_le_lot([_piece("5 Notification 10 jrs Lun 08/02/27 Ven 19/02/27 4 6 Préparation de chantier 20 jrs Lun 22/02/27 Ven 19/03/27 5 "
                             "7 Notification des ordres de service 1 jr Lun 01/03/27 Lun 01/03/27\n8 Peinture 10 jrs Lun 03/05/27 Ven 14/05/27")], "12")
    assert (lu["debut"], lu["fin"]) == ("2027-02-22", "2027-05-14")


def test_des_cases_qui_se_touchent_et_un_nom_replie_se_lisent():
    """Vu sur un vrai dossier : trois tâches lues sur trente, et la fin des travaux annoncée deux mois trop tôt."""
    assert [(t.nom, t.debut, t.fin) for t in taches(OUVRAGES)] == [
        ("Etudes", date(2026, 6, 29), date(2026, 11, 6)),
        ("Validation", date(2026, 11, 9), date(2026, 11, 13)),
        ("Consultation", date(2026, 11, 16), date(2027, 1, 4)),
        ("Analyse et notification", date(2027, 1, 5), date(2027, 2, 22)),
        ("Préparation de chantier et validation", date(2027, 2, 23), date(2027, 3, 22)),
        ("Dépose faux plafond", date(2027, 4, 1), date(2027, 4, 7)),
        ("Décapage des anciennes conduites", date(2027, 3, 23), date(2027, 3, 30)),
        ("Pose des faux plafonds", date(2027, 6, 15), date(2027, 6, 28)),
    ]


def test_le_chantier_commence_apres_la_consultation():
    lu = pour_le_lot([_piece(OUVRAGES)], "lot4", ["lot1", "lot4"])
    assert (lu["debut"], lu["fin"], lu["semaines"]) == ("2027-02-23", "2027-06-28", 18)
    seule = pour_le_lot([_piece("Consultation 16/11/26 04/01/27\nAnalyse des offres 05/01/27 22/01/27")], "lot4")
    assert (seule["debut"], seule["fin"]) == ("2026-11-16", "2027-01-22")                    # rien d'autre au planning : il se dit tel quel
    assert pour_le_lot([_piece("Travaux 01/03/27 30/04/27\nConsultation des concessionnaires 01/03/27 12/03/27\nPose 15/03/27 30/04/27")], "lot4")["debut"] == "2027-03-01"


def test_les_lignes_qui_nomment_un_ouvrage_du_lot():
    def lignes(nom, texte=OUVRAGES, lot="lot4"):
        return [t["nom"] for t in pour_le_lot([_piece(texte)], lot, ["lot1", "lot4"], nom)["taches"]]
    assert lignes("Menuiserie - Faux plafond") == ["Dépose faux plafond", "Pose des faux plafonds"]
    assert lignes("Ventilation") == lignes("Plafond tendu") == lignes(None) == lignes("Lot 4") == []
    assert lignes("Voirie", LOGICIEL, "lot1") == []                                            # une ligne nomme le lot : ses dates suffisent
    assert lignes("Pose", "\n".join(f"Pose {i} 01/03/27 12/03/27" for i in range(7))) == []     # tout le chantier


CLOISONS = """Ouverture des plis 21/01/27 21/01/27
Phase travaux 11/03/27 14/07/27
Préparation de chantier / Etudes d'execution 11/03/27 07/04/27
Approvisionnement 08/04/27 28/04/27
Approvisionnement peinture 08/04/27 28/04/27
Cloisons doublages peinture 29/04/27 19/05/27
travaux CVC 13/05/27 02/06/27
Peinture des portes 13/05/27 19/05/27
travaux d'ELEC 13/05/27 09/06/27
Essais / mise en service 10/06/27 16/06/27
Levées de réserves 24/06/27 14/07/27"""


def test_les_ouvrages_d_un_lot_dits_en_sigles_et_les_etapes_de_tous():
    """Vu sur un vrai dossier : « 2b CFO-CFA » ne retrouvait pas « travaux d'ELEC », et ses phases, écrites, se ressaisissaient à la main."""
    def lu(nom, texte=CLOISONS):
        lu = pour_le_lot([_piece(texte)], "lot02", ["lot01", "lot02"], nom)
        return [t["nom"] for t in lu["taches"]], [(p["nom"], p["debut_semaine"], p["duree_semaines"]) for p in lu["phases"]]
    avant = [("Préparation de chantier / Etudes d'execution", 1, 5), ("Approvisionnement", 5, 4)]
    apres = [("Essais / mise en service", 14, 2), ("Levées de réserves", 16, 4)]
    cvc, elec = ("travaux CVC", 10, 4), ("travaux d'ELEC", 10, 5)
    assert lu("Lot 02 — Fluide (2a CVC, 2b CFO-CFA)") == (["travaux CVC", "travaux d'ELEC"], [*avant, cvc, elec, *apres])
    assert lu("Lot 02 — Électricité") == lu("Courants forts / courants faibles") == (["travaux d'ELEC"], [*avant, elec, *apres])
    assert lu("Lot 02 — Ascenseur") == lu(None) == ([], [])                                     # aucune ligne à lui : rien à reprendre
    assert lu("Lot 02 — Électricité", CLOISONS + "\n" + "\n".join(f"Essais {i} 10/06/27 16/06/27" for i in range(12)))[1] == []       # tout un ensemble
    assert lu("CVC", "Pose de la ventilation 01/03/27 12/03/27\nChauffage 15/03/27 26/03/27")[0] == ["Pose de la ventilation", "Chauffage"]
    assert lu("Ventilation", "Pose de la ventilation 01/03/27 12/03/27\nChauffage 15/03/27 26/03/27")[0] == ["Pose de la ventilation"]
    assert lu("Désamiantage des gaines CVC", "Pose de la ventilation 01/03/27 12/03/27")[0] == []            # le sigle ne dit pas tout du lot


def test_sans_l_annee_les_phases_se_reprennent_mais_aucune_date_n_est_dite():
    noms = ("Préparation", "Travaux CVC", "Peinture", "Levée des réserves")
    grille = {"semaines": [5, 6, 7, 8], "lundi": None, "taches": [{"nom": nom, "groupe": "", "debut": i, "fin": i} for i, nom in enumerate(noms)]}
    lu = pour_le_lot([_piece("", nom="Dessin.pdf")], "lot02", ["lot01", "lot02"], "CVC", lambda _piece: grille)
    assert (lu["numeros"], lu["debut"], lu["taches"]) == ([5, 8], None, [])
    assert [(p["nom"], p["debut_semaine"]) for p in lu["phases"]] == [("Préparation", 1), ("Travaux CVC", 2), ("Levée des réserves", 4)]


def test_un_lot_sur_plusieurs_lignes_va_de_la_premiere_a_la_derniere():
    texte = "Lot 2 préparation 01/03/27 12/03/27\nLot 1 01/03/27 30/04/27\nLot 2 pose 05/04/27 07/05/27\nLots 1 et 2 réserves 01/06/27 30/06/27"
    lu = pour_le_lot([_piece(texte)], "lot2", ["lot1", "lot2"])
    assert (lu["debut"], lu["fin"], lu["semaines"]) == ("2027-03-01", "2027-05-07", 10)


@pytest.mark.parametrize("lot", ["lot3", None, "all"])
def test_sans_ligne_pour_ce_lot_ce_sont_les_dates_de_tous_les_travaux_et_il_le_dit(lot):
    lu = pour_le_lot([_piece(LOGICIEL)], lot, ["lot1", "lot2", "lot3"])
    assert (lu["debut"], lu["fin"], lu["semaines"], lu["du_lot"]) == ("2027-03-01", "2027-06-30", 18, False)


def test_le_planning_d_un_seul_lot_est_celui_de_ses_travaux():
    texte = "Préparation 01/03/27 12/03/27\nPose 15/03/27 30/04/27"
    assert pour_le_lot([_piece(texte, lots=["2"])], "lot2", ["lot1", "lot2"])["du_lot"] is True
    assert pour_le_lot([_piece(texte, lots=["info"])], "lot2", ["lot1", "lot2"])["du_lot"] is False


def test_sans_lots_au_marche_le_planning_est_celui_de_ses_travaux():
    texte = "Préparation 01/03/27 12/03/27\nPose 15/03/27 30/04/27"
    lu = pour_le_lot([_piece(texte)], None, [], sans_lots=True)
    assert (lu["du_lot"], [p["nom"] for p in lu["phases"]]) == (True, ["Préparation", "Pose"])
    assert pour_le_lot([_piece(texte)], None, [])["du_lot"] is False                                     # lots pas encore cherchés
    assert pour_le_lot([_piece(texte + "\nLot 4 Métallerie 03/05/27 07/05/27")], "lot6", ["lot6"], sans_lots=True)["du_lot"] is False    # d'autres entreprises y sont


def _phases(texte, lot="lot1", lots=("all",)):
    lu = pour_le_lot([_piece(texte, lots=lots)], lot, ["lot1", "lot2"])
    return [(p["nom"], p["debut_semaine"], p["duree_semaines"]) for p in lu["phases"]]


def test_les_phases_du_lot_sont_les_taches_ecrites_sous_sa_ligne():
    """Vu sur un vrai dossier : l'enchaînement des phases, qui se chevauchent, vaut 20 points et se ressaisissait à la main."""
    assert _phases(LOGICIEL) == [("Phase 1 (base)", 1, 4), ("Enrobés", 8, 2)]
    assert _phases(LOGICIEL, "lot2") == [("SERRURERIE", 1, 6)]            # la réception, après ses dates, n'est pas à lui


def test_un_lot_en_plusieurs_lignes_donne_chacune_et_une_semaine_commence_le_lundi():
    texte = ("Lot 1 préparation 04/03/27 12/03/27\nLots 1 et 2 constat 04/03/27 05/03/27\nPiquetage 04/03/27 05/03/27\n"
             "Lot 1 pose 08/03/27 26/03/27\nTerrassements 08/03/27 12/03/27\nRevêtements 15/03/27 26/03/27")
    assert _phases(texte) == [("Préparation", 1, 2), ("Terrassements", 2, 1), ("Revêtements", 3, 2)]


def test_le_planning_d_un_seul_lot_donne_toutes_ses_taches():
    assert _phases("Préparation 01/03/27 12/03/27\nPose 08/03/27 30/04/27", lots=["1"]) == [("Préparation", 1, 2), ("Pose", 2, 8)]
    assert _phases("Préparation 01/03/27 12/03/27\nPose 08/03/27 30/04/27") == []       # l'ensemble des travaux n'est pas ceux du lot


def test_des_phases_que_le_planning_du_memoire_accepte():
    beaucoup = "Lot 1 travaux 01/03/27 31/12/27\n" + "\n".join(f"{'Tâche ' * 50}{i} 01/03/27 12/03/27" for i in range(60))
    phases = pour_le_lot([_piece(beaucoup)], "lot1", ["lot1"])["phases"]
    assert len(phases) == len(PlanningRequest(phases=phases).phases) == 50
    assert _phases("Lot 1 travaux 01/03/27 28/02/33") == []                        # plus de cinq ans : aucun planning ne le dessine


def test_un_planning_dessine_est_dit_sans_date():
    assert pour_le_lot([_piece(DESSINE), _piece("", nom="Scan.pdf")], "lot2") == {
        "debut": None, "fin": None, "numeros": None, "mois": None, "semaines": None, "du_lot": False, "phases": [], "taches": [],
        "source": {"document": "Planning.pdf", "page": None, "excerpt": None}}


def test_celui_qui_nomme_le_lot_passe_avant_ceux_qui_ne_disent_que_l_ensemble():
    ensemble = _piece("Travaux 01/03/27 31/12/27", nom="Général.pdf")
    assert pour_le_lot([_piece(DESSINE, nom="Dessin.pdf"), ensemble, _piece(LOGICIEL)], "lot2")["source"]["document"] == "Planning.pdf"
    assert pour_le_lot([_piece(DESSINE, nom="Dessin.pdf"), ensemble], "lot2")["source"]["document"] == "Général.pdf"


def test_sans_planning_ou_pas_encore_lu_rien_n_est_dit():
    assert pour_le_lot([], "lot2") is None
    assert pour_le_lot([_piece(None), _piece(f"{TEXTE_PROVISOIRE} : texte à venir]")], "lot2") is None


@pytest.mark.parametrize("hostile", [
    "1 " * 200_000, "02/09/24" + " " * 400_000 + "x", ("02/09/24" + " " * 50) * 8_000, "Lun " * 100_000, "Lot 2 01/03/27 30/04/27 " * 20_000,
    "début fin " * 40_000 + "01/03/27 30/04/27", "1.2.3.4 " * 50_000 + "01/03/27 30/04/27", "2027-03-01 00:00 " * 25_000,
    "Lun 01/03/27Ven 02/04/27" * 20_000, "1 a\n" * 100_000 + "01/03/27 30/04/27",
], ids=["chiffres", "blancs", "dates seules", "jours", "tâches", "en-têtes", "numéros", "tableur", "collées", "lignes"])
def test_un_texte_pieges_ne_fige_rien(hostile):
    depart = time.perf_counter()
    pour_le_lot([_piece(hostile)], "lot2")
    assert time.perf_counter() - depart < 5


# ─── La route de l'écran « Rédiger » ─────────────────────────────────────────

def _ao(db, org_id, *pieces, pid="proj-planning"):
    db.add(Project(id=pid, organization_id=org_id, name="École", selected_lot="lot2", selected_lot_name="Serrurerie",
                   lots_detectes=[{"id": "lot1", "nom": "Voirie"}, {"id": "lot2", "nom": "Serrurerie"}]))
    for i, (nom, type_, texte, lots, remplie) in enumerate(pieces):
        db.add(ProjectDocument(id=f"{pid}-{i}", project_id=pid, type=type_, file_name=nom, file_url=f"/uploads/projects/{pid}/{nom}",
                               extracted_text=texte, related_lots=lots, is_user_completed=remplie))
    db.commit()
    return pid


def _lu(client, pid):
    reponse = client.get(f"/api/projects/{pid}/memoire/preflight")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()["planning_acheteur"]


def test_l_ecran_recoit_les_dates_du_lot_ouvert(client, db_session, test_org):
    pid = _ao(db_session, test_org.id, ("RC.pdf", "rc", "Lot 2 du 01/01/27 au 31/12/27", ["all"], False), ("Planning.pdf", "planning", LOGICIEL, ["all"], False))
    assert (_lu(client, pid)["debut"], _lu(client, pid)["fin"]) == ("2027-05-10", "2027-06-18")
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Pose de la serrurerie 01/03/27 12/03/27", ["all"], False), pid="proj-ouvrages")
    assert _lu(client, pid)["taches"] == [{"nom": "Pose de la serrurerie", "debut": "2027-03-01", "fin": "2027-03-12"}]


def test_un_marche_sans_lots_recoit_les_phases_et_des_lots_pas_encore_cherches_non(client, db_session, test_org):
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Pose 01/03/27 12/03/27", ["all"], False))
    projet = db_session.get(Project, pid)
    projet.selected_lot = projet.selected_lot_name = None
    for lots, siens in (([], True), ([{"id": "lot1", "nom": "Voirie"}], True), (None, False), ([{"id": "lot1", "nom": "A"}, {"id": "lot2", "nom": "B"}], False)):
        projet.lots_detectes = lots
        db_session.commit()
        assert (_lu(client, pid)["du_lot"], bool(_lu(client, pid)["phases"])) == (siens, siens)


def test_seuls_les_plannings_de_l_acheteur_pour_ce_lot_comptent(client, db_session, test_org):
    autre = "Lot 2 01/01/28 31/01/28"
    pid = _ao(db_session, test_org.id, ("CCAP.pdf", "ccap", autre, ["all"], False), ("Planning lot 1.pdf", "planning", autre, ["1"], False),
              ("Planning rempli.pdf", "planning", autre, ["all"], True))
    assert _lu(client, pid) is None


def test_le_planning_range_avec_les_etudes_compte_aussi(client, db_session, test_org):
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", LOGICIEL, ["info"], False))
    assert _lu(client, pid)["du_lot"] is True


FIXEES = """0 Extension de la mairie 4 déc. 2026 ! 26/11/2027 !
1 Consultation et remise des offres 11/12/2026 ! 29/01/2027 !
2 LOT 00_DESAMIANTAGE (emprise existante) 5 avril 2027 ! 9 avril 2027 !
3 Restitution du local pour démarrage des travaux
16 avril 2027 16 avril 2027
4 LOT 02_DÉMOLITION / GROS-OEUVRE &
MAÇONNERIE
19 avr. 2027 ! 11 juin 2027 !
5 Travaux de dallage 19 avril 2027 ! 30 avril 2027 !
6 Fondations et superstructure 3 mai 2027 ! 11 juin 2027 !
7 LOT 02_AMÉNAGEMENT INTÉRIEUR 27/09/2027 ! 5 nov. 2027 !
"""


def test_les_dates_fixees_a_la_main_et_le_lot_colle_a_son_nom():
    """Un « ! » suit chaque date (Traits, Titre, Début donné, Fin donnée), et « LOT 00_DESAMIANTAGE » : seule la ligne sans « ! » se lisait."""
    def lu(lot):
        dit = pour_le_lot([_piece(FIXEES)], lot, ("0", "2"))
        return dit["debut"], dit["fin"], dit["du_lot"], [p["nom"] for p in dit["phases"]]

    assert lu("lot0") == ("2027-04-05", "2027-04-09", True, ["DESAMIANTAGE (emprise existante)"])
    assert lu("lot2") == ("2027-04-19", "2027-11-05", True, ["Travaux de dallage", "Fondations et superstructure", "AMÉNAGEMENT INTÉRIEUR"])
