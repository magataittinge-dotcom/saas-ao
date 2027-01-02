"""« Décider » dit vrai : la pénalité du chantier et non celle d'une carte oubliée, le prix tel que le contrat le fixe, le délai du lot ouvert, une
visite notée, une qualification remplaçable, un chiffre d'affaires à déclarer. Textes inventés, de la forme de trois vrais CCAP."""
import re
from types import SimpleNamespace

import pytest

from models.compliance_item import ComplianceItem
from models.project import TYPE_AE, Project, ProjectDocument
from services import penalites, prix_du_marche
from services.critical_fields import accorder_visite, build_critical_fields
from services.exigences_du_lot import part_du_lot
from services.synorix_score import build_score
from services.tresorerie import build_tresorerie
from tests.test_dossier_modifie import _IA as ia_simulee
from tests.test_dossier_modifie import _analyser, _lire, ao, ia  # noqa: F401


def _piece(texte: str, type_: str = "ccap", nom: str | None = None):
    return SimpleNamespace(type=type_, file_name=nom or f"{type_}.pdf", extracted_text=texte)


def _ligne(texte: str, id_: str, infos: dict | None = None, type_: str = "ccap") -> dict | None:
    return next((l for l in build_tresorerie(infos, [_piece(texte, type_)]) if l["id"] == id_), None)


# ── Les pénalités de retard ───────────────────────────────────────────────────────────────────────────────────

AILLEURS = "Les réunions se tiennent sur le site, chaque semaine, en présence de l'encadrement.\n\n" * 4      # l'extrait montré ne va pas jusque-là
DIX_PENALITES = """2.4 Carte professionnelle
En cas d'oubli, le titulaire pourra encourir une pénalité égale à 100 € par jour calendaire et par personne en infraction.

8.2 Assurances
Faute d'attestation d'assurance dans le délai imparti, il encourt une pénalité égale à 1/3 000 du montant hors taxes du marché par jour de retard.

9.1 Pénalités pour retard
Par dérogation à l'article 19.2 du CCAG Travaux, en cas de non-respect d'un délai contractuel global ou partiel, il est appliqué une pénalité
provisoire égale à 1/1 000 du montant initial du marché, par jour de calendrier de retard.

9.2 Documents après exécution
En cas de retard dans la remise des plans et autres documents, une pénalité égale à 300,00 € par jour de retard est appliquée.

9.3 Réunions
Toute absence à une réunion de chantier entraîne une pénalité de 250 euros par jour de retard constaté.
"""


def test_la_penalite_du_chantier_et_non_la_premiere_venue():
    lues = penalites.du_dossier([_piece(DIX_PENALITES)])
    assert lues.retard == "1/1 000 du montant du marché par jour"
    assert "non-respect d'un délai contractuel" in lues.source["excerpt"] or "1/1 000 du montant initial" in lues.source["excerpt"]
    ligne = _ligne(DIX_PENALITES, "penalites")
    assert ligne["valeur"] == "1/1 000 du montant du marché par jour" and "1/1 000" in ligne["source"]["excerpt"]


def test_un_montant_provisoire_par_tache_cede_a_celui_de_l_ouvrage():
    texte = """En cas de retard dans l'exécution de partie d'ouvrage ou de tâches suivant le calendrier détaillé, le titulaire subira, par jour
de retard, une pénalité journalière provisoire de 300€.
En cas de retard dans l'exécution et livraison de l'ouvrage suivant le calendrier détaillé, le titulaire subira, par jour de retard, une
pénalité journalière 1000€ (mille euros)."""
    assert penalites.du_dossier([_piece(texte)]).retard == "1 000 € par jour"


@pytest.mark.parametrize("phrase,lue", [
    ("Pénalité de 500 € HT par jour calendaire de retard.", "500 € HT par jour"),
    ("En cas de retard, il est appliqué une pénalité de 1.500,00 euros par jour.", "1 500 € par jour"),
    ("Les pénalités pour retard dans l'exécution des travaux sont de 1/3000e du montant du marché par jour.", "1/3 000 du montant du marché par jour"),
    ("Pénalité journalière de 0,10 % du montant du marché en cas de dépassement du délai d'exécution.", "0,1 % du montant du marché par jour"),
    ("Le retard dans la remise du dossier des ouvrages exécutés (DOE) est puni d'une pénalité de 300 € par jour.", None),
    ("Pénalité de 250 euros par jour de retard pour le repliement des installations.", None),
    ("Une pénalité de 50 € par jour de retard est due.\n\nTout retard dans l'exécution des travaux vaut 400 € de pénalité par jour.", "400 € par jour"),
    ("Tout retard dans l'exécution des travaux entraîne une pénalité forfaitaire de 500 €.", None),
    ("Pénalité de 150 € par jour pour un véhicule garé sur la voie des pompiers.", None),
    ("L'acheteur verse une avance de 5 000 € dans un délai de 30 jours.", None),
    ("Les pénalités de retard sont celles du CCAG Travaux.", None),
    ("Pour retard dans les travaux, une pénalité de quatre cents (400) euros par jour est due.", "400 € par jour"),
    ("Tout dépassement du délai contractuel d'exécution vaut une pénalité journalière égale à 1/3 \n000 du montant du marché.",
     "1/3 000 du montant du marché par jour"),
    ("Le délai contractuel d'exécution dépassé, le titulaire encourt, par jour de retard, une pénalité fixée à 1,00/500 du montant HT du marché.",
     "1/500 du montant du marché par jour"),
    ("En cas de retard dans l'exécution des travaux, pénalité prévue à l'article 19.2.3 : 1/3 000 du montant de l'ensemble du marché.",
     "1/3 000 du montant du marché par jour"),
])
def test_la_penalite_comme_les_ccap_l_ecrivent(phrase, lue):
    assert penalites.du_dossier([_piece(phrase)]).retard == lue


# Un tableau de pénalités n'a pas de phrases : le montant d'une ligne voisine le motif de la suivante.
TABLEAU = """ARTICLE 9 - PÉNALITÉS
Manquement constaté Montant
Devis remis après la date demandée 40 € HT / heure de retard
Devis qui ne correspond pas aux ouvrages réalisés 210 € HT par constat de manquement
Retard dans l'exécution des travaux commandés, article 4.1 du CCAP {travaux}
Rapport d'entretien remis après sa date 35 € HT /jour ouvré de retard
Absence à une réunion de chantier 90 € par absence
Retard dans la levée des avis du contrôleur technique 160 € par avis et par jour de retard"""


@pytest.mark.parametrize("travaux,lue", [
    ("10% HT du montant de l'OS / jour ouvré de retard", "10 % du montant de la commande par jour"),
    ("320 € par jour calendaire de retard", "320 € par jour"),
    ("par jour calendaire, 1/3 000 du montant de la commande", "1/3 000 du montant de la commande par jour"),
])
def test_dans_un_tableau_chaque_montant_garde_sa_ligne(travaux, lue):
    lues = penalites.du_dossier([_piece(TABLEAU.format(travaux=travaux))])
    assert lues.retard == lue and "l'exécution des travaux commandés" in lues.source["excerpt"]


def test_le_titre_de_l_article_dit_de_quoi_est_la_penalite():
    """« Pénalités pour retard dans l'exécution », puis trois alinéas plus bas le montant ; ailleurs, le même pour le repliement."""
    texte = ("4.1 Pénalités pour retard dans l'exécution\nUne retenue provisoire est opérée quand une entreprise ne suit pas le calendrier.\n\n"
             "Le taux de cette retenue sera de 270 euros par jour calendaire de retard.\n"
             "4.2 Pénalités pour le repliement du chantier\nEn cas de retard, ces opérations sont faites aux frais du titulaire, sans préjudice d'une "
             "pénalité journalière de 180 €.")
    lues = penalites.du_dossier([_piece(texte)])
    assert lues.retard == "270 € par jour" and "cette retenue sera de 270" in lues.source["excerpt"]


def test_la_source_est_celle_de_la_penalite_que_l_analyse_a_lue():
    dite = "1/1000 du montant initial du marché par jour calendaire (pénalité provisoire)"
    ligne = _ligne(DIX_PENALITES, "penalites", {"penalites_retard": dite})
    assert ligne["valeur"] == dite and "1/1 000 du montant initial" in ligne["source"]["excerpt"]
    champ = build_critical_fields({"penalites_retard": dite}, [], [_piece(DIX_PENALITES)])["penalites"]
    assert champ["value"]["retard"] == dite and "1/1 000 du montant initial" in champ["source"]["excerpt"]
    autre = f"Retard dans l'exécution des travaux : pénalité de 200 € par jour.\n\n{AILLEURS}Travaux de nuit, retard d'exécution : pénalité de 450 € par jour."
    lu = penalites.du_dossier([_piece(autre)], "450 €/jour").source["excerpt"]
    assert "450" in lu and "200" not in lu


@pytest.mark.parametrize("phrase,plafond", [
    ("Le montant total des pénalités de retard est plafonné à 10 % du montant du marché.", "10 %"),
    ("Les pénalités ne peuvent excéder 5,00 % du montant du marché.", "5 %"),
    ("Pénalité de 500 € par jour de retard, plafonnée à 7,5 % du montant.", "7,5 %"),
    ("L'avance est plafonnée à 60 % du montant du marché.", None),
    ("La part confiée à d'autres entreprises est limitée à 30 % du montant du marché.", None),
    ("Pénalités de retard : voir le CCAG.\n\nL'avance est limitée à 30 % du montant.", None),
    ("La retenue de garantie, comme les pénalités, est prélevée sur chaque acompte et plafonnée à 5 %.", None),
])
def test_le_plafond_est_celui_des_penalites(phrase, plafond):
    lues = penalites.du_dossier([_piece(phrase)])
    assert (lues.plafond, lues.sans_plafond) == (plafond, False)


@pytest.mark.parametrize("phrase", [
    "Par dérogation à l’article 19.2.2 du CCAG-Travaux, le montant des pénalités de retard\nn'est pas plafonné et peut excéder 10% du montant total du marché.",
    "Par dérogation à l'article 19.2.2 du CCAG, les pénalités ne sont pas plafonnées à 10 % du montant du marché.",
    "Les pénalités de retard sont dues dès le premier euro. Elles s'appliquent quel que soit le montant et ne sont pas plafonnées.",
    "Par dérogation à l'article 19.2.2, aucun montant plafond de pénalité n'est prévu au contrat.",
    "Les pénalités ne font l'objet d'aucun plafonnement.",
    "Le montant des pénalités n'est pas soumis au plafond de 10 % du CCAG.",
    "Les pénalités sont cumulables et non plafonnées.",
    "Le total des pénalités pourra excéder 10 % du montant du marché.",
    "Les pénalités ne sont pas limitées à 10 % du montant du marché.",
])
def test_des_penalites_sans_plafond_ne_se_disent_jamais_plafonnees(phrase):
    lues = penalites.du_dossier([_piece(phrase)])
    assert (lues.plafond, lues.sans_plafond) == (None, True)
    texte = f"Retard dans l'exécution des travaux : pénalité de 100 € par jour calendaire.\n\n{phrase}"
    assert _ligne(texte, "penalites")["valeur"] == "100 € par jour, sans plafond"
    dite = "100 € par jour calendaire de retard, sans plafond ni exonération"
    assert _ligne(texte, "penalites", {"penalites_retard": dite})["valeur"] == dite


@pytest.mark.parametrize("phrase,plafond", [
    ("Les pénalités non libératoires sont plafonnées à 10 % du montant du marché.", "10 %"),
    ("Les pénalités s'appliquent sans pouvoir excéder 5 % du montant du marché.", "5 %"),
    ("Les pénalités pour absence ne sont pas plafonnées. Les pénalités de retard sont plafonnées à 10 % du montant du marché.", "10 %"),
    ("Les pénalités ne se compensent pas. La retenue de garantie n'est pas plafonnée.", None),
    ("Les pénalités de retard sont de 100 € par jour. L'avance peut excéder 30 % du montant.", None),
])
def test_un_non_d_a_cote_ne_leve_pas_le_plafond(phrase, plafond):
    lues = penalites.du_dossier([_piece(phrase)])
    assert (lues.plafond, lues.sans_plafond) == (plafond, False)


@pytest.mark.parametrize("ecrit,lu", [(5.0, "5"), ("2.50", "2,5"), (10, "10"), ("5 à 10", "5 à 10")])
def test_un_pourcentage_s_ecrit_sans_zero_inutile(ecrit, lu):
    assert penalites.pourcentage(ecrit) == lu
    assert _ligne("CCAP", "retenue_garantie", {"retenue_garantie_pct": ecrit})["valeur"] == f"{lu} % de chaque situation"


# ── Le prix ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("clause,valeur", [
    ("Les prix sont Fermes et actualisables, selon le Code de la commande publique.", "Prix fermes et actualisables"),
    ("Type de prix\nForfaitaire\nForme de prix\nPrix actualisable\n\n3.5.2 Révision du prix\nSans objet", "Prix actualisables"),
    ("Les prix sont fermes non révisable ni actualisables.", "Prix fermes"),
    ("Le présent marché est à prix fermes forfaitaires.", "Prix fermes"),
    ("Les prix du marché sont révisables par application de la formule P = P0 (0,15 + 0,85 BT01/BT01o).", "Prix révisables"),
    ("La révision des prix est effectuée par application au prix du marché d'un coefficient Cn.", "Prix révisables"),
    ("Les prix ne sont pas fermes mais révisables.", "Prix révisables"),
    ("Les prix sont fermes la première année, puis révisables.", "Prix fermes la première année, puis révisables"),
    ("Les prix demeurent fermes pendant les\ndouze premiers mois. Les prix sont ensuite révisables.", "Prix fermes la première année, puis révisables"),
    ("Les prix du lot 1 sont fermes. Les prix du lot 2 sont révisables. La première année, un bilan est dressé.", "Prix fermes ou révisables selon le cas"),
    ("Les prix sont : ☐ fermes ☒ révisables.", "Prix révisables"),
    ("Les prix sont : ☐ révisables ☒ fermes ☐ fermes et actualisables.", "Prix fermes"),
    ("Les prix du marché sont : [ ] fermes [x] fermes, actualisables [ ] révisables.", "Prix fermes et actualisables"),
    # une page scannée : Tesseract écrit « [ » pour une case vide, et perd parfois la case cochée ; la suite parle d'autres prix
    ("Les prix du marché sont :\n[ Révisables Fermes actualisables [Fermes non actualisables\nEn complément : par dérogation, ces nouveaux prix sont "
     "fermes. Les autres prix restent révisables selon les modalités du CCAP.", "Prix fermes et actualisables"),
    ("Les prix sont fermes. En l’absence de prix révisable et passé quatre mois, une formule s’applique. Les prix seront alors actualisés.", "Prix fermes et actualisables"),
])
def test_le_prix_tel_que_le_contrat_le_fixe(clause, valeur):
    assert _ligne(clause, "revision_prix")["valeur"] == valeur


@pytest.mark.parametrize("clause,a_demander", [
    ("La mise en œuvre de la révision des prix est à l’initiative du titulaire. Les prix sont révisables.", True),
    ("Les prix sont révisés à la demande écrite du titulaire. Les prix sont révisables.", True),
    ("Les prix sont révisables. Le titulaire adresse sa demande de révision deux mois avant la date anniversaire.", True),
    ("Les prix sont révisables à chaque situation. Le titulaire demande le paiement de ses situations.", False),
    ("Les prix sont fermes. Aucune révision, même à la demande du titulaire.", False),
])
def test_une_revision_a_demander_se_dit(clause, a_demander):
    """Vu sur un vrai accord-cadre de quatre ans : une révision que personne ne demande n'est pas versée."""
    assert ("à vous de la demander" in _ligne(clause, "revision_prix")["explication"]) is a_demander


@pytest.mark.parametrize("texte", [
    "Le calendrier prévisionnel d'exécution visé au CCAP est fourni en annexe.",
    "3.4 Révision des prix\nSans objet.",
    "Cette somme tient compte d'une éventuelle révision ou actualisation des prix prévue dans le contrat de sous-traitance.",
    "Cette somme tient compte de la révision, qui est calculée selon l'index du contrat de sous-traitance.",
    "Le contrat de sous-traitance est conclu à prix révisables.",
    "Le prix de la tranche ferme comprend la préparation du chantier.",
    "En cas de prix révisables, l'index retenu est celui du mois.",
    "Les prix ne peuvent en aucun cas être révisés.",
])
def test_ce_qui_ne_dit_rien_du_prix(texte):
    assert _ligne(texte, "revision_prix") is None


def test_actualisable_se_dit_une_fois_et_jamais_ne_bouge_pas():
    """L'écran disait « aucun ajustement » à un marché que l'acheteur doit actualiser."""
    actualisable = _ligne("Les prix sont fermes et actualisables.\nCn = I (d - 3)/Io", "revision_prix")
    assert "plus de trois mois" in actualisable["explication"] and "aucun ajustement" not in actualisable["explication"]
    assert actualisable["formule"] == "Cn = I (d - 3)/Io"
    assert "aucun ajustement" in _ligne("Les prix sont fermes, non actualisables.", "revision_prix")["explication"]
    ferme = _ligne("Les prix sont fermes.\nP = P0 (1 + x)", "revision_prix")
    assert "aucun ajustement" not in ferme["explication"] and ferme["formule"] is None


# Un tableau de révision dont chaque case va à la ligne : le numéro du lot est loin au-dessus de sa formule.
REVISION_PAR_LOT = (
    "5.3 Révision\nLes prix sont révisables. Ils sont révisés par application de la formule de chacun des lots :\nN° LOT INDEX FORMULE\n"
    "1 DEPOSE –\nCLOISONS\nBT46 Peinture, tenture P = P0 x (0,50 + 0,50 x (BT46n / BT46o))\n"
    "2\nMENUISERIES EXTERIEURES\nET INTERIEURES\nBT43 (30 %)\nBT18 (70 %)\nP = P0 x (0,50 + 0,50 x (30% x (BT43n / BT43o) + 70% x\n(BT18n / BT18o)))\n"
    "03 PLOMBERIE\nBT38 plomberie\n(y compris 12 mois de garantie)\nP = P0 x (0,50 + 0,50 x (BT38n / BT38o))\n5.4 Paiement\nÀ 30 jours.\n")


def test_chaque_lot_a_sa_formule_dans_un_tableau_dont_chaque_case_va_a_la_ligne():
    """Vu sur un vrai CCAP de treize lots : le menuisier lisait la formule du lot 1."""
    def formule(texte, lot):
        return prix_du_marche.du_dossier([_piece(texte)], lot).formule
    assert formule(REVISION_PAR_LOT, "lot2") == "P = P0 x (0,50 + 0,50 x (30% x (BT43n / BT43o) + 70% x (BT18n / BT18o)))"
    assert formule(REVISION_PAR_LOT, "lot1").endswith("BT46o))") and formule(REVISION_PAR_LOT, "lot3").endswith("BT38o))")
    assert formule(REVISION_PAR_LOT, "lot4") is None                                # un lot que le tableau ne dit pas ne reçoit pas celle d'un autre
    assert formule(REVISION_PAR_LOT.replace("des lots", "des prix").replace("LOT", "PRIX"), "lot4").endswith("BT46o))")     # des rangées, mais de quoi ?
    deux = REVISION_PAR_LOT.replace("03 PLOMBERIE", "PLOMBERIE")
    sans_numero = REVISION_PAR_LOT.replace("03 PLOMBERIE", "ETANCHEITE\nBT53\nP = P0 x (0,50 + 0,50 x (BT53n / BT53o))\n03 PLOMBERIE")
    for rompue in (deux, sans_numero):                                             # la suite se rompt : comme avant
        assert formule(rompue, "lot3") == formule(rompue, "lot2")


# La formule n'écrit que « In / Io » ; l'index de chaque lot est dans un tableau, à l'article d'avant.
INDEX_PAR_LOT = (
    "3.4 Variation dans les prix\nLes prix sont révisables.\n3.4.3 Choix des index\nLes index I des travaux faisant l'objet des lots sont :\n"
    "Lot 1 CURAGE – ne fait pas partie de la consultation\nLot 2 GROS OEUVRE BT01 \nLot 3 MENUISERIES -\nAGENCEMENT\nBT18a\n"
    "Lot 4 CVC et électricité 0,5*BT 40 + 0,5\nBT*47\nLot 5 PLOMBERIE BT 38/40/41\n6\nMenuiseries aluminium\nBT 43\n7 PEINTURE BT46\n"
    "3.4.4 Modalités\nCn = 0,15 + 0,85 (In/Io)\nLes prix du lot 8 sont revus au mois zéro.\n")


@pytest.mark.parametrize("lot, siens", [
    ("lot2", ("BT01",)), ("lot3", ("BT18a",)), ("lot4", ("BT40", "BT47")), ("lot5", ("BT38", "BT40", "BT41")), ("lot6", ("BT43",)), ("lot7", ("BT46",)),
    ("lot1", ()), ("lot8", ()), ("", ()),
])
def test_l_index_du_lot_se_lit_dans_le_tableau_quand_la_formule_n_en_nomme_aucun(lot, siens):
    """Un vrai cinéma à rénover : « Cn = 0,15 + 0,85 (In/Io) » ne disait pas au peintre que son prix suit le BT46."""
    prix = prix_du_marche.du_dossier([_piece(INDEX_PAR_LOT)], lot)
    assert (prix.formule, prix.index_du_lot) == ("Cn = 0,15 + 0,85 (In/Io)", siens)


def test_l_index_du_lot_ne_se_devine_pas():
    def index(texte, lot="lot2"):
        return prix_du_marche.du_dossier([_piece(texte)], lot).index_du_lot
    assert index(INDEX_PAR_LOT.replace("(In/Io)", "(BTn/BT0)")) == ("BT01",)                          # « BT0 » n'est pas un index
    assert index(INDEX_PAR_LOT.replace("(In/Io)", "(BT50n/BT50o)")) == ()                             # la formule le dit déjà
    assert index(INDEX_PAR_LOT + "Lot 2 GROS OEUVRE BT03\n") == ()                                    # deux rangées qui se contredisent
    assert index("Les prix des lots sont révisables.\nLot 2 GROS OEUVRE BT01\nLot 3 BOIS BT18a\n") == ()    # deux rangées ne font pas un tableau
    assert index(INDEX_PAR_LOT.replace("sont révisables", "sont fermes").replace("Cn = 0,15 + 0,85 (In/Io)", "")) == ()
    assert index(INDEX_PAR_LOT.replace("\n6\n", "\n17\n"), "lot17") == ()                            # un numéro de page seul sur sa ligne


LISTE_PAR_LOT = ("Les prix portés au B.P.U. de l'accord-cadre sont fermes durant la 1ère année d'exécution. Ils seront révisés à la date anniversaire "
                 "par application de la formule suivante :\n          C(n) = In/Io\nLa liste des index utilisés est la suivante :\n   ▪  Lot 1 - Enduits\n\n"
                 "  Code index      Libellé de l'index\nBT01     Tous corps d'état\nBT50     Rénovation des façades\n\n   ▪  Lot 2 - Couvertures\n\n"
                 "  Code index      Libellé de l'index\nBT30     Couverture en zinc\nBT16b    Charpente\n\nLe calcul est fait par l'acheteur.\n"
                 "Les prix du marché subséquent sont révisables.\nP = Po x [(indexM1/indexM0)]\n")


def test_la_liste_des_index_sous_le_nom_de_chaque_lot():
    def lu(texte=LISTE_PAR_LOT, lot="lot1"):
        return prix_du_marche.du_dossier([_piece(texte)], lot)
    assert (lu().formule, lu().index_du_lot) == ("C(n) = In/Io", ("BT01", "BT50"))                     # celle de l'accord-cadre, pas des contrats à venir
    assert lu(lot="lot2").index_du_lot == ("BT30", "BT16b")
    assert lu(lot="lot3").index_du_lot == ()
    assert lu(LISTE_PAR_LOT.replace("Lot 2 - Couvertures", "Lot 1 - Couvertures")).index_du_lot == ()  # une seule liste nommée, deux fois
    dit = next(li for li in build_tresorerie({}, [_piece(LISTE_PAR_LOT)], lot="lot1") if li["id"] == "revision_prix")
    assert dit["valeur"] == "Prix fermes la première année, puis révisables"
    assert dit["explication"].endswith("Votre lot suit les index BT01 et BT50.")


def test_le_lot_lit_l_index_que_suit_son_prix():
    def dit(lot):
        return next(li for li in build_tresorerie({}, [_piece(INDEX_PAR_LOT)], lot=lot) if li["id"] == "revision_prix")["explication"]
    assert dit("lot7").endswith("Votre lot suit l’index BT46.")
    assert dit("lot5").endswith("Votre lot suit les index BT38, BT40 et BT41.")
    assert "Votre lot" not in dit("lot1")


def test_le_ccap_parle_avant_le_reglement():
    pieces = [_piece("Marché à prix fermes forfaitaires.", "rc"), _piece("Les prix sont fermes et actualisables.")]
    prix = prix_du_marche.du_dossier(pieces)
    assert prix.source["document"] == "ccap.pdf" and prix.regimes == {prix_du_marche.FERME, prix_du_marche.ACTUALISABLE}


# ── Le délai d'exécution ──────────────────────────────────────────────────────────────────────────────────────

LOTS = [{"id": "lot1", "nom": "Voirie"}, {"id": "lot2", "nom": "Eaux usées"}]


@pytest.mark.parametrize("lot,part", [
    ("lot1", "8 à 12 semaines"), ("lot2", "3 à 5 semaines, à proposer par le candidat"),
    ("lot3", "lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines, à proposer par le candidat"),
    (None, "lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines, à proposer par le candidat"),
])
def test_le_delai_du_lot_ouvert(lot, part):
    assert part_du_lot("lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines, à proposer par le candidat", lot, LOTS) == part


def test_un_delai_commun_reste_entier():
    for valeur in ("10 mois, dont 1 mois de préparation", "4 mois pour le lot 1, 2 mois pour le lot 2"):
        assert part_du_lot(valeur, "lot1", LOTS) == valeur
    assert part_du_lot("Délai global : 10 mois ; lot 1 : 2 mois ; lot 2 : 3 mois", "lot1", LOTS) == "Délai global : 10 mois ; lot 1 : 2 mois"
    assert part_du_lot("Lot 1 : 4 mois, lot 2 : 2 mois", "lot2", LOTS) == part_du_lot("Lot 2 : 2 mois.", "lot2", LOTS) == "2 mois"


def _source_du_delai(valeur: str, *pieces) -> str:
    return build_critical_fields({"duree_marche": valeur}, [], list(pieces))["delai_execution"]["source"]


def test_la_source_du_delai_est_la_clause_pas_le_sommaire():
    rc = _piece("""5. ARTICLE 4 – DELAI D'EXECUTION : .......................... 6
ARTICLE 4 – DELAI D'EXECUTION :
Le délai proposé doit tenir entre les bornes du tableau.
N° DU LOT DESIGNATION DELAI PLANCHER DELAI PLAFOND
1 Voirie 8 semaines 12 semaines
2 Eaux usées 3 semaines 5 semaines""", "rc")
    lus = "lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines"
    assert "8 semaines 12 semaines" in _source_du_delai(lus, rc)["excerpt"]
    assert "entre 8 et 12 semaines" in _source_du_delai(lus, _piece("Le délai proposé tient entre 8 et 12 semaines.", "rc"))["excerpt"]


def test_douze_mois_de_garantie_ne_sont_pas_le_delai():
    ccap = _piece(f"Le délai de garantie de parfait achèvement est de 12 mois.\n\n{AILLEURS}Le délai d'exécution des travaux est de 12 mois.")
    assert "délai d'exécution des travaux est de 12 mois" in _source_du_delai("12 mois", ccap)["excerpt"]


def test_un_delai_que_la_clause_ecrit_en_lettres():
    sommaire = "Délai d'exécution des travaux 14\nPénalités dues par mois de retard 15\n\n"
    source = _source_du_delai("14 mois", _piece(f"{sommaire}{AILLEURS}Le délai d'exécution est de quatorze mois."))
    assert source["excerpt"].endswith("quatorze mois.")
    assert "Délai d'exécution des travaux 14" in _source_du_delai("14 mois", _piece(sommaire))["excerpt"]      # rien d'autre à montrer
    assert _source_du_delai("14 mois", _piece("Le délai d'exécution figure à l'acte d'engagement.")) is None


def test_la_source_du_delai_n_est_pas_un_seuil_de_l_avance():
    seuil = "Une avance est versée si la durée du marché est supérieure à 3 mois. Il dispose, dans ce délai, de 3 mois à compter de la publication des index. "
    tableau = "Poste Délais\n1 Mission d'accompagnement (dont période de préparation) 3 mois\n2 Réalisation des travaux 6 mois\n"
    dit = "Poste 1 (accompagnement, dont période de préparation) : 3 mois ; poste 2 (travaux) : 6 mois"
    assert "Mission d'accompagnement" in _source_du_delai(dit, _piece(seuil + AILLEURS * 2 + tableau))["excerpt"]
    # « ne saurait dépasser » : la durée de ce marché
    assert "24 semaines" in _source_du_delai("24 semaines", _piece("Le délai des travaux ne saurait dépasser 24 semaines."))["excerpt"]
    ae = _piece("Je m'engage à exécuter les travaux dans un délai de 14 mois.", TYPE_AE, "AE.pdf")
    assert _source_du_delai("14 mois", _piece("Le délai d'exécution figure à l'acte d'engagement."), ae)["document"] == "AE.pdf"


def test_le_delai_pour_affermir_une_tranche_n_est_pas_celui_des_travaux():
    ccap = _piece("Tranche | Lots | Intitulé | Délai d'affermissement\nTranche optionnelle 2 | Lots 4 et 5 | Ravalement complet de la façade Est | 18 mois")
    rc = _piece("Durée / Délai\nd’exécution\n18 mois pour l’ensemble des marchés", "rc", "Règlement.pdf")
    assert _source_du_delai("18 mois", ccap, rc)["document"] == "Règlement.pdf" == _source_du_delai("18 mois pour l'ensemble des marchés", ccap, rc)["document"]
    assert "18 mois" in _source_du_delai("tranche optionnelle 2 : 18 mois", ccap)["excerpt"]


def test_la_source_du_delai_dit_la_valeur_mot_pour_mot():
    ccap = _piece("Le délai de levée des réserves est de 18 mois au plus.\n\n" + AILLEURS)
    rc = _piece("Durée d'exécution : 18 mois pour\nl’ensemble des marchés.", "rc", "Règlement.pdf")
    assert _source_du_delai("18 mois pour l'ensemble des marchés", ccap, rc)["document"] == "Règlement.pdf"


def test_une_clause_qui_donne_un_autre_delai_n_est_pas_la_source():
    ccap = _piece("Compte tenu du délai d'exécution des travaux supérieur à trois (3) mois, les prix sont fermes et actualisables.")
    propose = "à proposer par le candidat : 6 jours calendaires au plus pour les granulats, 15 jours au plus pour les bordures"
    assert _source_du_delai(propose, ccap) is None
    ae = _piece("Il ne peut toutefois dépasser le délai plafond de six (6) jours pour les granulats et quinze (15) jours pour les bordures.", TYPE_AE, "AE.odt")
    rc = _piece("Passé ce délai, il n'y sera pas répondu. Les réponses seront envoyées au plus tard six (6) jours avant la date limite de dépôt des offres.", "rc")
    source = _source_du_delai(propose, ccap, rc, ae)
    assert source["document"] == "AE.odt" and "six (6) jours" in source["excerpt"]


def test_l_avance_due_au_dela_de_deux_mois_ne_dit_pas_le_delai():
    avance = "L'avance est due lorsque le délai d'exécution excède deux mois."
    dit = "treize (13) mois, comprenant une période de préparation d'un (1) mois"
    assert _source_du_delai(dit, _piece(avance)) is None
    ccap = _piece(f"{avance}\n\n{AILLEURS}Le délai global d'exécution de l'opération est fixé à : 13 mois, période de préparation comprise.")
    assert "fixé à : 13 mois" in _source_du_delai(dit, ccap)["excerpt"]
    rc = _piece(f"{avance}\n\n{AILLEURS}Le délai global d'exécution de l'opération est fixé à treize\n(13) mois.", "rc")
    assert "(13) mois" in _source_du_delai(dit, rc)["excerpt"]
    assert _source_du_delai("deux mois, préparation comprise", _piece("Le délai d'exécution est de deux mois."))["excerpt"].endswith("deux mois.")
    assert _source_du_delai("vingt-et-un jours", _piece("Le délai d'exécution est de 21 jours."))["excerpt"].endswith("21 jours.")
    assert _source_du_delai("2 semaines", _piece("Le délai d'exécution est réduit d'une semaine.")) is None


# ── La visite ─────────────────────────────────────────────────────────────────────────────────────────────────

NOTEE = [{"nom": "Prix", "poids": 45}, {"nom": "Valeur technique", "poids": 45, "sous_criteres": [{"nom": "Visite sur site", "poids": 4}]}]


@pytest.mark.parametrize("texte,criteres,attendue", [
    ("La visite du site est conseillée.", NOTEE, {"statut": "facultative", "date": None, "conseillee": True, "notee": True}),
    ("La visite du site est conseillée.", [{"nom": "Prix", "poids": 100}], {"statut": "facultative", "date": None, "conseillee": True}),
    ("Remise des offres par voie électronique.", NOTEE, {"statut": "facultative", "date": None, "notee": True}),
    ("La visite du site est obligatoire.", NOTEE, {"statut": "obligatoire", "date": None}),
])
def test_une_visite_notee_se_dit_notee(texte, criteres, attendue):
    assert build_critical_fields({}, criteres, [_piece(texte, "rc")])["visite_site"]["value"] == attendue


def test_une_seule_verite_sur_la_visite():
    """L'IA l'a lue facultative, le règlement l'écrit obligatoire : les faits gardés du marché suivent le règlement."""
    rc = [_piece("Une visite du site est obligatoire avant la remise des offres.", "rc")]
    infos = accorder_visite({"visite_site": {"obligatoire": False, "details": "Visite possible", "date": None}, "objet": "Voirie"}, rc)
    assert infos == {"visite_site": {"obligatoire": True, "details": "Visite possible", "date": None}, "objet": "Voirie"}
    assert accorder_visite({}, rc)["visite_site"]["obligatoire"] is True
    for infos, pieces in (({"visite_site": {"obligatoire": False, "details": "conseillée", "date": None}}, [_piece("La visite est conseillée.", "rc")]), ({}, [])):
        assert accorder_visite(infos, pieces) is infos


def test_l_analyse_garde_la_visite_que_le_reglement_ecrit(client, ao, monkeypatch):  # noqa: F811
    lire, vue = ia_simulee._run_pass_chunked, {"visite_site": {"obligatoire": False, "details": "Visite possible", "date": None}}
    monkeypatch.setattr(ia_simulee, "_run_pass_chunked", lambda *a, **k: lire(*a, **k) | {"infos_marche": vue})
    ao.query(ProjectDocument).filter_by(file_name="RC.pdf").one().extracted_text += "\nUne visite du site est obligatoire avant la remise des offres."
    ao.commit()
    _analyser(client, "lot1")
    assert _lire(client)["infos_marche"]["visite_site"]["obligatoire"] is True


# ── Le chiffre d'affaires et les qualifications ───────────────────────────────────────────────────────────────

def _exigence(texte: str, si: str | None = None):
    return SimpleNamespace(exigence_text=texte, source_document="RC.pdf", source_page=4, source_excerpt=f"passage de : {texte}",
                           piece={"type": "qualification", "si": si})


def _point(id_: str, *exigences, coffre=("kbis",), ca=None, declares=None) -> dict:
    score = build_score(memoire_config=SimpleNamespace(chiffre_affaires=ca), declares=declares,
                        vault_docs=[SimpleNamespace(id=t, type=t.split()[0], file_name=t, status="valid", expiry_date=None) for t in coffre],
                        compliance_items=list(exigences), criteres_jugement=None, critical_fields={}, infos_marche={})
    return next(c for c in score["composantes"] if c["id"] == id_)


@pytest.mark.parametrize("texte", [
    "Déclarer le chiffre d’affaires global des trois derniers exercices.",
    "Indiquer les chiffres d'affaires sur au moins trois exercices.",
])
def test_un_chiffre_d_affaires_a_declarer_n_est_pas_un_minimum(texte):
    point = _point("ca", _exigence(texte))
    assert (point["statut"], point["profil"]) == ("ok", False)
    assert "sans fixer de minimum" in point["explication"] and point["source"]["excerpt"].startswith("passage de")


@pytest.mark.parametrize("texte", [
    "Le chiffre d’affaires annuel minimum est de 600 000 €.", "Justifier d'un chiffre d'affaires supérieur à celui du lot.",
    "Chiffre d'affaires de 600 000 euros sur l'exercice.",
])
def test_un_minimum_se_compare_meme_apres_une_declaration(texte):
    point = _point("ca", _exigence("Déclarer le chiffre d'affaires des trois derniers exercices."), _exigence(texte), ca=[{"annee": "2025", "montant": "700 000"}])
    assert point["statut"] == ("non_evaluable" if "celui du lot" in texte else "ok") and point["profil"] is ("celui du lot" not in texte)


@pytest.mark.parametrize("texte", [
    "Prendre en charges les frais de voirie et les décharges.", "Lot 1 (Désamiantage) : effectuer la visite.",
    "Prendre connaissance du diagnostic amiante avant travaux.", "Fournir les certificats de qualification professionnelle.",
])
def test_un_mot_qui_ressemble_ne_demande_pas_de_qualification(texte):
    demande = _exigence(texte)
    demande.piece = None
    point = _point("qualifications", demande)
    assert (point["statut"], point["source"]) == ("ok", None) and "Aucune qualification" in point["explication"]


@pytest.mark.parametrize("texte,nom", [
    ("Être titulaire du label RGE.", "RGE"), ("Personnel formé amiante SS4.", "Amiante SS4"), ("Attestation de compétence amiante des opérateurs.", "Amiante SS4"),
    ("Conducteurs d'engins titulaires du CACES R482.", "CACES"), ("Justifier de la qualification Qualibat 2112.", "Qualibat"),
])
def test_une_qualification_exigee_et_pas_encore_au_coffre(texte, nom):
    point = _point("qualifications", _exigence(texte))
    assert (point["statut"], point["profil"]) == ("ko", True) and nom in point["explication"]


@pytest.mark.parametrize("texte,si,nom", [
    ("Justifier de la qualification Qualibat 2112 ou d'au moins trois références analogues.", None, "Qualibat 2112"),
    ("Justifier de la qualification Qualibat 2112 ou équivalente.", None, "Qualibat 2112"),
    ("Prouver la capacité par tout moyen, dont Qualibat.", None, "Qualibat"),
    ("Certificat Qualibat 2112.", "au_choix", "Qualibat 2112"),
    ("Justifier de la qualification Qualibat 5212-5431 ou de références analogues.", None, "Qualibat 5212/5431"),
])
def test_une_qualification_remplacable_n_est_pas_exigee(texte, si, nom):
    point = _point("qualifications", _exigence(texte, si))
    assert point["statut"] == "warning"
    assert point["explication"] == f"Qualification demandée, ou un équivalent (références, autre justificatif) : {nom}. Pas encore dans votre coffre-fort."
    assert _point("qualifications", _exigence(texte, si), coffre=("qualibat 2112 5212 5431.pdf",))["statut"] == "ok"


def test_le_certificat_du_coffre_doit_porter_le_code_demande():
    """Qualibat compte des centaines de qualifications : « Qualibat » au coffre ne dit pas que c'est la 1312."""
    demande = _exigence("Justifier de la qualification Qualibat 1312.")
    point = _point("qualifications", demande, coffre=("qualibat certificat 2026.pdf",))
    assert point["statut"] == "warning" and point["explication"].startswith("Qualification demandée : Qualibat 1312. Vérifiez que le certificat")
    assert _point("qualifications", demande, coffre=("qualibat attestation.pdf",), declares={"qualibat attestation.pdf": "Qualibat 1312 Terrassement"})["statut"] == "ok"


def test_qualifelec_est_une_qualification_exigee():
    """Lot Électricité : l'écran disait « Aucune qualification spécifique exigée »."""
    demande = _exigence("Justifier de la qualification Qualifelec MGTI ET ou de références analogues de moins de 5 ans.")
    assert ": Qualifelec MGTI ET. Pas encore" in _point("qualifications", demande)["explication"]
    assert _point("qualifications", demande, coffre=("autre Qualifelec MGTI-ET.pdf",))["statut"] == "warning"
    assert _point("qualifications", demande, coffre=("autre Qualifelec MGTI ET 2027.pdf",))["statut"] == "ok"
    assert _point("qualifications", _exigence("Certificat Qualifelec exigé."), coffre=("autre x.pdf",), declares={"autre x.pdf": "Qualifelec"})["statut"] == "ok"


def test_les_identifications_fntp_d_un_marche_de_voirie_se_disent():
    """L'écran disait « Aucune qualification spécifique exigée » d'un règlement qui en souhaite treize."""
    demande = _exigence("Qualifications FNTP : 321, 341, 342, 343, 3431, 511, 5142 ou certificats équivalents.")
    assert ": FNTP 321/341/342/343 et 3 autres codes. Pas encore" in _point("qualifications", demande)["explication"]
    deux = _exigence("Joindre la carte FNTP 341 et 5142.")
    assert _point("qualifications", deux, coffre=("autre carte.pdf",), declares={"autre carte.pdf": "FNTP 341, 5142 Voirie"})["statut"] == "ok"
    assert _point("qualifications", deux, coffre=("autre carte FNTP 341.pdf",))["statut"] == "warning"


@pytest.mark.parametrize("nom, dite", [("Certificat Qualipaysage P120", True), ("Certification ISO 14001", True), ("Label Qualit'EnR", True),
                                       ("Certificats de qualification professionnelle", False), ("Qualifications de l'entreprise (BTP)", False)])
def test_un_certificat_que_nomme_une_piece_demandee_se_dit(nom, dite):
    demande = _exigence("Joindre le justificatif demandé.")
    demande.piece = {"type": "qualification", "nom": nom, "quand": "depot", "si": None}
    point = _point("qualifications", demande)
    if dite:
        assert point["statut"] == "ko" and f": {nom}." in point["explication"]
    else:       # l'écran disait « Aucune qualification spécifique exigée », et l'étape Pièces les demandait
        assert (point["statut"], point["source"]["excerpt"]) == ("ok", demande.source_excerpt) and "sans en nommer un en particulier" in point["explication"]
        assert ": Qualibat 2112." in _point("qualifications", demande, _exigence("Justifier de la qualification Qualibat 2112."))["explication"]
        demande.piece["si"] = "sous_traitance"
        assert "Aucune qualification" in _point("qualifications", demande)["explication"]
    assert _point("qualifications", demande, coffre=(f"autre {nom}.pdf",))["statut"] == "ok"


def test_le_chiffre_d_affaires_du_sous_traitant_n_est_pas_celui_de_l_entreprise():
    texte = "Joindre au DC4 le chiffre d'affaires du sous-traitant sur les trois derniers exercices."
    assert _point("ca", _exigence(texte, "sous_traitance"))["source"] is None
    assert _point("ca", _exigence(texte))["source"] is not None


def test_la_plus_stricte_l_emporte_et_donne_la_source():
    point = _point("qualifications", _exigence("Qualibat 2112 ou équivalent."), _exigence("Conducteurs titulaires du CACES."), _exigence("Qualibat 2112 impérative."))
    assert point["statut"] == "ko" and re.search(r": (Qualibat 2112, CACES|CACES, Qualibat 2112)\.", point["explication"])
    assert _point("qualifications", _exigence("Qualibat ou équivalent."), _exigence("Qualibat 2112 impérative."))["source"]["excerpt"].endswith("impérative.")
    melees = _point("qualifications", _exigence("Qualibat 1111 ou équivalent."), _exigence("Qualibat 2112 impérative."), _exigence("Qualibat 3333 ou équivalent."))
    assert melees["explication"] == "Qualification exigée, pas encore dans votre coffre-fort : Qualibat 2112."


def test_une_qualification_imposee_ne_cache_pas_celle_qui_se_remplace():
    """Lot Électricité d'un vrai dossier : l'amiante du CCTP faisait taire la Qualifelec du règlement."""
    amiante, qualifelec = _exigence("Intervenir selon les procédures de la sous-section 4."), _exigence("Justifier de la qualification Qualifelec MGTI ET ou de références.")
    point = _point("qualifications", qualifelec, amiante)
    assert point["statut"] == "ko" and point["source"]["excerpt"].endswith("sous-section 4.")
    assert point["explication"] == ("Qualification exigée, pas encore dans votre coffre-fort : Amiante SS4. Qualification demandée, ou un équivalent (références, "
                                    "autre justificatif) : Qualifelec MGTI ET. Pas encore dans votre coffre-fort.")
    reste = _point("qualifications", qualifelec, amiante, coffre=("amiante_ss4 attestation.pdf",))
    assert reste["statut"] == "warning" and reste["explication"].startswith("Qualification demandée, ou un équivalent")


def test_ce_qu_un_sous_traitant_remettrait_n_est_pas_exige_de_l_entreprise():
    for si in ("sous_traitance", "groupement", "capacites_tiers"):
        assert _point("qualifications", _exigence("Certificat Qualibat du sous-traitant.", si))["statut"] == "ok"
    assert _point("qualifications", _exigence("Certificat Qualibat.", "autre"))["statut"] == "ko"


def test_sans_montant_de_penalite_l_ecran_ne_rassure_pas():
    point = _point("penalites")
    assert (point["statut"], point["source"]) == ("non_evaluable", None) and "CCAG Travaux" in point["explication"]


# ── À travers l'API ───────────────────────────────────────────────────────────────────────────────────────────

def test_a_travers_l_api_le_delai_du_lot_et_la_premiere_exigence(client, db_session, test_org):
    projet = Project(id="p-decider", organization_id=test_org.id, name="Lotissement", selected_lot="lot2", lots_detectes=LOTS,
                     infos_marche={"duree_marche": "lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines"})
    db_session.add_all([projet, ProjectDocument(project_id=projet.id, type="rc", file_url="/uploads/rc.pdf", file_name="RC.pdf",
                                                extracted_text="Le délai d'exécution du lot 2 va de 3 semaines à 5 semaines.")])
    db_session.flush()
    db_session.add(ComplianceItem(project_id=projet.id, lot="_commun", exigence_text="Lot 1 : justifier de la qualification Qualibat 1312."))
    db_session.commit()
    champs = client.get(f"/api/projects/{projet.id}/critical-fields").json()["fields"]
    assert champs["delai_execution"]["value"] == "3 à 5 semaines" and champs["delai_execution"]["source"]["document"] == "RC.pdf"
    points = {c["id"]: c for c in client.get(f"/api/projects/{projet.id}/synorix-score").json()["composantes"]}
    assert points["qualifications"]["statut"] == "ok", "ce que l'acheteur demande au lot 1 ne regarde pas le lot 2"


_PAR_LOT = ("Les prix sont révisables par application des formules suivantes :\nLot(s) Formules\n01 - 913 26 96\nCn = 25.0% + 75.0% (BT18a (n) / BT01 (o))\n"
            "02 - 913 26 97 Cn = 25.0% + 75.0% (BT46 (n) / BT46 (o))\n04 - 913 26 99 Cn = 25.0% + 75.0% (BT01 (n) / BT43 (o))\n")


_A_LA_LIGNE = ("Les prix sont révisés mensuellement par application des formules suivantes :\nLot(s) Formules\n01 Cn = 15.0% + 85.0% [(60.0% TP01 (n) / TP01 (o)) + (30.0%\n"
               "TP09 (n) / TP09 (o)) + (10.0% TP10f (n) / TP10f (o))]\n02 Cn = 15.0% + 85.0% (TP10f (n) / TP10f (o))\nselon les dispositions suivantes :\n")


# Le lot après sa formule, à la ligne quand la case est pleine ; il manque une parenthèse à celle du lot 3.
_LOT_ENSUITE = ("Les prix sont révisables. Les formules de variation utilisées sont :\nFormule de variation Elément du contrat\n"
                "P = Po x [0.15 + 0.85 x (BT52(m) / BT52(o))] Lot n°1 - RAVALEMENT\n\n\nCCAP 7 / 22\nFormule de variation Elément du contrat\n"
                "P = Po x [0.15 + 0.85 x (BT18a(m) / BT18a(o))] Lot n°2 - MENUISERIES INTERIEURES\n"
                "P = Po x [0.15 + 0.85 x (0.55 x (BT38(m) / BT38(o)) + 0.45 x \n(BT41(m) / BT41(o)) ]\nLot n°3 - PLOMBERIE\nP = prix révisé\nPo = prix initial\n")


@pytest.mark.parametrize("texte, lot, formule", [
    (_LOT_ENSUITE, "lot1", "P = Po x [0.15 + 0.85 x (BT52(m) / BT52(o))]"), (_LOT_ENSUITE, "lot2", "P = Po x [0.15 + 0.85 x (BT18a(m) / BT18a(o))]"),
    (_LOT_ENSUITE, "lot3", "P = Po x [0.15 + 0.85 x (0.55 x (BT38(m) / BT38(o)) + 0.45 x (BT41(m) / BT41(o)) ]"), (_LOT_ENSUITE, "lot4", None),
    ("Les prix sont révisables : P = P0 (0,15 + 0,85 BT01/BT01o)\nLe titulaire du lot 3 remet son planning.\nLes prix des options sont révisables :\n"
     "P = P0 (BT02/BT02o)\nLe titulaire du lot 2 remet le sien.", "lot1", "P = P0 (0,15 + 0,85 BT01/BT01o)"),            # une phrase qui parle d'un lot
    (_PAR_LOT, "lot1", "Cn = 25.0% + 75.0% (BT18a (n) / BT01 (o))"), (_PAR_LOT, "lot2", "Cn = 25.0% + 75.0% (BT46 (n) / BT46 (o))"),
    (_PAR_LOT, "lot3", None), (_PAR_LOT, None, None),                         # celle d'un autre lot tromperait
    ("Les prix sont révisables. Lot 1 : P = P0 (0,15 + 0,85 BT01/BT01o)\nLot 2a : P = P0 (0,15 + 0,85 BT38/BT38o)", "lot2a", "P = P0 (0,15 + 0,85 BT38/BT38o)"),
    ("Les prix sont révisés par application des formules suivantes :\nLot(s) Formules Prix concernés\n05 Cn = 15.0% + 85.0% (BT08 (n) / BT08 (o)) Tous\n"
     "08 Cn = 15.0% + 85.0% [(0,50 BT38 (n) / BT38 (o)) + (0,50 BT41 (n) / BT41 (o))] Tous les prix", "lot8",
     "Cn = 15.0% + 85.0% [(0,50 BT38 (n) / BT38 (o)) + (0,50 BT41 (n) / BT41 (o))]"),
    ("Les prix sont révisables : P = P0 (0,15 + 0,85 BT01/BT01o) x K", None, "P = P0 (0,15 + 0,85 BT01/BT01o) x K"),
    (_A_LA_LIGNE, "lot1", "Cn = 15.0% + 85.0% [(60.0% TP01 (n) / TP01 (o)) + (30.0% TP09 (n) / TP09 (o)) + (10.0% TP10f (n) / TP10f (o))]"),
    (_A_LA_LIGNE, "lot2", "Cn = 15.0% + 85.0% (TP10f (n) / TP10f (o))"),
    ("Les prix sont révisables : P = P0 (0,15 + 0,85 BT01/BT01o\nL'index est lu\nau Moniteur\ndu mois\nconsidéré\n(série 2010)).", None,
     "P = P0 (0,15 + 0,85 BT01/BT01o"),                                        # jamais refermée : sa ligne, rien de la suite
    ("Article 12\nLes prix sont révisables par la formule :\nP = P0 (0,15 + 0,85 BT01/BT01o)\n13 pages\nCn = 0,15 + 0,85 (BT01/BT01o)", "lot2",
     "P = P0 (0,15 + 0,85 BT01/BT01o)")])
def test_chaque_lot_a_sa_formule_de_revision(texte, lot, formule):
    ligne = next(l for l in build_tresorerie({}, [_piece(texte, "ccap")], lot) if l["id"] == "revision_prix")
    assert (ligne["valeur"], ligne["formule"]) == ("Prix révisables", formule)
