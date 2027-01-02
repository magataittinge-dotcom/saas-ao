"""Contrôle de forme d'un tableau de prix rempli (DPGF, BPU, DQE) : ni fausse alerte, ni « vérifié » sur un tableau vide.

Les tableaux sont inventés ; leurs colonnes, leurs totaux et leurs habitudes viennent de vrais tableaux publiés par des acheteurs
(titres de chapitre, « Qté ent. », « N° de Prix », TVA et TTC par bâtiment, options après le total, « Inclus » dans la quantité)."""
import io

import pytest

from services.dpgf_checker import check_dpgf
from tests.test_tableurs_lecture import _ods, _xlsx

ENTETE = ["N°", "Désignation des ouvrages", "U", "Qté", "P.U. HT", "Montant HT"]
FACADE = [
    ["Commune de Test"], ["LOT 05 : REVÊTEMENT DE FAÇADE"], [],
    ENTETE,
    ["1", "TRAVAUX PRÉPARATOIRES"],
    ["1.1", "Installation de chantier", "Ft", 1, 2500, 2500],
    ["1.2", "Échafaudage de pied", "m²", 420, 11.5, 4830],
    [None, "Sous-total chapitre 1", None, None, None, 7330],
    ["2", "RAVALEMENT"],
    ["2.1", "Enduits"],
    ["2.1.1", "Enduit monocouche gratté", "m²", 420, 32, 13440],
    ["2.1.2", "Nota : y compris raccords"],
    [None, "Sous-total chapitre 2", None, None, None, 13440],
    [None, "TOTAL HT", None, None, None, 20770],
    [None, "T.V.A. 20 %", None, None, None, 4154],
    [None, "TOTAL T.T.C.", None, None, None, 24924],
]


@pytest.fixture
def controle(tmp_path):
    """Le rapport d'un classeur : {onglet: lignes}, ou les lignes du seul onglet."""
    def verifier(lignes, cache=None):
        chemin = tmp_path / "tableau.xlsx"
        chemin.write_bytes(_xlsx(lignes if isinstance(lignes, dict) else {"Lot 05": lignes}, cache))
        return check_dpgf(chemin)
    return verifier


def _comptes(rapport):
    return rapport["nb_lignes"], rapport["nb_lignes_remplies"], rapport["nb_lignes_vides"]


def _modifie(lignes, numero, *cellules):
    """La ligne `numero` du tableur (à partir de 1), avec d'autres valeurs en fin de ligne."""
    copie = [list(l) for l in lignes]
    ligne = copie[numero - 1]
    ligne[len(ligne) - len(cellules):] = cellules
    return copie


# ─── Un tableau bien rempli ne reçoit aucune remarque ─────────────────────────

def test_une_colonne_ht_entre_deux_cotes_est_une_hauteur(controle):
    """Vu sur un vrai tableau (« ML* | LRG* | LG* | HT* | M2* ») : la hauteur passait pour un montant hors taxes, et le total ne se lisait plus."""
    lignes = [["BATIMENT", "DESIGNATION", "ML*", "LG*", "HT*", "M2*", "UNITE*", "Prix unitaire\nen €uros H.T.", "Montant total\nen €uros H.T."],
              ["A", "Garde-corps", 12, None, None, None, 2, 100, 200], ["A", "Échelle", None, None, 9.5, None, 1, 850, 850],
              ["B", "Bardage", 3, None, 0.8, None, 4, 50, 200], ["Montant total en €uros H.T.", None, None, None, None, None, None, None, 1250]]
    assert (controle(lignes)["total_ht"], controle(lignes)["warnings"]) == (1250, [])
    prix = [["Désignation", "U", "Qté", "PU", "HT"], ["Porte", "U", 2, 100, 200], ["Seuil", "U", 1, 50, 50], ["TOTAL", None, None, None, 250]]
    assert controle(prix)["total_ht"] == 250
    seul = [["Désignation", "Qté", "M2", "HT"], ["Enduit", 1, 40, 200], ["Peinture", 1, 10, 50], ["TOTAL", None, None, 250]]
    assert controle(seul)["total_ht"] == 250                         # aucune autre colonne ne dit un prix : c'en est une


def test_les_codes_d_un_logiciel_de_metre_ne_nomment_ni_ne_numerotent_une_ligne(controle):
    """Vu sur sept vrais tableaux : « 9 », « 9.& », « 9.T » dans une première colonne masquée, l'unité et la quantité une ligne plus bas que
    l'intitulé. Chaque ligne vide se nommait « 9.& », et toutes portaient le numéro 9."""
    lignes = [["NIV", "N°", "Désignation", "U", "Qté", "Prix U", "Total HT"], ["5", "17.1", "Travaux préparatoires"], ["5.T"],
              ["9", "17.1.1", "Installation de chantier"], ["9.T"], ["9.&", None, None, "ENS", 1, 100, 100],
              ["9", "17.1.2", "Formation"], ["9.L", None, "Localisation : ateliers"], ["9.&", None, None, "ENS", 1, None, None],
              ["9", "17.1.3", "DOE"], ["9.&", None, None, "ENS", 1, 50, 50], [None, None, "Total H.T.", None, None, None, 150]]
    rapport = controle(lignes)
    assert rapport["warnings"] == ["1 ligne sans prix : ligne 9 (Formation)"] and _comptes(rapport) == (3, 2, 1)
    del lignes[7]
    assert controle(lignes)["warnings"] == ["1 ligne sans prix : ligne 8 (Formation)"]
    deux = [l[1:] for l in lignes[:7]] + [[None, None, "ENS", 1, 40, 40], [None, None, "U", 2, 30, 60], [None, "Total H.T.", None, None, None, 200]]
    deux[6][0] = None                           # un intitulé sans numéro, deux lignes de quantité sous lui : il n'est pas une ligne oubliée
    assert (controle(deux)["warnings"], _comptes(controle(deux))) == ([], (3, 3, 0))
    assert controle([["N°", "Désignation", "U", "Qté", "Prix U", "Total HT"], ["9.A", "Porte", "u", 1, 10, 10], ["9.B", "Seuil", "u", 1, None, None],
                     [None, "Total H.T.", None, None, None, 10]])["warnings"] == ["1 ligne sans prix : ligne 3 (Seuil)"]


def test_une_phrase_restee_sous_une_case_fusionnee_n_est_pas_une_ligne_a_chiffrer(controle):
    """Vu sur seize vrais tableaux du même économiste : sous la phrase affichée, des bouts de l'ancienne, dont un dans la colonne des unités."""
    consigne = ["L'entrepreneur signale avant la signature du marché toutes les erreurs et omissions qu'il relève dans le quantitatif",
                "sont tenues de vérifier les avant-métrés et d'en apporter les", "éventuelles", "corrections", None, None]
    assert controle([*FACADE, consigne]) == controle(FACADE)
    assert _comptes(controle([*FACADE, [*consigne[:3], 2, None, None]])) == (4, 3, 1)       # une quantité : c'est une ligne
    assert _comptes(controle([*FACADE, ["3.1", *consigne[1:]]])) == (4, 3, 1)               # un numéro aussi


def test_un_tableau_a_chapitres_bien_rempli_ne_recoit_aucune_remarque(controle):
    """Quatre titres et une note passaient pour des « montants vides », et le total TTC pour une somme fausse."""
    rapport = controle(FACADE)
    assert (rapport["valid"], rapport["warnings"]) == (True, [])
    assert _comptes(rapport) == (3, 3, 0)
    assert rapport["total_ht"] == 20770         # le total hors taxes affiché, pas le TTC


def test_un_bordereau_de_prix_en_chiffres_et_en_lettres(controle):
    """La dernière colonne n'est pas un montant : « prix en lettres » donnait « montant vide » à chaque ligne."""
    rapport = controle([
        ["N°", "Désignation", "Unité", "Prix unitaire HT en chiffres", "Prix unitaire HT en toutes lettres"],
        ["1", "TERRASSEMENTS"],
        ["1.1", "Fouille en rigole", "m³", 38.5, "trente-huit euros et cinquante centimes"],
        ["1.2", "Évacuation des terres", "m³", 22, None],
        ["1.3", "Remblai d'apport", "m³", None, "dix-neuf euros"],
    ])
    assert (rapport["valid"], _comptes(rapport), rapport["total_ht"]) == (True, (3, 3, 0), None)


EN_LETTRES = [["101", "Terrassement en déblai", "m3", 12.5, "douze euros cinquante centimes"], ["102", "Remblai en grave", "m3", 9, "neuf euros"],
              ["103", "Grave non traitée", "t", 28, "vingt-huit euros"]]


@pytest.mark.parametrize("entete, a_l_envers", [
    ([["N° prix", "Désignation", "Unité", "Prix unitaire HT en chiffres", "Prix unitaire HT en lettres"]], False),
    ([["N° prix", "Désignation", "Unité", "Prix HT (en toutes lettres)", "Prix HT (en chiffres)"]], True),
    ([["N° prix", "Désignation", "Unité", "Prix unitaire HT", None], [None, None, None, "en chiffres", "en lettres"]], False),
], ids=["chiffres-puis-lettres", "lettres-puis-chiffres", "groupe"])
def test_un_bordereau_rempli_en_chiffres_et_en_lettres_n_est_pas_dit_vide(controle, entete, a_l_envers):
    """Le prix en lettres faisait oublier son chiffre : « Aucun prix dans ce tableau », et la ligne vraiment oubliée n'était pas dite."""
    lignes = [[*l[:3], *(reversed(l[3:]) if a_l_envers else l[3:])] for l in EN_LETTRES]
    rapport = controle(entete + lignes)
    assert (rapport["valid"], rapport["warnings"], _comptes(rapport)) == (True, [], (3, 3, 0))
    lignes[1][3:] = [None, None]
    rapport = controle(entete + lignes)
    assert rapport["warnings"] == [f"1 ligne sans prix : ligne {len(entete) + 2} (Remblai en grave)"]
    assert (rapport["valid"], _comptes(rapport)) == (False, (3, 2, 1))


@pytest.mark.parametrize("prix, remarque", [
    ([None, "neuf euros"], None), ([9, None], None), ([None, "un euro"], None), ([None, "un centime"], None), ([None, "Inclus au prix 101"], None),
    ([0, "zéro euro"], "1 ligne à 0 €"), ([None, "Zéro euro"], "1 ligne à 0 €"), ([None, "zéro euro cinquante"], None),
    ([None, "à compléter"], "1 ligne sans prix"), ([None, "…… euros"], "1 ligne sans prix"),
])
def test_ce_que_vaut_un_prix_en_lettres(controle, prix, remarque):
    entete = ["N° prix", "Désignation", "Unité", "En chiffres", "En lettres"]
    rapport = controle([entete, EN_LETTRES[0], ["102", "Remblai en grave", "m3", *prix], EN_LETTRES[2]])
    assert rapport["warnings"] == ([f"{remarque} : ligne 3 (Remblai en grave)"] if remarque else [])


def test_un_bordereau_rempli_en_lettres_seules_n_est_pas_dit_vide(controle):
    entete = ["N° prix", "Désignation", "Unité", "Prix en chiffres", "Prix en lettres"]
    rapport = controle([entete, *([*l[:3], None, l[4]] for l in EN_LETTRES)])
    assert (rapport["warnings"], _comptes(rapport)) == ([], (3, 3, 0))
    rapport = controle([entete, *EN_LETTRES, [None, "TOTAL HT", None, 49.5, "quarante-neuf euros cinquante"]])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 49.5)          # lu sous les chiffres, même quand les lettres viennent après


def test_un_detail_estimatif_avec_ses_prix_en_lettres(controle):
    """Le montant oublié et le total se vérifient comme sans la colonne en lettres ; « Montant … en chiffres » est un montant."""
    entete = ["N°", "Désignation", "U", "Qté", "Prix unitaire en chiffres", "Prix unitaire en lettres", "Montant HT en chiffres"]
    lignes = [["1", "Déblai", "m3", 10, 12.5, "douze euros cinquante", 125], ["2", "Remblai", "m3", 2, 9, "neuf euros", 18], [None, "TOTAL HT", None, None, None, None, 143]]
    rapport = controle([entete, *lignes])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 143)
    lignes[1][-1], lignes[2][-1] = None, 125
    assert controle([entete, *lignes])["warnings"] == ["1 ligne avec un prix unitaire et sans montant : ligne 3 (Remblai)"]


@pytest.mark.parametrize("montants, remarque", [
    (None, None), ((1250, 180), None), ((1250, None), "1 ligne avec un prix unitaire et sans montant : ligne 3 (Fenêtre)"), ((1250, "inclus"), None),
])
def test_la_pose_incluse_dans_la_fourniture(controle, montants, remarque):
    """« inclus » à côté d'un prix : la ligne est chiffrée, et son montant attendu comme pour une autre."""
    rapport = controle([["N°", "Désignation", "U", "Qté", "Prix unitaire fourniture", "Prix unitaire pose", *(["Montant HT"] if montants else [])],
                        ["1", "Porte", "u", 10, 125, "inclus", *(montants or ())[:1]], ["2", "Fenêtre", "u", 2, 90, "inclus", *(montants or ())[1:]]])
    assert (rapport["warnings"], _comptes(rapport)) == ([remarque] if remarque else [], (2, 2, 0))


def test_le_numero_de_prix_n_est_pas_un_prix(controle):
    bpu = [["N° de Prix", "Désignation des ouvrages", "U", "P.U. H.T."],
           ["1", "Installation et signalisation de chantier", "F", None],
           ["2", "Rabotage-fraisage", "mètre carré", 4.2]]
    dqe = [["Désignation", "N° de prix du BPU", "U", "Quantité", "PU HT", "Total HT"],
           ["Installation et signalisation de chantier", 1, "F", 1, None, None],
           ["Rabotage-fraisage", 2, "m²", 100, 4.2, 420]]
    for tableau in (bpu, dqe):
        rapport = controle(tableau)
        assert _comptes(rapport) == (2, 1, 1)
        assert rapport["warnings"] == ["1 ligne sans prix : ligne 2 (Installation et signalisation de chantier)"]


@pytest.mark.parametrize("entete", [
    # l'en-tête sur deux lignes, cellules fusionnées
    [["N°", "Désignation", "U", "Qté", "Prix HT", None], [None, None, None, None, "Unitaire", "Total"]],
    [["N°", "Désignation", "Quantités", None, "Prix unitaire", "Montant"], [None, None, "U", "Qté"]],
    [[None, None, None, None, "Prix HT (€)", None], ["N°", "Désignation", "U", "Qté", "Unitaire", "Total"]],
    [["N° art.", "DÉSIGNATION", "Unité de mesure", "Quantités établies par l'Entreprise", "PU", "MONTANT TOTAL HT"]],
    [["N° DÉSIGNATION DES OUVRAGES", None, "U", "Q", "P.U.H.T.", "P.T.H.T."]],
    [["DÉCOMPOSITION DU PRIX GLOBAL ET FORFAITAIRE", None, "U", "Nbre", "Prix € HT", "Montant € HT"]],
], ids=["groupe-prix", "groupe-quantites", "groupe-au-dessus", "quantites-entreprise", "lettres-separees", "sans-designation"])
def test_les_en_tetes_des_acheteurs_se_reconnaissent(controle, entete):
    lignes = [["1", "Dépose de la couverture", "m²", 120, 18, 2160], ["2", "Pose de bac acier", "m²", 120, None, None],
              [None, "MONTANT TOTAL H.T.", None, None, None, 2160]]
    if entete[0][0] and entete[0][1] is None:       # le numéro et la désignation partagent la première colonne
        lignes = [[f"{l[0] or ''} {l[1]}".strip(), None, *l[2:]] for l in lignes]
    rapport = controle(entete + lignes)
    assert _comptes(rapport) == (2, 1, 1), rapport
    assert len(rapport["warnings"]) == 1 and f"ligne {len(entete) + 2}" in rapport["warnings"][0]


def test_les_colonnes_de_l_entreprise_et_les_observations(controle):
    """« Qté » de l'acheteur, « Qté ent. » laissée vide, observations en dernière colonne."""
    rapport = controle([
        ["N°", "Désignation", "Réf. et Obs. de l'entreprise", "U", "Qté", "Qté ent.", "P. Unitaire", "Montant HT", "Observations"],
        ["1.2.1", "SÉCURITÉ ET PROTECTION DE LA SANTÉ"],
        ["1.2.1.1", "Plan d'installation de chantier", None, "ft", 1, None, 350, 350, None],
        ["1.2.1.2", "Clôture de chantier", "Heras", "ml", 20, 24, 15, 360, "24 ml relevés sur place"],
        [None, "Sous-Total HT de SÉCURITÉ ET PROTECTION DE LA SANTÉ", None, None, None, None, None, 710],
        [None, "MONTANT HT DU LOT N° 1 - GROS-ŒUVRE", None, None, None, None, None, 710],
    ])
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (2, 2, 0), 710)


def test_les_colonnes_et_les_lignes_de_taxes_restent_hors_du_compte(controle):
    """« Montant HT | Montant TVA | Montant TTC » : un seul total hors taxes. Après la TVA, un « TOTAL » sans autre mot est toutes taxes comprises."""
    rapport = controle([["N°", "Désignation", "U", "Qté", "PU HT", "Montant HT", "Montant TVA", "Montant TTC"],
                        ["1", "Bardage", "m²", 100, 50, 5000, 1000, 6000], ["2", "Constat", "Ft", 1, 450, 450, 90, 540],
                        [None, "TOTAL", None, None, None, 5450, 1090, 6540]])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 5450)
    rapport = controle(FACADE[:-1] + [[None, "TOTAL", None, None, None, 24924]])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 20770)


def test_les_totaux_par_batiment_puis_le_recapitulatif(controle):
    """Chaque bâtiment a son total, sa TVA et son TTC ; le récapitulatif reprend les totaux, puis les additionne."""
    rapport = controle([
        ["§", "DESIGNATION", "U", "Q", "P.U.H.T.", "P.T.H.T."],
        [None, "A/ BATIMENT ANNEXES"],
        [None, "Filtre à tamis", "u", 1, 60, 60], [None, "Robinet de vidange", "u", 2, 20, 40],
        [None, "Sous-total", None, None, None, 100],
        [None, "Montant HT Alimentation AEP :", None, None, None, 100],
        [None, "MONTANT TOTAL HT BATIMENT ANNEXES", None, None, None, 100],
        [None, "T.V.A 20%", None, 0.2, None, 20], [None, "MONTANT TOTAL TTC BATIMENT ANNEXES", None, None, None, 120],
        [None, "B/ CHAPELLES"],
        [None, "Radiateur", "u", 3, 200, 600],
        [None, "MONTANT TOTAL HT TRAVAUX CHAPELLES", None, None, None, 600],
        [None, "T.V.A 20%", None, 0.2, None, 120], [None, "MONTANT TOTAL TTC TRAVAUX CHAPELLES", None, None, None, 720],
        [None, "RÉCAPITULATIF"],
        [None, "MONTANT TOTAL HT BATIMENT ANNEXES", None, None, None, 100],
        [None, "MONTANT TOTAL HT TRAVAUX CHAPELLES", None, None, None, 600],
        [None, "MONTANT TOTAL H.T.", None, None, None, 700],
        [None, "T.V.A. 20%", None, None, None, 140], [None, "MONTANT TOT T.T.C.", None, None, None, 840],
    ])
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (3, 3, 0), 700)


def test_les_options_apres_le_total(controle):
    """L'option a son propre total : ni compté dans celui du marché, ni signalé."""
    rapport = controle(FACADE + [
        [None, "OPTION 1 : DÉPLACEMENT DES DESCENTES"],
        ["3.1", "Dépose et repose des descentes", "ml", 30, 20, 600],
        [None, "SOUS-TOTAL OPTION 1 – HT", None, None, None, 600],
        [None, "TOTAL OPTION 2 – HT", None, None, None, 0],
    ])
    assert (rapport["warnings"], _comptes(rapport)) == ([], (4, 4, 0))


def test_une_option_dans_le_chapitre_reste_hors_du_total(controle):
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Option : bardage laqué", "m²", 100, 8, 800],
                        [None, "TOTAL HT", None, None, None, 5000]])
    assert (rapport["warnings"], _comptes(rapport)) == ([], (2, 2, 0))


def test_les_sous_totaux_en_tete_de_chapitre_et_les_forfaits_sans_unite(controle):
    en_tete = [ENTETE, ["1", "Total TERRASSEMENTS", None, None, None, 500], ["1.1", "Décapage", "m²", 100, 5, 500],
               ["2", "RÉSEAUX", None, None, None, 300], ["2.1", "Drain", "ml", 30, 10, 300], [None, "TOTAL HT", None, None, None, 800]]
    forfait = [ENTETE, ["1", "Installation de chantier", None, None, None, 2500], ["2", "Décapage", "m²", 100, 5, 500],
               [None, "TOTAL HT", None, None, None, 3000]]
    for tableau, total in ((en_tete, 800), (forfait, 3000)):
        rapport = controle(tableau)
        assert (rapport["warnings"], rapport["total_ht"]) == ([], total)


def test_des_prestations_supplementaires_au_total_ecrit_dans_leur_titre(controle):
    """Chaque titre porte le total de ses lignes, dont une « moins-value » : le sous-total des deux est juste."""
    tableau = [ENTETE, ["6", "PSE", None, None, None, None], ["6.1", "PSE 1 - Étanchéité", None, None, None, 1500],
               ["6.1.1", "Membrane", "m²", 100, 20, 2000], ["6.1.2", "Moins-value : drain supprimé", "m³", -10, 50, -500],
               ["6.2", "PSE 2 - Éclairage", None, None, None, 300], ["6.2.1", "Repose des mâts", "u", 3, 100, 300], [None, "Sous-total PSE HT", None, None, None, 1800]]
    assert controle(tableau)["warnings"] == []
    assert controle(_modifie(tableau, 8, 1900))["warnings"] == [
        "Ligne 8 : le total affiché (1\u00a0900,00\u00a0€) n'est pas la somme de ses lignes (1\u00a0800,00\u00a0€)"]


LOT = [ENTETE, ["1", "Déblais", "m³", 100, 20, 2000], ["2", "Enrobés", "T", 10, 300, 3000], [None, "TOTAL HT", None, None, None, 5000]]
TAXES = [[None, "TVA 20 %", None, None, None, 1000], [None, "TOTAL TTC", None, None, None, 6000]]
PSE = [[None, "PSE10-1 enrobés poreux", None, None, None, None], ["10-01.1", "Géogrille", "m²", 50, 10, 500], [None, None, None, "Total PSE10-01", None, 500],
       [None, "PSE10-2 haies", None, None, None, None], ["10-02.1", "Charmille", "m", 20, 30, 600], [None, None, None, "Total PSE10-02", None, 600]]


def test_une_plus_value_de_la_base_n_efface_pas_le_total_quand_les_pse_suivent(controle):
    """« …, plus-value pour travaux en présence d'amiante » est dans la base ; les PSE, sous leur titre, n'y sont pas : ni l'une ni l'autre
    addition (sans aucune option, ou avec toutes) ne tombait sur le total, et aucun total n'était lu."""
    lignes = [*LOT[:3], ["3", "Plus-value amiante", "Ens", 1, 250, 250], ["4", "PRESTATIONS SUPPLÉMENTAIRES ÉVENTUELLES", None, None, None, None],
              [None, "Géogrille", "m²", 50, 10, 500], [None, "TOTAL HT", None, None, None, 5250]]
    rapport = controle(lignes)
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 5250)
    assert rapport["notes"] == ["Le total lu est celui de la base, sans les options ni les prestations supplémentaires"]
    faux = controle([*lignes[:-1], [None, "TOTAL HT", None, None, None, 5100]])
    assert faux["total_ht"] is None and "le total affiché (5\u00a0100,00\u00a0€) n'est pas la somme de ses lignes" in faux["warnings"][0]


def test_les_pse_ecrites_apres_le_total_ne_le_cachent_pas(controle):
    """« PSE10-1 », collé à son numéro : le total de la base se lit, et chacune des prestations a ses lignes à chiffrer."""
    rapport = controle([*LOT, *TAXES, *PSE])
    assert (rapport["warnings"], rapport["total_ht"], rapport["nb_lignes"]) == ([], 5000, 4)
    assert rapport["notes"] == ["Le total lu est celui de la base, sans les options ni les prestations supplémentaires"]
    vide = controle([*LOT, *TAXES, *PSE[:4], ["10-02.1", "Charmille", "m", 20, None, None], PSE[5]])
    assert "1 ligne sans prix : ligne 11 (Charmille)" in vide["warnings"]


def test_un_compte_prorata_avant_la_tva_laisse_le_total_dans_le_doute(controle):
    """5 000 € ou 5 075 € hors taxes ? L'acte d'engagement ne se compare pas à un total choisi à la place de l'entreprise."""
    prorata = [None, "Compte prorata 1,5 %", None, None, None, 75]
    taxes = [[None, "TVA 20 %", None, None, None, 1015], [None, "TOTAL TTC", None, None, None, 6090]]
    for suite in ([], PSE):
        rapport = controle([*LOT, prorata, *taxes, *suite])
        assert (rapport["warnings"], rapport["total_ht"]) == ([], None)
        assert rapport["notes"][-1].startswith("Un montant s'ajoute au total hors taxes avant la TVA")
    rapport = controle([*LOT, [*prorata[:5], 0], *TAXES])
    assert (rapport["total_ht"], rapport["notes"]) == (5000, [])


def test_un_batiment_ou_une_tranche_par_colonne(controle):
    """Chaque colonne de montants a ses totaux ; la dernière donne celui du tableau quand elle additionne les autres."""
    entete = ["N°", "Désignation", "U", "Qté bât. A", "Montant HT bât. A", "Qté bât. B", "Montant HT bât. B", "Montant total HT"]
    lignes = [["1", "Bardage", "m²", 10, 500, None, None, 500], ["2", "Couvertines", "ml", None, None, 4, 100, 100],
              ["3", "Solins", "ml", 5, 60, 5, 60, 120], [None, "TOTAL HT", None, None, 560, None, 160, 720]]
    rapport = controle([entete, *lignes])
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (3, 3, 0), 720)
    tranches = controle([[*entete[:4], "Montant HT tranche ferme", "Qté option", "Montant HT tranche optionnelle"],
                         *([*l[:7]] for l in lignes[:3]), [None, "TOTAL HT", None, None, 660, None, 160]])
    assert tranches["warnings"] == ["Ligne 5 : le total affiché (660,00\u00a0€) n'est pas la somme de ses lignes (560,00\u00a0€)"]
    assert tranches["total_ht"] is None         # deux totaux, aucun qui les réunisse


@pytest.mark.parametrize("general, lu", [(1430.0, 1430.0), (None, None), (1999.0, None)])
def test_le_total_general_de_batiments_qui_ont_chacun_leur_prix_ht(controle, general, lu):
    """« Prix unitaire total », puis « Quantité | Prix HT » par bâtiment : le total du dernier n'est pas celui de l'offre. « TOTAL GENERAL DQE »
    s'écrit sous une colonne d'unités ; absent, ou qui ne tombe pas juste, aucun total ne se dit."""
    entete = ["Désignation de la prestation", "Unité", "Coût fourniture", "Coût main d'œuvre", "Prix unitaire total", "TVA",
              "Unité", "Quantité", "Prix HT", "Unité", "Quantité", "Prix HT", "Quantité", "Quantité", "Prix HT"]
    lignes = [["Enduit", "m²", 20, 30, 50, 0.1, "m²", 10, 500, "m²", 2, 100, "m²", None, 0], ["Peinture", "m²", 5, 15, 20, 0.1, "m²", 4, 80, "m²", 30, 600, "m²", 5, 100],
              ["Lavage", "m²", 1, 4, 5, 0.1, "m²", None, 0, "m²", 10, 50, "m²", None, 0]]
    pied = [[None] * 7 + ["Total HT", 580, None, "Total HT", 750, None, "Total HT", 100], [],
            ["NOTA : les quantités sont indicatives"] + [None] * 6 + ["TOTAL GENERAL DQE" if general else None, None, general]]
    rapport = controle([entete, *lignes, *pied])
    assert (rapport["total_ht"], rapport["nb_lignes"], rapport["nb_lignes_remplies"], rapport["warnings"]) == (lu, 3, 3, [])


def test_une_seule_colonne_de_prix_avec_un_total(controle):
    """« Prix HT » : prix unitaire ou montant de la ligne, rien ne le dit. Le total se lit s'il tombe juste ; sinon, aucune remarque."""
    entete = ["Désignation", "U", "Qté", "Prix HT"]
    juste = controle([entete, ["Bardage", "Ft", 1, 500], ["Solins", "Ft", 1, 100], ["TOTAL HT", None, None, 600]])
    autre = controle([entete, ["Bardage", "m²", 10, 50], ["Solins", "ml", 10, 10], ["TOTAL HT", None, None, 600]])
    assert (juste["warnings"], juste["total_ht"], autre["warnings"], autre["total_ht"]) == ([], 600, [], None)


def test_les_colonnes_numerotees_sous_l_en_tete(controle):
    for reperes in ([1, 2, 3, 4, 5, 6], ["A", "B", "C", "D", "E", "F = D x E"], [None, "(1)", "(2)", "(3)", "(4)", "(5) = (3) x (4)"]):
        rapport = controle([ENTETE, reperes, ["1", "Bardage", "m²", 100, 50, 5000], [None, "TOTAL HT", None, None, None, 5000]])
        assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (1, 1, 0), 5000), reperes


def test_un_titre_qui_porte_une_unite_n_est_pas_a_chiffrer(controle):
    """Certains logiciels écrivent « ens, 1 » sur le titre du chapitre : ses lignes portent les prix."""
    lignes = [["1.2.1", "SÉCURITÉ", "ens", 1, None, None], ["1.2.1.1", "Clôture", "ml", 20, 10, 200], ["1.2.2", "Bungalow", "ens", 1, None, None],
              ["1.2.3", "Panneau", "u", 1, 90, 90]]
    rapport = controle([ENTETE, *lignes])
    assert (rapport["warnings"], _comptes(rapport)) == (["1 ligne sans prix : ligne 4 (Bungalow)"], (3, 2, 1))


@pytest.mark.parametrize("parent, suite, sans_prix", [
    (["2.1", "Cloison 72/48", "m²", 40], [["2.1.1", "Plus-value pour plaques hydrofuges", "m²", 8, 5, 40]], 1),
    (["2.1", "Ascenseur neuf", "u", 1], [["2.1.1", "Cabine"], ["2.1.2", "Essais et vérifications", "IPU"]], 1),
    (["2.1", "Détecteur de mouvement", "Ut", 3], [["2.1.1", "Télécommande", "Ut", 1, 30, 30]], 1),
    (["2.1", "Centrale double flux", "u", 1], [["2.1.1", "Centrale", "ens", 1, 90, 90], ["2.1.2", "Levage", "ens", 1, 10, 10]], 0),
    (["2.1", "Installation", "ens", 1], [["2.1.1", "Bungalow", "u", 1, 90, 90]], 0),
    (["2.1", "Installation", "ens", 1], [["2.1.1", "Bungalow"], ["2.1.2", "Clôture"]], 1),
    (["2.1", "Arbustes", "m²", 130], [["2.1.1", "Cornouiller", "u", 15, 4, 60]], 0)])
def test_un_ouvrage_suivi_de_ses_complements_se_chiffre(controle, parent, suite, sans_prix):
    """Une cloison de 40 m² puis sa plus-value : la cloison oubliée n'était pas dite. Un chapitre, lui, n'a pas de prix à lui."""
    montant = None if parent[1] == "Arbustes" else 0
    rapport = controle([ENTETE, [*parent, None, montant], *suite, ["3", "Panneau", "u", 1, 90, 90]])
    assert _comptes(rapport)[2] == sans_prix, rapport
    assert (parent[1] in " ".join(rapport["warnings"])) is bool(sans_prix)


def test_les_quantites_laissees_a_zero_par_l_acheteur_sont_a_etablir(controle):
    """« 0 » sur toutes les lignes, une colonne « Qté ent. » à côté : chaque entreprise y met ses quantités. Aucune ligne n'était contrôlée."""
    entete = ["N°", "Réf.", "Désignation", "U", "Qté", "Qté ent.", "TVA", "Prix Unitaire", "Montant HT"]
    def lignes(*remplies):
        return [entete, ["01.1", None, "BÂTIMENT A"],
                *([f"01.1.{k}", None, nom, unite, 0, *r] for k, (nom, unite, r) in enumerate(zip(
                    ("Dépose", "Évacuation", "Compte prorata", "Nettoyage", "Restitution des locaux"), ("m²", "m³", "IPU", "ft", "yc"), remplies), 1)),
                [None, None, "MONTANT HT", None, None, None, None, None, sum(r[-1] for r in remplies)]]
    vide = (None, 2, None, 0)
    assert _comptes(controle(lignes(*[vide] * 5))) == (3, 0, 3)
    rapport = controle(lignes((12, 2, 10, 120), vide, vide, (1, 2, 80, 80), vide))
    assert (rapport["warnings"], _comptes(rapport)) == (["1 ligne sans prix : ligne 4 (Évacuation)"], (3, 2, 1))


def test_des_centaines_de_quantites_a_zero_et_une_oubliee_laissent_verifier_chaque_prix(controle):
    """Vu : l'accord-cadre d'une ville, 367 quantités à zéro et un « 2 » oublié. Une seule ligne était vérifiée, son montant passait pour le total de
    l'offre, et un prix unitaire non écrit ne se disait pas."""
    def rapport(zeros, ecrites=1, oubli=None):
        prix = [None if k == oubli else 10.0 + k for k in range(zeros + ecrites)]
        lignes = [[f"A{k}", f"Ouvrage {k}", "u", 2 if k < ecrites else 0, p, (p or 0) * 2 if k < ecrites else 0] for k, p in enumerate(prix)]
        return controle([ENTETE, *lignes, [None, "Montant H.T.", None, None, None, sum(ligne[5] for ligne in lignes)]])

    tout = rapport(60)
    assert (tout["warnings"], _comptes(tout), tout["total_ht"]) == ([], (61, 61, 0), None)
    assert tout["notes"] == [
        "Presque toutes les quantités de ce tableau sont à zéro : Synorix vérifie que chaque prix unitaire est écrit, et n'en retient pas le total"]
    assert rapport(60, oubli=40)["warnings"] == ["1 ligne sans prix : ligne 42 (Ouvrage 40)"]
    assert rapport(60, ecrites=0)["total_ht"] is None and _comptes(rapport(60, ecrites=0)) == (60, 60, 0)
    melange = rapport(60, ecrites=2)                            # trente zéros pour une quantité : ils disent encore « rien à chiffrer »
    assert (_comptes(melange), melange["total_ht"], melange["notes"]) == ((2, 2, 0), 42.0, [])


def test_un_zero_parmi_des_quantites_n_est_pas_a_chiffrer(controle):
    rapport = controle([ENTETE, ["1", "Fouilles", "m³", 12, 10, 120], ["2", "Blindage", "m²", 0, None, 0], ["3", "Remblai", "m³", 0, None, 0]])
    assert (rapport["warnings"], _comptes(rapport)) == ([], (1, 1, 0))


@pytest.mark.parametrize("suite, sans_prix", [(["AR-3a", "- Épaisseur 12 cm", "m²", 42.5], 0), (["AR-3 b", "- Épaisseur 15 cm", "m²", 42.5], 0),
                                              (["AR-4", "Béton désactivé", "m²", 42.5], 1), (["AR-31", "Béton balayé", "m²", 42.5], 1), (["AR-3.L", "Localisation : parvis", None, None], 1)])
def test_une_ligne_detaillee_par_ses_lettres_est_leur_titre(controle, suite, sans_prix):
    """Un vrai bordereau (janvier 2027) : « AR-3 | Béton taloché | m² », puis « AR-3a » à « AR-3d », chacune à son prix."""
    rapport = controle([["N°", "Désignation", "Unité", "Prix unitaire en € HT"], ["AR-1", "Béton balayé", "m²", 38.0],
                        ["AR-3", "Béton taloché, teinté dans la masse", "m²", None], suite])
    assert rapport["nb_lignes_vides"] == sans_prix


@pytest.mark.parametrize("prix, montant", [
    ("inclus", None), (None, "Compris dans 1.1"), ("PM", None), ("sans objet", None), ("Offert", 0),
    ("12,50 €", 12.5), ("1 250,00 € HT", 1250), ("12,50 €/ml", 12.5), (None, 1500), (0, 1500), (-300, -300), ("  38.5 ", None),
])
def test_ce_qui_vaut_un_prix(controle, prix, montant):
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Constat d'huissier", "Ft", 1, prix, montant]])
    assert "sans prix" not in str(rapport["warnings"]) and "0 €" not in str(rapport["warnings"]), rapport["warnings"]
    assert _comptes(rapport) == (2, 2, 0)


@pytest.mark.parametrize("prix", [None, "", "-", "€", " - € ", "…… € HT", "à compléter", "À remplir par l'entreprise", "NC"])
def test_ce_qui_n_en_vaut_pas_un(controle, prix):
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Constat d'huissier", "Ft", 1, prix, None]])
    assert rapport["warnings"] == ["1 ligne sans prix : ligne 3 (Constat d'huissier)"]
    assert (rapport["valid"], _comptes(rapport)) == (False, (2, 1, 1))


@pytest.mark.parametrize("ligne", [
    ["9", "Protection du mobilier", "PM", None, None, None],
    ["9", "Protection du mobilier", "U", "Inclus", None, None],
    ["9", "Ouvrage supprimé", "m²", 0, None, 0],
    ["9", "Hypothèses : terrain de classe 2", None, None, None, None],
    ["9", "TOTAL GÉNÉRAL", None, 3, None, None],
    ["9", "Prix HT", "U", "Qté", "P.U. HT", "Montant HT"],              # l'en-tête répété en haut de page
], ids=["pour-memoire", "quantite-incluse", "quantite-nulle", "note", "total-des-quantites", "en-tete-repete"])
def test_ce_qui_n_est_pas_a_chiffrer(controle, ligne):
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ligne])
    assert (rapport["warnings"], _comptes(rapport)) == ([], (1, 1, 0))


@pytest.mark.parametrize("ouvrage", ["Report d'alarme sur la GTC", "Remise en état des lieux", "Remise des DOE",
                                     "Totalisateur d'heures", "Nettoyage total du bâtiment", "Description des ouvrages existants"])
def test_un_ouvrage_dont_le_nom_ressemble_a_un_total_reste_a_chiffrer(controle, ouvrage):
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", ouvrage, "ens", 1, None, None]])
    assert rapport["warnings"] == [f"1 ligne sans prix : ligne 3 ({ouvrage})"]


def test_un_long_ouvrage_est_cite_sans_couper_un_mot(controle):
    ouvrage = "Fourniture et pose de bordures T2 en béton classe U, avec fondation et solin d'épaulement"
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", ouvrage, "ml", 40, None, None]])
    assert rapport["warnings"] == ["1 ligne sans prix : ligne 3 (Fourniture et pose de bordures T2 en béton classe U, avec…)"]


# ─── Ce qui reste à faire se voit ─────────────────────────────────────────────

def test_une_ligne_est_citee_par_son_ouvrage_pas_par_son_numero(controle):
    """« Désignation » fusionné au-dessus du numéro et de l'ouvrage."""
    rapport = controle([["Désignation", None, None, "Unité", "Quantité", "P.U.", "P. TOTAL"], [None, None, None, None, None, "€ HT", "€ HT"],
                        [None, "2.1", "Base de vie", "ens", 1, 900, 900], [None, "2.2", "Bordures", "ml", 20, None, None]])
    assert "Bordures" in rapport["warnings"][0] and "2.2" not in rapport["warnings"][0]


def test_une_formule_a_zero_ne_vaut_pas_un_prix(controle):
    """La trame de l'acheteur calcule quantité × prix : le prix oublié, le montant vaut 0 et la ligne passait pour remplie."""
    lignes = [ENTETE, ["1", "Bardage", "m²", 100, 50, "=D2*E2"], ["2", "Couvertines", "ml", 40, None, "=D3*E3"],
              [None, "TOTAL HT", None, None, None, "=SUM(F2:F3)"]]
    rapport = controle(lignes, cache={"D2*E2": 5000, "D3*E3": 0, "SUM(F2:F3)": 5000})
    assert rapport["warnings"] == ["1 ligne sans prix : ligne 3 (Couvertines)"]
    assert (rapport["valid"], _comptes(rapport), rapport["total_ht"]) == (False, (2, 1, 1), 5000)


def test_une_trame_dont_les_prix_valent_zero(controle):
    """Certains acheteurs mettent 0 dans la colonne des prix (affiché « - ») : une ligne laissée à 0 € se dit."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Couvertines", "ml", 40, 0, 0], ["3", "Solins", "ml", 12, 0, 0]])
    assert rapport["warnings"] == ["2 lignes à 0 € : ligne 3 (Couvertines), ligne 4 (Solins)"]
    assert (rapport["valid"], _comptes(rapport)) == (False, (3, 1, 2))


def test_la_trame_vierge_redeposee(controle):
    vierge = [[*l[:4], *([None, 0] if len(l) == 6 and l[2] != "U" else l[4:])] for l in FACADE]
    rapport = controle(vierge)
    assert rapport["valid"] is False and _comptes(rapport) == (3, 0, 3)
    assert rapport["warnings"] == ["Aucun prix dans ce tableau : ce fichier est peut-être la trame de l'acheteur, pas votre version remplie"]


def test_une_trame_vierge_sans_unite_se_dit_aussi(controle):
    """Des colonnes d'unité et de quantité laissées à l'entreprise : sans aucun prix, c'est encore la trame."""
    entete = ["DESIGNATION", "QUANTITE", "UNITE", "PU HT", "PRIX TOTAL HT", "OBSERVATIONS"]
    vierge = controle([entete, ["1. Installation de chantier"], ["3. Démolition"], ["Dépose de sols"], ["Montant total HT"]])
    assert (vierge["valid"], _comptes(vierge)) == (False, (0, 0, 0)) and "Aucun prix dans ce tableau" in vierge["warnings"][0]
    remplie = controle([entete, ["1. Installation de chantier", None, None, None, 800], ["3. Démolition"], ["Dépose de sols", None, None, None, 1200],
                        ["Montant total HT", None, None, None, 2000]])
    assert (remplie["valid"], remplie["warnings"], _comptes(remplie), remplie["total_ht"]) == (True, [], (0, 0, 0), 2000)
    assert remplie["notes"][0].endswith("la forme n'est pas vérifiée")


def _tranches(*oubliees, suite=()):
    """Une trame sans unité ni quantité, que l'entreprise remplit : les mêmes lignes dans chaque tranche."""
    lignes, prix = [ENTETE], 0
    for n in range(3):
        lignes.append([None, f"Tranche optionnelle {n}"])
        for k, ouvrage in enumerate(("Études", "Installation de chantier", "DOE", "Dépose des faux plafonds"), 1):
            vide = (n, ouvrage) in oubliees
            prix += 0 if vide else 100
            lignes.append([f"{n}.{k}", ouvrage, *([None] * 4 if vide else ["ens", 1, 100, 100])])
    prix += sum(l[5] for l in suite if len(l) == 6)
    return [*lignes, *suite, [None, "TOTAL HT", None, None, None, prix]]


def test_une_ligne_laissee_vide_se_voit_a_ses_voisines(controle):
    """Vu sur une vraie DPGF (15 000 € de travaux par tranche, ni unité ni quantité) : la ligne oubliée passait pour un titre, et le
    tableau pour « rempli et vérifié »."""
    assert (controle(_tranches())["warnings"], _comptes(controle(_tranches()))) == ([], (12, 12, 0))
    rapport = controle(_tranches((1, "DOE")))
    assert rapport["warnings"] == ["1 ligne sans prix : ligne 10 (DOE)"] and _comptes(rapport) == (12, 11, 1)
    toute = [(2, o) for o in ("Études", "Installation de chantier", "DOE", "Dépose des faux plafonds")]
    assert controle(_tranches(*toute))["warnings"] == ["4 lignes sans prix : lignes 13 à 16 du tableur"]
    sans_numero = [[None, *ligne[1:]] if ligne[1] == "DOE" else [ligne[0] and ligne[0].replace(".", ""), *ligne[1:]] for ligne in _tranches((1, "DOE"))[1:]]
    assert controle([ENTETE, *sans_numero])["warnings"] == ["1 ligne sans prix : ligne 10 (DOE)"]


def test_un_titre_du_meme_nom_qu_un_ouvrage_reste_un_titre(controle):
    ouvrage = ["ens", 1, 100, 100]
    chapitre = [[None, "DOE"], ["4.1", "Plans", *ouvrage], [None, "Nettoyage"], ["4.2", "DOE", *ouvrage]]
    assert controle(_tranches(suite=chapitre))["warnings"] == []                                     # d'autres voisines
    pieces = [r for n in range(3) for r in ([None, "Peinture"], [f"5.{n}", "Peinture", *ouvrage])]
    assert controle([ENTETE, *pieces, [None, "TOTAL HT", None, None, None, 300]])["warnings"] == []     # un titre par ouvrage
    dite = [["6.1", "Installation de chantier"], ["6.2", "DOE", "pour mémoire"]]
    assert controle(_tranches(suite=dite))["warnings"] == ["1 ligne sans prix : ligne 17 (Installation de chantier)"]


def test_un_classeur_jamais_recalcule_ne_dit_que_cela(controle):
    """Ses montants se lisent vides : ni « sans montant », ni « total faux », une seule marche à suivre."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, "=D2*E2"], ["2", "Solins", "ml", 10, 5, "=D3*E3"], [None, "TOTAL HT", None, None, None, 5050]])
    assert len(rapport["warnings"]) == 1 and "valeur enregistrée" in rapport["warnings"][0]
    assert (rapport["valid"], _comptes(rapport), rapport["total_ht"]) == (False, (2, 2, 0), None)


def test_un_ouvrage_chiffre_plus_bas_en_plusieurs_zones_est_un_titre(controle):
    """Un bordereau décrit « Géotextile », puis le chiffre par zone ; le même ouvrage, ailleurs, se chiffre sur sa ligne."""
    decrit = [["Descriptif", "La prestation comprend :"], [None, "La fourniture et la pose."]]
    bordereau = [["N°", "Désignation", "U", "Prix unitaire"], ["1.1", "Géotextile", "m²", 4], *decrit, ["1.2", "Géotextile", "m²", 3], *decrit,
                 ["1.3", "Géotextile"], *decrit, ["1.3.1", "Sous carports", "m²", 4], ["1.3.2", "Hors carports", "m²", 5]]
    assert controle(bordereau)["warnings"] == []
    assert controle(bordereau[:-2])["warnings"] == ["1 ligne sans prix : ligne 8 (Géotextile)"]


def test_des_montants_tapes_en_texte_que_le_total_n_additionne_pas(controle):
    """« 1 250,00 € » tapé comme un texte : le tableur ne l'additionne pas, et le total affiché est trop bas."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Constat", "Ft", 1, None, "1 250,00 €"], [None, "TOTAL HT", None, None, None, 5000]])
    assert rapport["warnings"] == ["Ligne 4 : le total affiché (5\u00a0000,00\u00a0€) n'est pas la somme de ses lignes (6\u00a0250,00\u00a0€)"]


def test_un_total_qui_additionne_des_sous_totaux_faux(controle):
    """La trame de l'acheteur n'additionne que la première ligne de chaque chapitre (« =F5 ») : son total, juste au vu des sous-totaux, laisse
    les trois quarts du prix de côté. Il se dit avec la somme de toutes les lignes, pas avec celle du dernier chapitre."""
    def chapitre(n, sous_total):
        return [[str(n), f"PORTE {n}", None, None, None, None], [f"{n}.1", "Serrure", "U", 1, 100 * n, 100 * n],
                [f"{n}.2", "Vantail", "U", 1, 1000 * n, 1000 * n], [None, "Sous-total HT", None, None, None, sous_total]]
    def dits(*sous_totaux, total=None):
        lignes = [l for n, s in enumerate(sous_totaux, 1) for l in chapitre(n, s)]
        return [w.replace("\u00a0", " ") for w in controle([ENTETE, *lignes, [None, "TOTAL HT", None, None, None, total or sum(sous_totaux)]])["warnings"]]
    assert dits(100, 200, 300)[-1] == "Ligne 14 : le total affiché (600,00 €) n'est pas la somme de ses lignes (6 600,00 €)"
    # un seul chapitre faux : le total ne tombe pas juste non plus, et se dit de même
    assert dits(1100, 200, 3300) == ["Ligne 9 : le total affiché (200,00 €) n'est pas la somme de ses lignes (2 200,00 €)",
                                     "Ligne 14 : le total affiché (4 600,00 €) n'est pas la somme de ses lignes (6 600,00 €)"]
    # tous les chapitres sauf un, au milieu : c'est celui-là qui se nomme
    assert dits(1100, 2200, 3300, total=4400) == ["Ligne 14 : le total affiché (4 400,00 €) n'additionne pas celui de la ligne 9 (2 200,00 €)"]
    # deux chapitres du même montant : rien ne dit lequel
    assert "n'est pas la somme" in dits(1100, 2200, 3300, 2200, total=6600)[-1]
    # il n'additionne que les deux derniers chapitres : la somme de ceux-là
    assert dits(1100, 200, 3300, total=3500)[-1] == "Ligne 14 : le total affiché (3 500,00 €) n'est pas la somme de ses lignes (5 500,00 €)"


def test_au_dela_de_trois_lignes_leurs_numeros(controle):
    """Trois lignes se nomment ; au-delà, leurs numéros, regroupés, pour les retrouver dans le tableur."""
    vides = {2, 3, 4, 7, 9, 10}
    rapport = controle([ENTETE, *([str(n), f"Ouvrage {n}", "U", 1, *((None, None) if n in vides else (10, 10))] for n in range(2, 12))])
    assert rapport["warnings"] == ["6 lignes sans prix : lignes 2 à 4, 7, 9 et 10 du tableur"]


def test_un_prix_unitaire_sans_montant(controle):
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Couvertines", "ml", 40, 25, None],
                        ["3", "Solins", "ml", None, 12, 0], ["4", "Joints", "ml", 10, 3, 30]])
    assert rapport["warnings"] == ["2 lignes avec un prix unitaire et sans montant : ligne 3 (Couvertines), ligne 4 (Solins)"]


def test_une_colonne_de_montants_inutilisee_ne_se_signale_pas(controle):
    """Un bordereau dont les quantités ne sont pas données : les montants calculés valent 0 partout."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", None, 50, 0], ["2", "Couvertines", "ml", None, 25, 0]])
    assert (rapport["warnings"], _comptes(rapport)) == ([], (2, 2, 0))


def test_une_cellule_en_erreur_de_calcul(controle):
    """« inclus » écrit dans le prix unitaire : le montant et le total affichent #VALEUR!, et l'acheteur le verra."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Constat", "Ft", 1, "inclus", "#VALUE!"],
                        [None, "TOTAL HT", None, None, None, "#VALUE!"]])
    assert rapport["warnings"] == ["2 cellules en erreur de calcul : ligne 3 (Constat), ligne 4 (TOTAL HT)"]
    assert (rapport["valid"], rapport["total_ht"]) == (False, None)
    # le total d'une case fusionnée se lit dans sa première colonne : en erreur, il n'est pas « à remplir »
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], ["2", "Constat", "Ft", 1, 20, 20], [None, None, "Total HT", None, "#VALUE!", None]])
    assert rapport["warnings"] == ["1 cellule en erreur de calcul : ligne 4 (total)"]


@pytest.mark.parametrize("numero, affiche, attendu", [
    (14, 21770, "Ligne 14 : le total affiché (21\u00a0770,00\u00a0€) n'est pas la somme de ses lignes (20\u00a0770,00\u00a0€)"),
    (8, 7000, "Ligne 8 : le total affiché (7\u00a0000,00\u00a0€) n'est pas la somme de ses lignes (7\u00a0330,00\u00a0€)"),
    (14, 0, "Ligne 14 : le total affiché (0,00\u00a0€) n'est pas la somme de ses lignes (20\u00a0770,00\u00a0€)"),
], ids=["total", "sous-total", "total-a-zero"])
def test_un_total_qui_n_est_pas_la_somme_de_ses_lignes(controle, numero, affiche, attendu):
    rapport = controle(_modifie(FACADE, numero, affiche))
    assert (rapport["valid"], rapport["warnings"]) == (False, [attendu])


def test_un_arrondi_ou_une_remise_ne_sont_pas_une_erreur(controle):
    assert controle(_modifie(FACADE, 14, 20770.4))["valid"] is True
    avec_remise = FACADE[:14] + [[None, "Remise commerciale", None, None, None, -770], [None, "TOTAL HT APRÈS REMISE", None, None, None, 20000]]
    rapport = controle(avec_remise)
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 20000)


# ─── Plusieurs onglets ────────────────────────────────────────────────────────

def test_un_classeur_de_tous_les_lots_ne_compte_que_les_onglets_remplis(controle):
    vierge = [ENTETE, ["1", "Fouilles", "m³", 30, None, 0], ["2", "Évacuation", "m³", "Inclus", "Inclus", None], [None, "TOTAL HT", None, None, None, 0]]
    rapport = controle({"Page de garde": [["Mairie de Test"]], "Lot 01": vierge, "Lot 05": FACADE, "Lot 06": vierge,
                        "Récapitulatif": [["Lot", "Montant HT"], ["Lot 05", 20770]]})
    assert (rapport["valid"], rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == (True, [], (3, 3, 0), 20770)
    assert rapport["notes"] == ["Onglets sans aucun prix, non comptés : « Lot 01 », « Lot 06 »"]


def test_un_total_laisse_vide_se_dit(controle):
    """La trame de l'acheteur n'a pas de formule : tous les ouvrages sont chiffrés et « TOTAL HT » reste blanc."""
    def sans(*numeros):
        return [[*l[:5], None] if n in numeros else l for n, l in enumerate(FACADE, 1)]
    rapport = controle(sans(8, 13, 14, 15, 16))
    assert (rapport["valid"], rapport["warnings"], rapport["total_ht"]) == (False, ["1 total à remplir : ligne 14 (TOTAL HT)"], None)
    assert controle(sans(8, 13))["warnings"] == controle(sans(15, 16))["warnings"] == []
    assert "à remplir" not in str(controle([[*l[:4], None, None] if len(l) > 3 and l is not ENTETE else l for l in FACADE])["warnings"])     # rien n'est chiffré


def test_le_bordereau_a_cote_du_tableau_ne_s_ajoute_pas_au_total(controle):
    """« DPGF BPU DQE - Lot 6.xlsx » : le bordereau redonne les prix unitaires pour une quantité de 1, avec son total."""
    unites = [ENTETE, ["1", "Pierre de taille", "m3", 1, 900, 900], [None, "TOTAL HT", None, None, None, 900]]
    estimes = [ENTETE, ["1", "Pierre de taille", "m3", 4, 900, 3600], [None, "TOTAL HT", None, None, None, 3600]]
    assert controle({"CDPGF PIERRE": FACADE, "BPU PIERRE": unites, "DQE PIERRE": estimes})["total_ht"] == 20770 + 3600
    assert controle({"BPU": unites})["total_ht"] == 900


def test_deux_onglets_remplis_se_nomment(controle):
    oubli = _modifie(FACADE, 6, None, None)
    rapport = controle({"Bât. A": FACADE, "Bât. B": oubli})
    assert _comptes(rapport) == (6, 5, 1)
    assert rapport["warnings"][0] == "Onglet « Bât. B » : 1 ligne sans prix : ligne 6 (Installation de chantier)"


def test_le_total_de_plusieurs_onglets_n_est_jamais_partiel(controle):
    bordereau = [["N°", "Désignation", "Unité", "Prix unitaire HT"], ["1", "Enduit monocouche", "m²", 32]]
    assert controle({"BPU": bordereau, "DQE": FACADE})["total_ht"] == 20770     # un bordereau de prix unitaires n'a pas de total
    assert controle({"Bât. A": FACADE, "Bât. B": FACADE})["total_ht"] == 41540
    remise_sans_total = FACADE[:14] + [[None, "Remise commerciale", None, None, None, -770]]
    assert controle({"Bât. A": FACADE, "Bât. B": remise_sans_total})["total_ht"] is None


# ─── Ce qui ne se vérifie pas ne se dit pas vérifié ───────────────────────────

def test_sans_unite_ni_quantite_rien_n_est_verifie(controle):
    rapport = controle([["Désignation", "Prix HT"], ["Installation de chantier", 2500], ["Démolition", None]])
    assert (rapport["valid"], rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == (True, [], (0, 0, 0), None)
    assert rapport["notes"][0].startswith("Synorix ne reconnaît pas les lignes à chiffrer de ce tableau")


def test_un_pdf_n_est_pas_verifie(tmp_path):
    chemin = tmp_path / "DPGF.pdf"
    chemin.write_bytes(b"%PDF-1.4")
    rapport = check_dpgf(chemin)
    assert (rapport["valid"], _comptes(rapport), rapport["total_ht"]) == (True, (0, 0, 0), None)
    assert "PDF" in rapport["notes"][0]


# ─── Le même contrôle quel que soit le tableur ────────────────────────────────

def test_ods_et_xls_donnent_le_meme_rapport_et_les_memes_lignes(controle, tmp_path):
    import xlwt
    oubli = _modifie(FACADE, 7, None, None)
    attendu = controle(oubli)
    assert "ligne 7 (Échafaudage de pied)" in attendu["warnings"][0]
    ods = tmp_path / "tableau.ods"
    ods.write_bytes(_ods({"Lot 05": oubli}))
    classeur = xlwt.Workbook()
    feuille = classeur.add_sheet("Lot 05")
    for i, ligne in enumerate(oubli):
        for j, valeur in enumerate(ligne):
            if valeur is not None:
                feuille.write(i, j, valeur)
    flux = io.BytesIO()
    classeur.save(flux)
    xls = tmp_path / "tableau.xls"
    xls.write_bytes(flux.getvalue())
    assert check_dpgf(ods) == attendu and check_dpgf(xls) == attendu


def test_une_cellule_en_erreur_dans_un_xls_n_est_pas_un_prix(tmp_path):
    """xlrd rend le code de l'erreur (#VALEUR! : 15), qui se lisait « 15 € »."""
    import xlwt
    classeur = xlwt.Workbook()
    feuille = classeur.add_sheet("Lot")
    for j, titre in enumerate(ENTETE):
        feuille.write(0, j, titre)
    for j, valeur in enumerate(["1", "Bardage", "m²", 100, 50, 5000]):
        feuille.write(1, j, valeur)
    for j, valeur in enumerate(["2", "Constat", "Ft", 1]):
        feuille.write(2, j, valeur)
    feuille.row(2).set_cell_error(5, "#VALUE!")
    chemin = tmp_path / "tableau.xls"
    classeur.save(str(chemin))
    rapport = check_dpgf(chemin)
    assert "1 cellule en erreur de calcul : ligne 3 (Constat)" in rapport["warnings"]


def test_aucun_mot_interdit_dans_les_messages(controle):
    textes = " ".join([*controle(_modifie(FACADE, 6, None, None))["warnings"], *controle([["Prix"]])["notes"]]).lower()
    assert not any(mot in textes for mot in ("manquant", "incomplet", "absent", "!"))


# ─── Ce que de vrais tableaux d'acheteurs, remplis en décembre, ont montré ────

LOGICIEL = [ENTETE, ["1", "DÉPOSE"], ["1.1", "Dépose des luminaires", "ENS", 1, 900, 900], ["1.2", "Repose", "U", 4, 25, 100],
            ["2", "PSE 1 - GARAGE"], ["2.1", "Câblage", "ENS", 1, 300, 300],
            [None, "Total H.T. :", 1000], [None, "Total T.V.A. (20 %) :", 200], [None, "Total T.T.C. :", 1200],
            [None, "RÉCAPITULATIF DES CHAPITRES"], [None, "1 - DÉPOSE", 1000], [None, "2 - PSE 1 - GARAGE", "[Non totalisé] 300.00 €"],
            [None, "H.T.", 300], [None, "Bon pour accord, signature", "Signature et cachet de l'entreprise"]]


def test_des_montants_ecrits_dans_des_cellules_fusionnees(controle):
    """L'unité, la quantité et les prix ne font qu'une cellule sous les totaux : douze lignes de récapitulatif passaient pour « sans prix »."""
    rapport = controle(LOGICIEL)
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (3, 3, 0), 1000)
    assert rapport["notes"] == ["Le total lu est celui de la base, sans les options ni les prestations supplémentaires"]
    assert controle(_modifie(LOGICIEL, 4, None, None))["warnings"] == [
        "1 ligne sans prix : ligne 4 (Repose)", *controle(_modifie(LOGICIEL, 4, 0, 0))["warnings"][1:]]


def test_un_nombre_sous_l_unite_est_un_montant(controle):
    """Un récapitulatif dont le total vient après ses chapitres : rien n'a encore dit où il s'écrit."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], [None, "Chapitre 1", 5000], [None, "TOTAL HT", 5000]])
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (1, 1, 0), 5000)


def test_un_montant_sous_la_quantite_demande_un_total(controle):
    """« Total HT » sous la quantité : lu, et les lignes du même récapitulatif avec lui ; ailleurs, ce nombre reste une quantité sans prix."""
    tableau = [ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], [None, "TOTAL HT", None, 5000], [None, "Dont bardage", None, 5000]]
    rapport = controle(tableau)
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (1, 1, 0), 5000)
    sans_prix = controle([*tableau[:2], ["2", "Couvertines", None, 40], *tableau[2:]])
    assert sans_prix["warnings"][0] == "1 ligne sans prix : ligne 3 (Couvertines)"


def test_ce_qui_n_est_pas_une_unite(controle):
    """« TVA 20 % » et « Récapitulatif », écrits dans la colonne des quantités."""
    rapport = controle([ENTETE, ["1", "Bardage", "m²", 100, 50, 5000], [None, None, None, "Total HT", None, 5000], [None, None, None, "TVA 20 %", None, 1000],
                        [None, None, None, "Récapitulatif"], [None, "Bardage", None, None, None, 5000]])
    assert (rapport["warnings"], _comptes(rapport), rapport["total_ht"]) == ([], (1, 1, 0), 5000)


def test_pu_puis_prix_le_second_est_le_montant(controle):
    entete = ["N°", "Désignation", "U", "Qté", "PU", "Prix"]
    rapport = controle([entete, ["1", "Câble", "ml", 100, 3, 300], ["2", "Boîte", "u", 10, 8, None], [None, "TOTAL HT", None, None, None, 300]])
    assert rapport["warnings"] == ["1 ligne avec un prix unitaire et sans montant : ligne 3 (Boîte)"]
    depenses = controle([[*entete[:5], "DÉPENSES"], ["1", "Câble", "ml", 100, 3, 300], [None, "TOTAL HT", None, None, None, 300]])
    assert (depenses["warnings"], depenses["total_ht"]) == ([], 300)


def test_une_ligne_a_ne_pas_chiffrer_vaut_pour_ses_sous_lignes(controle):
    tableau = [ENTETE, ["1", "Détail du besoin en terre", None, 45, "NE PAS CHIFFRER"], ["1.1", "Fosses", "m³", 30], ["1.2", "Massifs", "m³", 15],
               ["2", "Paillage", "m³", 30]]
    assert controle([*tableau, ["3", "Plantation", "u", 5, 40, 200]])["warnings"] == ["1 ligne sans prix : ligne 5 (Paillage)"]


@pytest.mark.parametrize("designation, attendus", [
    ("Article non défini qui fera l'objet d'un devis", []),
    ("Établissement d'un devis", ["1 ligne sans prix : ligne 3 (Établissement d'un devis)"])])
def test_un_article_du_bordereau_qui_se_chiffre_par_devis(controle, designation, attendus):
    """La dernière ligne d'un bordereau, hors prix unitaires : sans la règle, l'entreprise cherchait quel prix y mettre."""
    entete = ["Code", "Désignation", "Unité", "Prix unitaire HT"]
    assert controle([entete, ["M1", "Reprise d'enduit", "m²", 42], ["M2", designation, "u"], ["M3", "Rebouchage", "u", 18]])["warnings"] == attendus


@pytest.mark.parametrize("vide, suivante", [
    (["3.2.1", "Peinture sur maçonnerie"], [None, "Murs des chambres", "m²", 100, 8, 800]),
    (["5", "Réf. :"], ["6", "Vanne", "u", 1, 90, 90]),
], ids=["titre-de-lignes-sans-numero", "reference-a-completer"])
def test_un_titre_qui_ressemble_a_une_ligne_chiffree(controle, vide, suivante):
    chiffree = [vide[0], vide[1], "u", 2, 50, 100]
    autre = ["9", "Autre", "u", 1, 10, 10]
    rapport = controle([ENTETE, vide, suivante, autre, chiffree, suivante, autre, chiffree, suivante])
    assert (rapport["warnings"], rapport["nb_lignes"]) == ([], 7)


def test_une_formule_de_la_trame_qui_oublie_des_lignes(controle):
    """Le sous-total est juste, le récapitulatif en reprend un autre montant ; une option chiffrée dont le total reste à 0."""
    recap = controle([ENTETE, ["3", "RÉSEAUX"], ["3.1", "Regard", "u", 1, 100, 100], ["3.2", "Caniveau", "ml", 10, 30, 300],
                      [None, "Sous-total RÉSEAUX H.T.", None, None, None, 400], [None, "RÉSEAUX", None, None, None, 300], [None, "TOTAL H.T.", None, None, None, 300]])
    assert recap["warnings"] == ["Ligne 6 : au récapitulatif, « RÉSEAUX » (300,00\u00a0€) n'est pas son sous-total (400,00\u00a0€)"]
    assert recap["notes"] == ["Un total qui ne tombe pas juste vient souvent d'une formule de la trame, qui oublie une ligne : vérifiez les cellules qu'elle additionne"]
    option = [ENTETE, ["1", "Peinture", "m²", 100, 8, 800], [None, "TOTAL HT", None, None, None, 800], ["2", "PRESTATIONS SUPPLÉMENTAIRES"],
              ["2.1", "Escaliers"], ["2.1.1", "Peinture des escaliers", "m²", 50, 8, 400], [None, "Sous-total PSE", None, None, None, 0]]
    assert controle(option)["warnings"] == ["Ligne 7 : le total affiché (0,00\u00a0€) n'est pas la somme de ses lignes (400,00\u00a0€)"]
    assert controle(_modifie(option, 6, 0, 0))["warnings"] == ["1 ligne à 0 € : ligne 6 (Peinture des escaliers)"]


def test_les_lignes_sous_un_titre_d_options(controle):
    """Rien ne dit « option » sur ses lignes : leur titre suffit, jusqu'au chapitre suivant."""
    options = [["2", "TRANCHE OPTIONNELLE - SALLE 2"], ["2.1", "Peinture des murs", "m²", 50, 8, 400], [None, "TOTAL HT", None, None, None, 400]]
    base = [ENTETE, ["1", "Peinture", "m²", 100, 8, 800], [None, "TOTAL HT", None, None, None, 800]]
    apres, avant = controle([*base, *options]), controle([ENTETE, *options, ["3", "Sols"], ["3.1", "Sol souple", "m²", 10, 30, 300], [None, "TOTAL HT", None, None, None, 300]])
    assert (apres["warnings"], apres["total_ht"]) == ([], 800)
    assert (avant["warnings"], avant["total_ht"]) == ([], 300)


def _avec_options(comprises, doe=350):
    """Un forfait sans unité après le sous-total, une tranche optionnelle, des PSE, puis un dernier total qui en comprend une partie."""
    return [ENTETE, ["3", "OUVRAGES"], ["3.1", "Sol souple", "m²", 100, 30, 3000], [None, "Sous total poste OUVRAGES", None, None, None, 3000],
            [None, "DOE", None, None, None, doe], [None, "MONTANT DES TRAVAUX € / HT", None, None, None, 3000 + doe],
            ["4", "TRANCHE OPTIONNELLE - SALLE 2"], ["4.1", "Sol souple", "m²", 10, 30, 300], [None, "MONTANT DES TRAVAUX T.O. € / HT", None, None, None, 300],
            ["5", "PRESTATIONS SUPPLEMENTAIRES EVENTUELLES"], ["5.1", "PSE 1 Protections murales", "m²", 20, 25, 500], [None, "Sous-total : PSE", None, None, None, 500],
            [None, "MONTANT DES TRAVAUX cis PSE € / HT", None, None, None, comprises]]


def test_un_total_qui_comprend_une_partie_des_options(controle):
    """« Travaux, PSE comprises » : la base et ses prestations supplémentaires, sans la tranche optionnelle. Le total lu reste celui de la base."""
    juste = controle(_avec_options(3850))
    assert (juste["warnings"], juste["total_ht"]) == ([], 3350)
    assert "Le total lu est celui de la base, sans les options ni les prestations supplémentaires" in juste["notes"]
    assert controle(_avec_options(4150))["warnings"] == []                   # la tranche optionnelle aussi
    faux = controle(_avec_options(3500))
    assert (len(faux["warnings"]), faux["total_ht"]) == (1, 3350) and faux["warnings"][0].startswith("Ligne 13 : le total affiché (3")
    assert "(800" not in faux["warnings"][0]                                # plus que la base : il la comprend, ce n'est pas le total des seules options


def test_un_ouvrage_supplementaire_n_est_pas_une_option(controle):
    """« Disjoncteur supplémentaire » compte dans la base : avec un chapitre de variantes après elle, le total général n'était plus lu."""
    rapport = controle([ENTETE, ["3", "COURANTS FORTS"], ["3.1", "Tableau", "ens", 1, 1000, 1000], ["3.2", "Disjoncteur supplémentaire", "ens", 1, 200, 200],
                        [None, "TOTAL HT CHAPITRE 3", None, None, None, 1200], ["5", "VARIANTES"], ["5.1", "Luminaire", "U", -4, 50, -200],
                        [None, "TOTAL HT CHAPITRE 5", None, None, None, -200], [None, "RÉCAPITULATION GÉNÉRALE"], ["3", "COURANTS FORTS", None, None, None, 1200],
                        [None, "TOTAL GÉNÉRAL HT", None, None, None, 1200], [None, "TVA 20 %", None, None, None, 240], [None, "TOTAL GÉNÉRAL TTC", None, None, None, 1440]])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 1200)


def test_les_marques_et_references_demandees_se_disent(controle):
    """L'acheteur attend sous chaque appareil sa marque et sa référence. Remplies, à côté ou dans la même cellule, elles ne se disent plus."""
    def tableau(*lignes):
        return controle([ENTETE, ["1", "LUMINAIRES"], ["1.1", "Luminaire type", "U", 4, 50, 200], *lignes, [None, "TOTAL HT", None, None, None, 200]])
    vides = tableau([None, "    - Marque : "], [None, "    - Référence :"])
    assert vides["warnings"] == ["2 marques ou références à remplir : ligne 4 (Marque), ligne 5 (Référence)"]
    assert (vides["total_ht"], _comptes(vides)) == (200, (1, 1, 0))
    for remplies in ([None, "- Marque : Exemple"], [None, "- Marque :", "Exemple"], [None, "Type de pose :"], [None, "Marquage au sol :"]):
        assert tableau(remplies)["warnings"] == []


@pytest.mark.parametrize("titre, dite", [
    ("Marque et référence du produit proposé (à compléter par l'entreprise)", "Marque et référence du produit proposé"),
    ("Marque", "Marque"), ("Référence proposée", "Référence proposée"), ("Provenance, à indiquer par le candidat", "Provenance, à indiquer par le candidat"),
    ("Référence", None), ("Observations", None), ("Prix fournisseur (à compléter par l'entreprise)", None),
])
def test_une_colonne_laissee_a_l_entreprise_et_restee_vide_se_dit(controle, titre, dite):
    """L'acheteur réserve une colonne à la marque : aucune ligne remplie, elle se dit une fois. Un seul article sans marque ne se dit pas."""
    def tableau(*marques):
        lignes = [[f"1.{n}", f"Peinture {n}", "m²", 10, 5, 50, marque] for n, marque in enumerate(marques, 1)]
        return controle([[*ENTETE, titre], ["1", "PEINTURE"], *lignes, [None, "TOTAL HT", None, None, None, 50 * len(lignes)]])
    if "Prix" in titre:         # une colonne de prix a déjà ses remarques, ligne par ligne
        assert "colonne" not in " ".join(tableau(None, None)["warnings"])
        return
    assert tableau(None, "  ")["warnings"] == ([f"1 colonne à remplir par l'entreprise : « {dite} »"] if dite else [])
    assert tableau(None, "Exemple 300")["warnings"] == []


@pytest.mark.parametrize("titre", ["Produits", "Produit HT", "Produits (€)"])
def test_le_montant_titre_produits(controle, titre):
    """« P.U. H.T | Produits » : la quantité multipliée par le prix. À gauche du prix, « Produit » nomme l'article."""
    def rapport(total):
        return controle([["Article", "Désignation", "U", "Quantité", "P.U. H.T", titre], ["1.1", "Peinture", "m²", 10, 5, 50], ["1.2", "Lasure", "m²", 10, 7, 70],
                         [None, "MONTANT HT (sous-total 1 à 2)", None, None, None, total], [None, "TVA 20,00 %", None, None, None, 24]])
    assert (rapport(120)["warnings"], rapport(120)["total_ht"]) == ([], 120)
    assert len(rapport(150)["warnings"]) == 1
    articles = controle([["Désignation", "Produit", "U", "Quantité", "P.U. H.T"], ["Peinture", 101, "m²", 10, 5], ["Lasure", 102, "m²", 10, 7]])
    assert (articles["warnings"], _comptes(articles), articles["total_ht"]) == ([], (2, 2, 0), None)


def test_une_option_chiffree_sur_son_titre_ne_compte_pas_dans_la_base(controle):
    rapport = controle([ENTETE, ["1", "OUVRAGES"], ["1.1", "Sol souple", "m²", 100, 30, 3000], [None, "DOE", None, None, None, 350],
                        ["2", "TRANCHE OPTIONNELLE - SALLE 2", None, None, None, 300], [None, "MONTANT DES TRAVAUX € / HT", None, None, None, 3350]])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 3350)


def test_un_total_compte_plusieurs_fois(controle):
    """« Total chambre × 12 » : les lignes ne s'additionnent pas une à une. Rien n'est dit faux, et la note dit que rien n'est vérifié."""
    rapport = controle([ENTETE, ["1", "Prise", "u", 4, 25, 100], ["2", "Luminaire", "u", 2, 50, 100], [None, "Total chambre", "ens", 12, 200, 2400],
                        [None, "TOTAL HT", None, None, None, 2400]])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], None)
    assert rapport["notes"] == ["« Total chambre » est un total compté plusieurs fois : Synorix n'additionne pas ce tableau, ses totaux ne sont pas vérifiés"]


def test_un_tableau_apres_une_page_de_garde_dans_la_meme_feuille(controle):
    rapport = controle([["COMMUNE DE TEST"], *[[] for _ in range(60)], *FACADE])
    assert (rapport["warnings"], rapport["total_ht"]) == ([], 20770)


# ─── Un tableau dont les totaux s'écrivent sous l'unité et le prix unitaire ────

def _sous_le_prix_unitaire(total_option):
    """La mise en page d'un vrai tableau : la désignation sur deux colonnes, une consigne juste sous l'en-tête, le total général sous « P.U. »."""
    return [["Désignation des ouvrages", None, "U", "Qté", "P.U € H.T", "Montant € H.T"],
            [None, "Nota : les prescriptions décrites au C.C.T.P. sont comprises dans les prix unitaires du présent bordereau ; les quantités sont à vérifier par l'entreprise."],
            ["2.1", "Dépose"], [None, "Dépose des équipements", "ens", 1, 1000, 1000], [None, "TOTAL 2.1", None, None, None, 1000],
            ["2.2", "Luminaires"], [None, "Luminaire encastré", "U", 10, 40, 400], [None, "TOTAL 2.2", None, None, None, 400],
            ["2.1", "Dépose", None, None, 1000], ["2.2", "Luminaires", None, None, 400],
            [None, None, "MONTANT TOTAL H.T............", None, 1400], [None, None, "T.V.A 20 %.........", None, 280],
            [None, None, " MONTANT TOTAL TTC.........", None, 1680],
            ["4.1", "Option n°1 : Luminaires 600x600"], [None, "Luminaire 600x600", "U", 10, 55, 550], [None, "TOTAL 4.1", None, None, None, 550],
            [None, None, "MONTANT TOTAL H.T............", None, total_option], [None, None, "T.V.A 20 %.........", None, total_option * 0.2]]


def test_un_total_ecrit_sous_le_prix_unitaire_son_libelle_sous_l_unite(controle):
    """La consigne sous l'en-tête passait pour une colonne « prix unitaire », et le total général n'était pas lu : l'acte d'engagement ne se comparait à rien."""
    rapport = controle(_sous_le_prix_unitaire(550))
    assert (rapport["warnings"], rapport["total_ht"], rapport["nb_lignes"]) == ([], 1400, 3)
    assert rapport["notes"] == ["Le total lu est celui de la base, sans les options ni les prestations supplémentaires"]
    sans_prix = _sous_le_prix_unitaire(550)
    sans_prix[14][4:] = [None, None]
    assert "1 ligne sans prix : ligne 15 (Luminaire 600x600)" in controle(sans_prix)["warnings"]


def test_le_total_d_une_option_se_compare_aux_seules_options(controle):
    """La formule de l'acheteur y ajoutait le prix unitaire : la somme donnée en face est celle de l'option, sans rien de la base."""
    assert [w.replace("\u00a0", " ") for w in controle(_sous_le_prix_unitaire(605))["warnings"]] == [
        "Ligne 17 : le total affiché (605,00 €) n'est pas la somme de ses lignes (550,00 €)"]


@pytest.mark.parametrize("bas", [
    [[None, "Vu et accepté", "Lu et accepté"], [None, "Le          ", "Le          "]], [[None, "L'entreprise", "Date :"], [None, "Le maître d'ouvrage", "Lu et vérifié"]]])
def test_le_bas_d_un_bordereau_ou_l_on_signe_n_est_pas_a_chiffrer(controle, bas):
    """Le cartouche de signature tient dans la colonne des unités : ses deux lignes passaient pour « sans prix » sur un bordereau bien rempli."""
    bordereau = [["N° Prix", "Désignation", "Unité", "Prix H.T. en €"], ["A001", "INSTALLATION DE CHANTIER"], [None, None, "LE FORFAIT", 2500],
                 ["A002", "SCIAGE DE REVÊTEMENT"], [None, None, "LE METRE", 4.5], ["A003", "ENGAZONNEMENT"], [None, None, "L'ARE", 60]]
    rapport = controle([*bordereau, *bas])
    assert (rapport["warnings"], rapport["nb_lignes"]) == ([], 3)


# ─── Un tableau dont l'acheteur n'a pas titré les colonnes ────────────────────

def _sans_titres(*ecrits, unites=("Ens.", "PM", "U", "ml", "Ens", "m²")):
    """Salle Olympie, lots électricité et ventilation : ni « Unité », ni « Quantité », ni « Prix »."""
    quantites = (1, 0, 18, 12.5, 1, 40)
    lignes = [[None, "DECOMPOSITION DU PRIX GLOBAL FORFAITAIRE"], [None, "LOT N° – VMC PLOMBERIE"], ["2", "Ventilation mécanique"]]
    for n, (unite, quantite) in enumerate(zip(unites, quantites)):
        lignes.append([None, f"Ouvrage de ventilation numéro {n}", unite, quantite, *(ecrits[n] if n < len(ecrits) else ())])
    return lignes


REMPLI = [(1500, 1500), (None, None), (10, 180), (8, 100), (200, 200), (5, 200)]


def test_sans_titres_de_colonnes_les_prix_verifies_par_le_calcul_disent_les_colonnes(controle):
    rapport = controle(_sans_titres(*REMPLI) + [[None, "Sous total 2", None, None, 2180], [None, None, "TOTAL H.T.", None, 2180]])
    assert _comptes(rapport) == (5, 5, 0) and rapport["total_ht"] == 2180 and not rapport["warnings"] and not rapport["notes"]
    oubli = [*REMPLI[:3], (None, None), *REMPLI[4:]]
    assert "ligne 7 (Ouvrage de ventilation numéro 3)" in controle(_sans_titres(*oubli))["warnings"][0]
    vierge = controle(_sans_titres())
    assert _comptes(vierge) == (5, 0, 5) and "Aucun prix dans ce tableau" in vierge["warnings"][0]


@pytest.mark.parametrize("lignes", [
    _sans_titres(*[(p, 7 + n) for n, (p, _m) in enumerate(REMPLI)]),                       # ce ne sont pas un prix et un montant
    _sans_titres(*[(p,) for p, _m in REMPLI]),                                             # une seule colonne : prix, ou montant ?
    _sans_titres(unites=("Ens.", "à voir", "U", "selon plan", "Ens", "par niveau")),       # pas une colonne d'unités
    [[None, f"Poste {n}", unite, 1] for n, unite in enumerate(("U", "ml", "Ens", "m²", "U", "voir plan", "au choix"))],          # ni celle-ci
    [[None, f"Terrassement {n}", "m3", 12.5 + n] for n in range(8)],                       # un bordereau : 12,50 est un prix
    [["Ens", "Ouvrage", n] for n in range(8)],                                             # rien à gauche des unités
])
def test_sans_titres_de_colonnes_au_moindre_doute_rien_n_est_verifie(controle, lignes):
    rapport = controle(lignes)
    assert rapport["nb_lignes"] == 0 and "ne reconnaît pas les lignes à chiffrer" in rapport["notes"][0]


# ─── Deux colonnes de quantités, celle de l'acheteur et celle de l'entreprise ─

DEUX_QUANTITES = ["N°Art.", "Désignation des ouvrages", "U", "Quantité (Adp)", "Quantité\n(Entps.)", "P.U.", "Total HT"]


def _deux_quantites(entreprise, montant):
    return [DEUX_QUANTITES, ["1.1", "Clôture de chantier", "Fft", 1, entreprise, 200, montant], ["1.2", "Tri des déchets", "m³", 160, entreprise, 10, montant],
            ["1.3", "P.M. Mise à disposition des échafaudages du lot 1", "Fft", 1, entreprise, None, 0],
            ["1.4", "Pour mémoire : branchement par la commune", "Fft", 1, None, None, None]]


def test_la_quantite_de_l_entreprise_restee_vide_se_dit(controle):
    """Vu sur un vrai tableau : les montants multiplient le prix par la colonne « Quantité (Entps.) ». Les prix seuls y donnaient une offre à
    0 €, et Synorix ne disait que « sans montant »."""
    rapport = controle(_deux_quantites(None, 0))
    assert rapport["warnings"] == ["2 lignes avec un prix unitaire et sans montant : ligne 2 (Clôture de chantier), ligne 3 (Tri des déchets)",
                                   "1 colonne à remplir par l'entreprise : « Quantité (Entps.) »"]
    assert _comptes(rapport) == (2, 2, 0)                               # « P.M. » : pour mémoire, aucun prix n'y est attendu
    assert controle(_deux_quantites(1, 200))["warnings"] == []          # remplie : rien à dire


def test_une_seule_colonne_de_quantites_ne_dit_rien_de_plus(controle):
    lignes = [[c for k, c in enumerate(ligne) if k != 4] for ligne in _deux_quantites(None, 0)]
    assert [w.split(" : ")[0] for w in controle(lignes)["warnings"]] == ["2 lignes avec un prix unitaire et sans montant"]
    assert controle([ENTETE, ["1", "PM 80 en acier galvanisé", "U", 2, None, None], ["2", "Seuil", "U", 1, 50, 50]])["warnings"] == [
        "1 ligne sans prix : ligne 2 (PM 80 en acier galvanisé)"]      # sans points, ce peut être une référence
