"""Les lignes que le total d'un tableau de prix oublie, ou compte deux fois (`services/additions_des_prix.py`), lues dans les formules."""
import io
import zipfile

import openpyxl
import pytest

from models.project import Project, ProjectDocument
from services import additions_des_prix, file_storage, ouvrages_du_lot
from services.additions_des_prix import a_dire, phrases, relire
from services.dpgf_checker import check_dpgf

ENTETE = ["N°", "Désignation des ouvrages", "U", "Quantité", "Prix unitaire", "Montant HT"]
PRODUIT = "=D{n}*E{n}"


def _classeur(chemin, onglets) -> bytes:
    """`onglets` : nom → lignes ; « {n} » y vaut le numéro de la ligne."""
    classeur = openpyxl.Workbook()
    classeur.remove(classeur.active)
    for nom, lignes in onglets.items():
        feuille = classeur.create_sheet(nom)
        for n, ligne in enumerate(lignes, 1):
            for k, valeur in enumerate(ligne, 1):
                if valeur is not None:
                    feuille.cell(n, k, valeur.replace("{n}", str(n)) if isinstance(valeur, str) else valeur)
    sortie = io.BytesIO()
    classeur.save(sortie)
    if chemin:
        chemin.write_bytes(sortie.getvalue())
    return sortie.getvalue()


def _ligne(nom, montant=PRODUIT, unite="m²", quantite=10):
    return [None, nom, unite, quantite, None, montant]


def _total(formule, nom="TOTAL HT"):
    return [None, nom, None, None, None, formule]


# 2 : chapitre 1 ; 3-4 ses lignes ; 5 : chapitre 2 ; 6-8 ses lignes
FACADE = [ENTETE, ["1", "INSTALLATIONS"], _ligne("Installation de chantier", unite="Ens", quantite=1), _ligne("Échafaudage de pied"),
          ["2", "FAÇADES"], _ligne("Enduit à la chaux"), _ligne("Reprise des bandeaux"), _ligne("Peinture minérale")]


@pytest.fixture
def lire(tmp_path):
    def faire(*lignes, **autres):
        chemin = tmp_path / "dpgf.xlsx"
        _classeur(chemin, {"DPGF": lignes, **{k.replace("_", " "): v for k, v in autres.items()}})
        return [p for a in relire(str(chemin)) for p in phrases(a)]
    return faire


@pytest.mark.parametrize("formule", ["=SUM(F3:F8)", "=F3+F4+F6+F7+F8", "=+SUM(F3:F4)+SUM(F6:F8)", "=ROUND(SUM(F3:F4,F6:F8),2)", "=SUBTOTAL(9,F2:F8)", "=SUM($F$3:$F$8)"])
def test_un_total_qui_additionne_tout_ne_se_commente_pas(lire, formule):
    assert lire(*FACADE, _total(formule)) == []


def test_une_ligne_oubliee_se_nomme(lire):
    assert lire(*FACADE, _total("=SUM(F4:F8)")) == ["Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)"]
    assert lire(*FACADE, _total("=F4+F6+F8")) == [
        "Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3) et « Reprise des bandeaux » (ligne 7)"]


def test_au_dela_de_quatre_les_autres_se_comptent(lire):
    ouvrages = [_ligne(f"Ouvrage {lettre * 3}") for lettre in "abcdefghijklmn"]
    assert lire(ENTETE, *ouvrages, _total("=SUM(F8:F15)"))[0].endswith("« Ouvrage ddd » (ligne 5) et 2 autres lignes")
    meme = [_ligne("Dépose des stores") for _ in range(6)]
    assert lire(ENTETE, *meme, *ouvrages, _total("=SUM(F8:F21)")) == ["Le total de la ligne 22 n'additionne pas « Dépose des stores » (lignes 2 à 7)"]


def test_un_chapitre_dont_le_sous_total_manque_au_recapitulatif_porte_son_nom(lire):
    chapitres = [ENTETE, ["1", "INSTALLATIONS", None, None, None, "=SUM(F3:F4)"], _ligne("Base vie"), _ligne("Échafaudage de pied"),
                 ["2", "FAÇADES", None, None, None, "=SUM(F6:F8)"], *FACADE[5:], ["3", "TOITURE", None, None, None, "=SUM(F10:F11)"], _ligne("Tuiles"), _ligne("Zinguerie")]
    assert lire(*chapitres, _total("=F2+F5+F9")) == []
    assert lire(*chapitres, _total("=F5+F9")) == ["Le total de la ligne 12 n'additionne pas « INSTALLATIONS » (ligne 2)"]


def test_une_ligne_comptee_deux_fois(lire):
    sous_total = [*FACADE[:4], _total("=SUM(F3:F4)", "Sous-total installations"), *FACADE[5:]]
    assert lire(*sous_total, _total("=SUM(F3:F8)")) == ["Le total de la ligne 9 compte plusieurs fois les lignes 3 et 4"]
    assert lire(*sous_total, _total("=F5+SUM(F6:F8)")) == []


@pytest.mark.parametrize("formule", ["=SUM(F2:F9)/2", "=IF(F3>0,SUM(F3:F9),0)", "=SUMIF(C2:C9,\"m²\",F2:F9)"])
def test_une_formule_qui_n_est_pas_une_simple_addition_couvre_ce_qu_elle_cite(lire, formule):
    """« =SUM(tout)/2 » : les sous-totaux y sont, chacun une seconde fois, et le compte est bon."""
    assert lire(*FACADE, _total("=SUM(F3:F8)", "Sous-total"), _total(formule)) == []


@pytest.mark.parametrize("titre", ["PSE 1 : nettoyage", "OPTIONS", "VARIANTE imposée", "Prestations supplémentaires éventuelles"])
def test_une_option_hors_du_total_n_est_pas_un_oubli(lire, titre):
    assert lire(*FACADE, _total("=SUM(F3:F8)"), ["3", titre], _ligne("Nettoyage de fin de chantier")) == []
    assert lire(*FACADE, _total("=SUM(F3:F8)"), ["3", "TRAVAUX COMMUNS"], _ligne("Nettoyage de fin de chantier")) != []


@pytest.mark.parametrize("titre", ["=B9", '=CONCATENATE("Sous total : ",$B$9)', '="Option n° 1 : "&B12', "=B12"])
def test_le_titre_d_une_option_recopie_par_une_formule(lire, titre):
    """« PSE n°1 », puis « Télévision », puis « Fibre » : deux titres plus bas, seul le récapitulatif, par une formule, dit encore l'option."""
    suite = [["3", "PSE n° 1 : gaines"], ["3.1", "Télévision"], _ligne("Distribution"), ["3.2", "Fibre"], ["", "Y compris pose"], _ligne("Raccordement")]
    sien = ["", titre, None, None, None, "=SUM(F10:F14)"]
    dites = lire(*FACADE, *suite, _total("=SUM(F3:F8)"), sien)
    assert dites == ([] if titre != "=B12" else ["Le total de la ligne 15 n'additionne pas « Raccordement » (ligne 14)"])


def test_deux_batiments_ont_chacun_leur_total(lire):
    second = [["3", "BÂTIMENT B"], _ligne("Enduit"), _ligne("Peinture"), _ligne("Bandeaux"), _total("=SUM(F11:F13)", "TOTAL BÂTIMENT B HT")]
    assert lire(*FACADE, _total("=SUM(F3:F8)", "TOTAL BÂTIMENT A HT"), *second) == []


def test_une_formule_recopiee_sur_les_titres_n_y_chiffre_rien(lire):
    titres = [["1", "INSTALLATIONS", None, None, None, PRODUIT], *FACADE[2:4], ["2", "FAÇADES", None, None, None, PRODUIT], *FACADE[5:]]
    assert lire(ENTETE, *titres, _total("=SUM(F3:F4)+SUM(F6:F8)")) == []


def test_un_montant_au_forfait_repris_du_prix_unitaire(lire):
    forfait = [*FACADE[:2], _ligne("Installation de chantier", "=E{n}", "Ft", None), *FACADE[3:]]
    assert lire(*forfait, _total("=SUM(F4:F8)")) == ["Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)"]


def test_un_montant_qui_oublie_la_quantite_de_l_acheteur_se_dit(lire):
    oubli = [*FACADE[:5], _ligne("Enduit à la chaux", "=E{n}"), _ligne("Reprise des bandeaux", "=+$E{n}", quantite=1), FACADE[7]]
    assert lire(*oubli, _total("=SUM(F3:F8)")) == [
        "Le montant de la ligne 6, colonne F, reprend le prix unitaire sans le multiplier par la quantité : le total ne compte qu'une unité de cet ouvrage"]


def test_un_batiment_dont_toute_la_colonne_oublie_les_quantites(lire):
    """Le prix unitaire une fois, puis une quantité et un montant par bâtiment ; au second, l'acheteur a recopié le prix unitaire seul."""
    entete = ["Désignation", "Unité", "Prix unitaire HT", "Quantité", "Prix HT", "Quantité", "Prix HT"]
    lignes = [[nom, "m²", None, 4, "=C{n}*D{n}", autre, "=C{n}"] for nom, autre in (("Enduit", 12), ("Bandeaux", None), ("Peinture", 30), ("Lavage", 1))]
    total = ["Total HT", None, None, None, "=SUM(E2:E5)", None, "=SUM(G2:G5)"]
    assert lire(entete, *lignes, total) == [
        "Les montants des lignes 2 et 4, colonne G, reprennent le prix unitaire sans le multiplier par la quantité : le total ne compte qu'une unité de chacun "
        "de ces ouvrages"]


def test_la_quantite_oubliee_est_celle_de_sa_colonne(lire):
    """Au second bâtiment, la quantité touche le montant ; au premier, le prix unitaire est entre les deux."""
    entete = ["Désignation", "Unité", "Quantité", "Prix unitaire HT", "Prix HT", "Quantité", "Prix HT"]
    lignes = [[nom, "m²", 4, None, "=C{n}*D{n}", autre, prix] for nom, autre, prix in (("Enduit", 12, "=F{n}*D{n}"), ("Bandeaux", 30, "=D{n}"), ("Peinture", 8, "=D2"))]
    dites = lire(entete, *lignes, ["Total HT", None, None, None, "=SUM(E2:E4)", None, "=SUM(G2:G4)"])
    assert [d for d in dites if "quantité" in d] == [
        "Le montant de la ligne 3, colonne G, reprend le prix unitaire sans le multiplier par la quantité : le total ne compte qu'une unité de cet ouvrage"]


def test_un_total_repris_sans_quantite_a_cote_ne_dit_rien(lire):
    """« =C3 » à droite d'une colonne de texte, « =C2 » d'une autre ligne, une quantité reprise : aucune n'est un montant qui oublie sa quantité."""
    repris = [*FACADE, _total("=SUM(F3:F8)"), ["Report", None, None, 12, None, "=F9"], ["Rappel", None, None, 12, None, "=D{n}"]]
    assert lire(*repris) == []


def test_un_recapitulatif_sur_une_autre_feuille(lire):
    recapitulatif = [["", "Récapitulatif"], ["1", "Façades", None, None, None, "=DPGF!F9"], _total("=SUM(F2:F2)")]
    assert lire(*FACADE, _total("=SUM(F3:F8)"), Récapitulatif_des_prix=recapitulatif) == []


# Les prix dans un onglet sans total ; 9 et 10 : les sous-totaux de ses chapitres
EN_CHAPITRES = [*FACADE, [None, "Sous-total INSTALLATIONS", None, None, None, "=SUM(F3:F4)"], [None, "Sous-total FAÇADES", None, None, None, "=SUM(F6:F8)"]]


def _recap(*formules, total="=SUM(F2:F3)"):
    return [["", "Récapitulatif"], *([str(n), f"Chapitre {n}", None, None, None, f] for n, f in enumerate(formules, 1)), _total(total, "Montant total HT")]


def test_le_total_ecrit_seulement_au_recapitulatif_se_relit_aussi(lire):
    """Réseau d'assainissement, janvier 2027 : le récapitulatif additionnait chaque chapitre avec ses sous-chapitres, et sautait le dernier. Le montant
    affiché doublait l'offre."""
    assert lire(*EN_CHAPITRES, Récap_DQE=_recap("=DPGF!F9", "=SUM(DPGF!F10)")) == []
    assert lire(*EN_CHAPITRES, Récap_DQE=_recap("=DPGF!F9", "=DPGF!F6+DPGF!F7")) == [
        "Le total de la ligne 4 de l'onglet « Récap DQE » n'additionne pas « Peinture minérale » (ligne 8)"]
    assert lire(*EN_CHAPITRES, Récap_DQE=_recap("=DPGF!F10", "=DPGF!F10")) == [
        "Le total de la ligne 4 de l'onglet « Récap DQE » n'additionne pas « Sous-total INSTALLATIONS » (ligne 9)",
        "Le total de la ligne 4 de l'onglet « Récap DQE » compte au moins 2 fois chacune des 3 lignes qu'il additionne"]
    assert lire(*EN_CHAPITRES, Récap_DQE=_recap("=DPGF!F9", "=DPGF!F10", total="=F2+F3+F3")) == [
        "Le total de la ligne 4 de l'onglet « Récap DQE » compte plusieurs fois les lignes 6 à 8"]
    assert lire(*EN_CHAPITRES, Récap_DQE=_recap("=DPGF!F9", "=DPGF!F10", total="=F2+F2+F3+F3+F3")) == [
        "Le total de la ligne 4 de l'onglet « Récap DQE » compte au moins 2 fois chacune des 5 lignes qu'il additionne"]


def test_au_recapitulatif_un_autre_total_reprend_ce_que_le_premier_laisse(lire):
    """Deux tranches, chacune son total ; et un onglet de prix qui a déjà le sien ne se relit pas deux fois."""
    tranches = [*_recap("=DPGF!F10", total="=F2"), ["2", "Chapitre 2", None, None, None, "=DPGF!F9"], _total("=F4", "Montant total HT tranche 2")]
    assert lire(*EN_CHAPITRES, Récap=tranches) == []
    assert lire(*FACADE, _total("=SUM(F3:F8)"), Récap=_recap("=DPGF!F3", "=DPGF!F4")) == []
    a_ses_prix = [*FACADE, _total("=SUM(F3:F8)+DPGF!F9+DPGF!F6+DPGF!F7")]
    assert lire(*EN_CHAPITRES, Lot_2=a_ses_prix) == []                                            # il chiffre autre chose : pas un récapitulatif
    assert lire(*EN_CHAPITRES, Récap=_recap("=DPGF!F3", "=DPGF!F4")) == []                       # deux lignes sur cinq : ce n'est pas son total
    assert lire(*EN_CHAPITRES, Options=_recap("=DPGF!F10", "=DPGF!F10", total="=F2")[:-1] + [_total("=F2", "Total HT des options")]) == []


def test_chaque_ligne_comptee_deux_fois_au_pied_du_meme_tableau(lire):
    sous_totaux = [[None, "Sous-total INSTALLATIONS", None, None, None, "=SUM(F3:F4)"], [None, "Sous-total FAÇADES", None, None, None, "=SUM(F6:F8)"]]
    assert lire(*FACADE, *sous_totaux, _total("=SUM(F3:F10)")) == ["Le total de la ligne 11 compte au moins 2 fois chacune des 5 lignes qu'il additionne"]


def test_une_quantite_saisie_en_texte_chiffre_sa_ligne(lire):
    sans_unite = _ligne("Raccordement sur l'existant", unite=None, quantite="37")
    assert lire(*FACADE, sans_unite, _total("=SUM(F3:F8)")) == ["Le total de la ligne 10 n'additionne pas « Raccordement sur l'existant » (ligne 9)"]
    assert lire(*FACADE, [None, "Nota", None, "0", None, PRODUIT], _total("=SUM(F3:F8)")) == []


def test_des_formules_en_boucle_ou_demesurees_ne_disent_rien(lire, monkeypatch):
    assert lire(*FACADE, ["", "Report", None, None, None, "=F10"], _total("=SUM(F3:F9)")) == []
    monkeypatch.setattr(additions_des_prix, "_PAS", 5)
    assert lire(*FACADE, _total("=SUM(F4:F8)")) == []
    monkeypatch.undo()
    monkeypatch.setattr(additions_des_prix, "_FORMULES", 3)
    assert lire(*FACADE, _total("=SUM(F4:F8)")) == []


def _repris(titre, total, quantite=1):
    return [None, titre, "Ens", quantite, total, PRODUIT]


@pytest.mark.parametrize("quantite, dit", [(1, True), (2, False)])
def test_un_recapitulatif_qui_multiplie_chaque_chapitre_par_un(lire, quantite, dit):
    """Martigné : « 1 Ens × le total du chapitre » passait pour un prix, et le tableau entier ne se vérifiait pas ; deux lignes y manquaient."""
    lignes = [ENTETE, ["1", "INSTALLATIONS"], _ligne("Installation de chantier", unite="Ens", quantite=1), _ligne("Échafaudage de pied"), _total("=SUM(F3:F4)", "TOTAL 1"),
              ["2", "FAÇADES"], _ligne("Enduit à la chaux"), _ligne("Reprise des bandeaux"), _ligne("Peinture minérale"), _total("=SUM(F8:F9)", "TOTAL 2"),
              [None, "RECAPITULATIF"], _repris("=+B2", "=F5", quantite), _repris("=+B6", "=+F10", quantite), _total("=SUM(F12:F13)")]
    assert lire(*lignes) == (["Le total de la ligne 14 n'additionne pas « Enduit à la chaux » (ligne 7)"] if dit else [])


@pytest.mark.parametrize("formule, titre, dit", [
    ("=SUM(F8:F12)", "Total HT PSE", True), ("=SUM(F9:F12)", "Total HT, PSE comprise", False), ("=SUM(F11:F12)", "Total HT PSE", False), ("=SUM(F8:F12)", "Total HT et divers", False),
])
def test_le_total_d_une_option_qui_reprend_celui_du_marche(lire, formule, titre, dit):
    lignes = [*FACADE, _total("=SUM(F3:F8)"), ["3", "PRESTATION SUPPLÉMENTAIRE"], _ligne("Éclairage du cheminement", unite="U"), _ligne("Alimentation", unite="U"), _total(formule, titre)]
    phrase = "Le total de la ligne 13 additionne depuis la ligne 8 : il ajoute à ses propres lignes le total de la ligne 9"
    assert (phrase in lire(*lignes)) == dit


PSE = "PSE : contrôle d'accès des locaux vélos"


def _dite(nom, lignes="ligne 9", total=10):
    return f"Le total de la ligne {total} compte aussi « {nom} » ({lignes}) : ce n'est pas celui de l'offre de base seule"


@pytest.mark.parametrize("montant", [PRODUIT, None])                  # l'acheteur n'a pas toujours mis de formule sur ses lignes
@pytest.mark.parametrize("nom, dite", [
    (PSE, True), ("PSE 1 : Lot 12 : Vernissage de la cabine", True), ("Option n°1 : Luminaires 600x600", True), ("Reprise des tableaux (Option)", True),
    ("VARIANTE : désamiantage par encapsulage", True), ("Prestation supplémentaire éventuelle : bornes", True),
    ("Isolant PSE sous dallage 100 mm", False), ("PSE ép. 80 mm sous chape", False), ("Options de finition du garde-corps", False),
    ("OPTION – Renforcement du plancher : voir en fin de cadre", False), ("Plus-value pour accès difficile", False), ("Ventilation des combles", False),
])
def test_une_option_rangee_dans_le_total_de_base_se_dit(lire, nom, dite, montant):
    """Vu dans cinq vrais dossiers sur quarante-trois : rempli tel quel, le prix de base comprend la prestation supplémentaire."""
    lignes = [l if l[2:3] in ([], [None]) or l is ENTETE else [*l[:5], montant] for l in FACADE]
    assert lire(*lignes, _ligne(nom, montant=montant), _total("=SUM(F3:F9)")) == ([_dite(nom)] if dite else [])


def test_une_option_sous_son_titre_porte_le_nom_du_titre(lire):
    titre = "PRESTATIONS SUPPLÉMENTAIRES ÉVENTUELLES (PSE)"
    lignes = [*FACADE, ["3", titre], _ligne("Socle de coffret", unite="U"), _ligne("Boîtes aux lettres", unite="U")]
    assert lire(*lignes, _total("=SUM(F3:F11)")) == [_dite(titre, "lignes 10 et 11", 12)]
    assert lire(*lignes, ["4", "REMARQUES"], _ligne("Nettoyage"), _total("=SUM(F3:F13)")) == [_dite(titre, "lignes 10 et 11", 14)]


def test_un_total_de_base_qui_la_laisse_de_cote_suffit(lire):
    """« Total de base », puis « Total avec la variante » : l'acheteur a fait les deux."""
    option = _ligne("PSE 1 : éclairage du cheminement", unite="U")
    assert lire(*FACADE, _total("=SUM(F3:F8)"), option, _total("=F9+F10", "TOTAL GENERAL HT")) == []
    assert lire(*FACADE, option, _total("=SUM(F3:F9)"), _total("=F10-F9", "TOTAL GENERAL HT")) == [_dite("PSE 1 : éclairage du cheminement")]
    assert lire(*FACADE, option, _total("=SUM(F3:F9)", "TOTAL HT, PSE comprise")) == []              # le total le dit lui-même
    assert lire(*FACADE, option, _total("=SUM(F3:F9)"), _total("=SUM(F3:F8)", "TOTAL HT DE LA BASE")) == []      # le second total la laisse de côté
    # des sous-totaux, que le total reprend
    lignes, sous = FACADE[2:8], [_total(f"=SUM({plage})", "SOUS-TOTAL") for plage in ("F3:F4", "F6:F7", "F9:F11")]
    tableau = [*FACADE[:2], *lignes[:2], sous[0], *lignes[2:4], sous[1], *lignes[4:], option, sous[2], _total("=F5+F8+F12", "TOTAL GENERAL HT")]
    assert lire(*tableau) == [_dite("PSE 1 : éclairage du cheminement", "ligne 11", 13)]
    # le hors taxes et le TTC chacun dans sa colonne
    deux = [[*l, f"=F{n}*1.2"] if l[5:] == [PRODUIT] else l for n, l in enumerate([*FACADE, option], 1)]
    assert lire(*deux, [None, "TOTAL HT", None, None, None, "=SUM(F3:F9)", "=SUM(G3:G9)"]) == [_dite("PSE 1 : éclairage du cheminement")]


def test_un_tableau_tout_en_options_ne_dit_rien(lire):
    assert lire(ENTETE, ["1", "OPTIONS"], _ligne("Option 1 : bancs"), _ligne("Option 2 : bornes"), _ligne("Option 3 : abris"), _total("=SUM(F3:F5)")) == []


def test_des_plages_demesurees_ne_disent_rien_des_options(lire, monkeypatch):
    monkeypatch.setattr(additions_des_prix, "_CASES", 5)
    assert lire(*FACADE, _ligne(PSE), _total("=SUM(F3:F9)")) == []


def _ods(onglets: dict) -> bytes:
    """Comme LibreOffice l'enregistre : les formules dans sa langue, et un million de lignes vides au bas de chaque onglet."""
    def cellule(v):
        if v is None:
            return "<table:table-cell/>"
        if isinstance(v, str) and v.startswith("="):
            return f'<table:table-cell table:formula="of:{v}" office:value-type="float" office:value="0"><text:p>0</text:p></table:table-cell>'
        if isinstance(v, str):
            return f'<table:table-cell office:value-type="string"><text:p>{v}</text:p></table:table-cell>'
        return f'<table:table-cell office:value-type="float" office:value="{v}"><text:p>{v}</text:p></table:table-cell>'
    vides = '<table:table-row table:number-rows-repeated="1048500"><table:table-cell table:number-columns-repeated="1024"/></table:table-row>'
    tables = "".join(f'<table:table table:name="{nom}">' + "".join("<table:table-row>" + "".join(map(cellule, ligne)) + "</table:table-row>" for ligne in lignes)
                     + vides + "</table:table>" for nom, lignes in onglets.items())
    ns = "urn:oasis:names:tc:opendocument:xmlns"
    sortie = io.BytesIO()
    with zipfile.ZipFile(sortie, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        z.writestr("content.xml", f'<?xml version="1.0" encoding="UTF-8"?><office:document-content xmlns:office="{ns}:office:1.0" xmlns:table="{ns}:table:1.0" '
                                  f'xmlns:text="{ns}:text:1.0"><office:body><office:spreadsheet>{tables}</office:spreadsheet></office:body></office:document-content>')
    return sortie.getvalue()


def test_un_ods_se_relit_jusqu_au_dernier_onglet(tmp_path):
    """Un vrai classeur .ods de douze lots, un onglet par lot : rien ne s'en lisait, et au-delà du cinquième onglet même les lignes manquaient."""
    def onglet(total, *ajouts):
        lignes = [[*l[:5], f"=[.D{n}]*[.E{n}]"] if l[5:] == [PRODUIT] else l for n, l in enumerate([*FACADE, *ajouts], 1)]
        return [*lignes, _total(total)]
    onglets = {f"Lot_{n}": onglet("=SUM([.F3:.F8])") for n in range(2, 12)}
    onglets["Lot_12"] = onglet("=SUM([.F3:.F11])", [], [None], _ligne("PSE 1 : vernissage"))          # deux lignes vides gardent leur place
    onglets["Lot_13"] = onglet("=SUM([.F4:.F8])")
    onglets["Récap"] = [[None, "TOTAL HT", None, None, None, "=[$Lot_2.F9]+[$'Lot_12'.F12]"]]
    chemin = tmp_path / "DPGF.ods"
    chemin.write_bytes(_ods(onglets))
    assert {a.onglet: phrases(a) for a in relire(str(chemin))} == {
        "Lot_12": [_dite("PSE 1 : vernissage", "ligne 11", 12)], "Lot_13": ["Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)"]}
    # le même classeur, rempli pour le lot 12 : le contrôle du dépôt le voit, et le dit
    onglets["Lot_12"] = [[*l[:4], 10.0, l[3] * 10.0] if isinstance((l[3:] or [None])[0], int) else l for l in onglets["Lot_12"][:-1]] + [_total(540.0)]
    chemin.write_bytes(_ods(onglets))
    rapport = check_dpgf(chemin)
    assert (rapport["nb_lignes"], rapport["nb_lignes_vides"]) == (6, 0), rapport


def test_un_total_qui_ne_couvre_presque_rien_n_est_pas_celui_du_tableau(lire):
    assert lire(*FACADE, _total("=F3")) == []


def test_un_fichier_qui_n_est_pas_un_classeur_ne_se_lit_pas(tmp_path):
    (tmp_path / "dpgf.pdf").write_bytes(b"%PDF")
    assert relire(str(tmp_path / "dpgf.pdf")) == []


def test_une_option_plus_loin_sous_son_titre_n_est_pas_un_oubli(lire):
    """« TRANCHE OPTIONNELLE », puis ses chapitres : le deuxième aussi en relève, même quand son sous-total l'oublie."""
    suite = [["", "TRANCHE OPTIONNELLE"], ["1", "Salle de soins"], _ligne("Dépose des luminaires"), _ligne("Prises"), ["2", "Sécurité incendie"], ["", "Détection"],
             _ligne("Détecteur"), _ligne("Câblage"), _total("=SUM(F12:F13)", "Sous total du chapitre")]
    assert lire(*FACADE, _total("=SUM(F3:F8)", "MONTANT TOTAL HT"), *suite) == []


def test_un_chapitre_oublie_porte_le_nom_de_son_sous_total(lire):
    lignes = [*FACADE[:4], _total("=SUM(F3:F4)", "Sous-total HT de INSTALLATIONS"), ["2", "FAÇADES"], *FACADE[5:], _total("=SUM(F7:F9)", "Sous-total HT de FAÇADES")]
    assert lire(*lignes, _total("=F10", "MONTANT HT")) == ["Le total de la ligne 11 n'additionne pas « Sous-total HT de INSTALLATIONS » (ligne 5)"]
    lignes[4] = _total("=SUM(F3:F4)", "SOUS-TOTAL HT")              # sans nom : ses lignes le disent mieux
    assert "« Installation de chantier » (ligne 3) et « Échafaudage de pied » (ligne 4)" in lire(*lignes, _total("=F10", "MONTANT HT"))[0]


def _bloc(debut, prises=None):
    ht = debut + 5
    return [["", "PSE 1"], FACADE[2], *FACADE[5:], _total(f"=SUM(F{debut + 1}:F{debut + 4})", "TOTAL HT PSE"), _total(f"=F{ht}*0.2", "TOTAL TVA 20 %"),
            _total("=SUM({})".format(prises or f"F{ht}:F{ht + 1}"), "TOTAL TTC PSE")]


def test_un_ttc_recopie_d_un_autre_tableau(lire):
    base = [*FACADE, _total("=SUM(F3:F8)"), _total("=F9*0.2", "TVA"), _total("=F9+F10", "TOTAL TTC")]
    assert lire(*base, *_bloc(12), *_bloc(20)) == []
    assert lire(*base, *_bloc(12), *_bloc(20, "F$17:F$18"), *_bloc(28, "F$17:F$18")) == [
        "Les totaux TTC des lignes 27 et 35 additionnent les lignes 17 et 18, pas le hors taxes et la TVA écrits juste au-dessus"]
    assert lire(*base, *_bloc(12, "F9")) == ["Le total TTC de la ligne 19 additionne la ligne 9, pas le hors taxes et la TVA écrits juste au-dessus"]
    assert lire(*base, *_bloc(12, "F17:F18")[:-3], _total("=SUM(F$9:F$10)", "TOTAL TTC de la base, pour rappel")) == []         # rien au-dessus : un rappel


def test_le_total_d_un_chapitre_numerote_n_est_pas_celui_du_tableau(lire):
    """« TOTAL 2.4 », seule formule d'un tableau que l'acheteur a vidé des autres : on lui reprochait les lignes des chapitres 2.9 et 2.10."""
    for dit in ("TOTAL 2.4", "Total H.T 2", "TOTAL 2"):
        assert lire(*FACADE, _total("=SUM(F3:F6)", dit)) == [], dit
    assert len(lire(*FACADE, _total("=SUM(F3:F7)", "TOTAL LOT 2"))) == 1


def _ancien(chemin, lignes):
    """Les mêmes lignes dans un .xls (Excel 97 à 2003)."""
    import xlwt
    classeur = xlwt.Workbook()
    feuille = classeur.add_sheet("DPGF")
    for n, ligne in enumerate(lignes):
        for k, valeur in enumerate(ligne):
            if isinstance(valeur, str) and valeur.startswith("="):
                valeur = xlwt.Formula(valeur[1:].replace("{n}", str(n + 1)))
            if valeur is not None:
                feuille.write(n, k, valeur)
    classeur.save(str(chemin))


def test_un_ancien_classeur_excel_se_lit_aussi(tmp_path):
    chemin = tmp_path / "BPU DQE.xls"
    _ancien(chemin, [*FACADE, _total("=ROUND(SUM(F4:F8);2)")])
    assert a_dire(str(chemin)) == ["Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)"]
    _ancien(chemin, [*FACADE, _total("=SUM(F3:F8)")])
    assert a_dire(str(chemin)) == []
    _classeur(chemin, {"DPGF": [*FACADE, _total("=SUM(F4:F8)")]})             # un .xlsx renommé
    assert len(a_dire(str(chemin))) == 1


def test_une_formule_d_ancien_classeur_qui_ne_se_relit_pas_fait_tout_taire(tmp_path, monkeypatch):
    """Le sous-total de la ligne 9 porte l'installation de chantier : illisible, il la ferait passer pour oubliée."""
    import xlrd.formula
    chemin, lisible = tmp_path / "dpgf.xls", xlrd.formula.decompile_formula
    _ancien(chemin, [*FACADE, _total("=SUM(F3:F3)", "Sous-total 1"), _total("=F9+SUM(F4:F7)")])
    assert a_dire(str(chemin)) == ["Le total de la ligne 10 n'additionne pas « Peinture minérale » (ligne 8)"]

    def en_panne(*a, **k):
        if k["browx"] == 8:
            raise AssertionError
        return lisible(*a, **k)
    monkeypatch.setattr(xlrd.formula, "decompile_formula", en_panne)
    assert a_dire(str(chemin)) == []


def test_les_formules_d_un_ancien_classeur_s_ecrivent_comme_dans_excel(tmp_path):
    from struct import pack

    import xlwt

    from services.lecture_xls import formules_xls, ouvrir_xls
    classeur = xlwt.Workbook()
    classeur.add_sheet("LOT 1").write(12, 5, 10)
    classeur.add_sheet("Récapitulatif").write(0, 0, xlwt.Formula("ROUND('LOT 1'!F13;2)"))
    classeur.save(str(tmp_path / "x.xls"))
    lu = ouvrir_xls(tmp_path / "x.xls")
    assert formules_xls(lu, 1) == {(1, 1): "ROUND('LOT 1'!F13,2)"}

    def bloc(genre, corps=b""):
        return pack("<HH", genre, len(corps)) + corps

    def renvoi(ligne):              # « même formule qu'en F3 »
        return bloc(0x0006, pack("<HHH", ligne, 5, 0) + bytes(14) + pack("<HBHH", 5, 1, 2, 5))
    produit = bytes.fromhex("4c0000fec04c0000ffc005")         # la case deux colonnes avant, fois celle d'avant
    lu.mem = b"".join((bloc(0x0809), renvoi(2), bloc(0x04BC, bytes(8) + pack("<H", len(produit)) + produit), renvoi(3),
                       bloc(0x0809), renvoi(9), bloc(0x000A), bloc(0x000A), renvoi(10)))
    lu._sh_abs_posn = [0]
    assert formules_xls(lu, 0) == {(3, 6): "D3*E3", (4, 6): "D4*E4"}                # ni celle d'un graphique, ni celle de la feuille d'après


def test_dans_un_classeur_de_plusieurs_lots_seuls_les_onglets_du_lot(tmp_path):
    chemin = tmp_path / "dpgf.xlsx"
    _classeur(chemin, {"LOT 01": [["LOT 01 - FAÇADES"], *FACADE, _total("=SUM(F5:F9)")], "LOT 02": [["LOT 02 - PEINTURE"], *FACADE, _total("=SUM(F7:F9)")]})
    second = "Le total de la ligne 10 n'additionne pas « Installation de chantier » (ligne 4) et « Échafaudage de pied » (ligne 5)"
    assert a_dire(str(chemin)) == ["Onglet « LOT 01 » : Le total de la ligne 10 n'additionne pas « Installation de chantier » (ligne 4)", f"Onglet « LOT 02 » : {second}"]
    assert a_dire(str(chemin), "2", "Lot 02 - Peinture") == [second]


# ─── Le tableau déposé ────────────────────────────────────────────────────────────

def test_le_tableau_depose_dit_la_ligne_oubliee_a_la_place_de_l_indice_general(tmp_path):
    chemin = tmp_path / "rempli.xlsx"
    chiffre = [*(l if len(l) < 6 or l is ENTETE else [*l[:4], 20, l[5]] for l in FACADE), _total("=SUM(F4:F8)")]
    _classeur(chemin, {"DPGF": chiffre})
    rapport = check_dpgf(chemin)
    assert "Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)" in rapport["warnings"]
    assert [n for n in rapport["notes"] if "formules du tableau" in n] and not [n for n in rapport["notes"] if "vient souvent" in n]
    _classeur(chemin, {"DPGF": [*chiffre[:-1], _total("=SUM(F3:F8)")]})
    assert not [r for r in [*check_dpgf(chemin)["warnings"], *check_dpgf(chemin)["notes"]] if "additionne pas" in r or "formules du tableau" in r]


def test_des_formules_illisibles_ne_coupent_pas_le_controle(tmp_path, monkeypatch, caplog):
    chemin = tmp_path / "Rempli de Camille.xlsx"
    _classeur(chemin, {"DPGF": [*FACADE, _total("=SUM(F4:F8)")]})
    monkeypatch.setattr(additions_des_prix, "_Classeur", lambda _: 1 / 0)
    assert check_dpgf(chemin)["nb_lignes"] == 5
    assert "non relues" in caplog.text and "Camille" not in caplog.text


# ─── Le tableau vierge de l'acheteur, à l'étape Pièces ────────────────────────────

AO = "ao-totaux"
OUBLI = "Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)"


@pytest.fixture
def poser(db_session, test_org, tmp_path, monkeypatch):
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path)
    ouvrages_du_lot._totaux.cache_clear()
    db_session.add(Project(id=AO, organization_id=test_org.id, name="Halle", selected_lot="lot2", selected_lot_name="Lot 02 - Peinture",
                           lots_detectes=[{"id": "lot1", "name": "Façades"}, {"id": "lot2", "name": "Peinture"}]))
    db_session.commit()

    def faire(octets, nom="DPGF.xlsx", projet=AO, **plus) -> str:
        fichier = f"{len(list(tmp_path.iterdir()))}{nom[nom.rfind('.'):]}"
        (tmp_path / fichier).write_bytes(octets)
        db_session.add(piece := ProjectDocument(id=f"p-{projet}-{fichier}", project_id=projet, type="dpgf_template", file_name=nom, file_url=f"/uploads/{fichier}", **plus))
        db_session.commit()
        return piece.id

    yield faire
    ouvrages_du_lot._totaux.cache_clear()


def _demander(client, piece, projet=AO):
    return client.get(f"/api/projects/{projet}/tableaux-de-prix/{piece}/totaux")


def test_avant_de_chiffrer_l_oubli_de_l_acheteur_se_dit(client, poser):
    r = _demander(client, poser(_classeur(None, {"DPGF": [*FACADE, _total("=SUM(F4:F8)")]}), related_lots=["lot2"]))
    assert (r.status_code, r.json()) == (200, {"phrases": [OUBLI]})
    assert _demander(client, poser(_classeur(None, {"DPGF": [*FACADE, _total("=SUM(F3:F8)")]}))).json() == {"phrases": []}


def test_un_classeur_de_tous_les_lots_se_lit_pour_le_mien(client, poser):
    lots = {"LOT 01": [["LOT 01 - FAÇADES"], *FACADE, _total("=SUM(F5:F9)")], "LOT 02": [["LOT 02 - PEINTURE"], *FACADE, _total("=SUM(F4:F9)")]}
    assert _demander(client, poser(_classeur(None, lots), related_lots=["all"])).json() == {"phrases": []}
    assert len(_demander(client, poser(_classeur(None, lots), related_lots=["lot2"])).json()["phrases"]) == 1


def test_un_fichier_qui_ne_s_ouvre_pas_ne_dit_rien(client, poser):
    assert _demander(client, poser(b"PK\x03\x04abime")).json() == {"phrases": []}
    assert _demander(client, poser(b"%PDF-1.4", "DPGF.pdf")).json() == {"phrases": []}


def test_le_tableau_d_une_autre_organisation_reste_chez_elle(client, poser, db_session):
    from models.organization import Organization
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.add(Project(id="ao-voisin", organization_id="org-voisine", name="Halle"))
    db_session.commit()
    piece = poser(_classeur(None, {"DPGF": [*FACADE, _total("=SUM(F4:F8)")]}), projet="ao-voisin")
    assert _demander(client, piece, "ao-voisin").status_code == 404
    assert _demander(client, piece).status_code == 404                       # sa pièce, demandée dans mon appel d'offres
    assert _demander(client, "inconnue").status_code == 404


# ── Un mot à la place d'une quantité ──────────────────────────────────────

SI = '=IF(E{n}="","",D{n}*E{n})'


@pytest.mark.parametrize("produit", [PRODUIT, SI, "=ROUND($D{n}*$E{n},2)", '=IF(E{n}="","",ROUND(D{n} * E{n}, 2))'])
def test_un_mot_a_la_place_d_une_quantite_met_le_total_en_erreur(lire, produit):
    """Pays d'Iroise : « PM » en quantité, dans une feuille verrouillée ; dès que le bordereau est rempli, le total du détail estimatif affiche #VALEUR!."""
    lignes = [ENTETE, *(_ligne(nom, produit) for nom in ("Décapage", "Enrobé 0/6", "Enrobé 0/10")), _ligne("Coulis à froid", produit, quantite="PM"),
              _ligne("Enduit", produit, quantite="PM")]
    assert lire(*lignes, _total('=IF(SUM(F2:F6)=0,"",SUM(F2:F6))')) == [
        "« PM » est écrit aux lignes 5 et 6, là où la formule attend un nombre : une fois leur prix rempli, elles et le total de la ligne 7 affichent une "
        "erreur de calcul"]
    assert lire(*lignes[:-1]) == [
        "« PM » est écrit à la ligne 5, là où la formule attend un nombre : une fois son prix rempli, elle affiche une erreur de calcul"]


@pytest.mark.parametrize("produit, quantite", [
    ("=PRODUCT(D{n},E{n})", "PM"), ('=IFERROR(D{n}*E{n},0)', "PM"), ('=IF(D{n}="PM",0,D{n}*E{n})', "PM"), ("=N(D{n})*E{n}", "PM"),        # la formule l'a prévu
    (PRODUIT, "1 250,50"), (PRODUIT, "12"), (PRODUIT, None)])                                                                       # un nombre saisi en texte, une case vide
def test_un_mot_que_la_formule_supporte_ne_se_dit_pas(lire, produit, quantite):
    lignes = [ENTETE, *(_ligne(nom, produit) for nom in ("Décapage", "Enrobé 0/6", "Enrobé 0/10")), _ligne("Coulis à froid", produit, quantite=quantite)]
    assert lire(*lignes, _total("=SUM(F2:F5)")) == []


def test_l_onglet_se_nomme_des_que_le_classeur_en_a_plusieurs(tmp_path):
    chemin = tmp_path / "BPU DQE.xlsx"
    juste = [*FACADE, _total("=SUM(F3:F8)")]
    _classeur(chemin, {"DQE01": [*FACADE[:-1], _ligne("Peinture minérale", quantite="PM"), _total("=SUM(F3:F8)")], "DQE02": juste, "Notice": [["À lire"]]})
    dite = ("« PM » est écrit à la ligne 8, là où la formule attend un nombre : une fois son prix rempli, elle et le total de la ligne 9 affichent une erreur "
            "de calcul")
    assert a_dire(str(chemin)) == [f"Onglet « DQE01 » : {dite}"]
    _classeur(chemin, {"DQE01": [*FACADE[:-1], _ligne("Peinture minérale", quantite="PM"), _total("=SUM(F3:F8)")], "Notice": [["À lire"]]})
    assert a_dire(str(chemin)) == [dite]
