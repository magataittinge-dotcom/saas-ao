"""Le planning de l'acheteur dessiné dans un tableur, enregistré en PDF ou laissé tel quel : ses cases coloriées disent quand travaille chaque lot, ou rien ne s'affiche.

Trois formes vues dans de vrais dossiers, réécrites ici : les lots dans une colonne à gauche, un lot par ligne, le numéro du lot en tête de
chaque tâche sur des lignes grisées une fois sur deux."""
import time
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import openpyxl
import pytest
from openpyxl.styles import Color, PatternFill

from services import extraction_processus, planning_acheteur, planning_dessine, planning_tableur
from services.pdfium_processus import TravailPdfiumEchoue
from services.planning_acheteur import pour_le_lot
from tests.pdf_fabrique import pdf_dessin, pdf_texte
from tests.test_connexion_rendue_avant_envoi import _liberer_la_session_du_test
from tests.test_planning_acheteur import _ao, _lu

BLEU, ROUGE, GRIS, NOIR, BLANC = (180, 198, 231), (192, 0, 0), (213, 213, 213), (90, 90, 90), (255, 255, 255)
GAUCHE, HAUT, COLONNE, LIGNE = 300, 120, 20, 16          # le tableau : la première semaine, la première ligne
MOIS = [("févr-27", 0), ("mars-27", 4), ("avr-27", 8)]


def _x(colonne):
    return GAUCHE + colonne * COLONNE


def tableau(lignes, semaines=range(5, 17), prefixe="S", mois=MOIS, groupes=(), entete=(), bandes=(), fond=None):
    """(textes, cases, traits) : `lignes` = (nom, premières et dernières colonnes de ses barres…), `groupes` = (texte, première ligne,
    dernière ligne), `bandes` = (colonne, couleur) sur toute la hauteur, `fond` = la couleur d'une ligne sur deux jusqu'à sa barre."""
    bas = HAUT + LIGNE * len(lignes)
    textes = [(f"{prefixe}{n}", _x(k) + 4, HAUT - 5) for k, n in enumerate(semaines)] + [(nom, _x(k) + 22, HAUT - 21) for nom, k in mois] + list(entete)
    cases = [(_x(k), HAUT, _x(k + 1), bas, couleur) for k, couleur in bandes]
    traits = [(200, HAUT - 0.5, _x(len(semaines)), HAUT + 0.5)]
    for i, (nom, *barres) in enumerate(lignes):
        y = HAUT + i * LIGNE
        textes.append((nom, 122, y + 11))
        traits.append((120, y + LIGNE - 0.5, _x(len(semaines)), y + LIGNE + 0.5))
        if fond and i % 2 and barres and barres[0][0]:
            cases.append((_x(0), y, _x(barres[0][0]), y + LIGNE, fond))
        cases += [(_x(debut), y, _x(fin + 1), y + LIGNE, couleur) for debut, fin, couleur in barres]
    for texte, premiere, derniere in groupes:
        textes.append((texte, 32, HAUT + (premiere + derniere + 1) / 2 * LIGNE + 3))
        traits += [(30, HAUT + k * LIGNE - 0.5, 120, HAUT + k * LIGNE + 0.5) for k in (premiere, derniere + 1)]
        traits.append((119.5, HAUT + premiere * LIGNE, 120.5, HAUT + (derniere + 1) * LIGNE))
    return textes, cases, traits


PAR_GROUPE = tableau(
    [("Notification des entreprises", (0, 0, ROUGE)), ("Installation de chantier", (2, 2, BLEU)), ("Terrassements", (3, 5, BLEU)), ("Réseaux", (5, 6, BLEU)),
     ("Substrat et nivellement", (6, 6, BLEU)), ("Plantations", (7, 9, BLEU))],
    groupes=[("Lot 1 VRD", 1, 3), ("Lot 2 Paysage", 4, 5)])


@pytest.fixture
def lire(tmp_path):
    def _lire(*dessin, **options):
        chemin = tmp_path / "planning.pdf"
        chemin.write_bytes(pdf_dessin(*dessin, **options))
        return planning_dessine.lire_fichier(str(chemin))
    return _lire


def _phases(grille, lot, lots=("lot1", "lot2"), nom=None):
    lu = pour_le_lot([SimpleNamespace(file_name="Planning.pdf", extracted_text="", related_lots=["all"])], lot, lots, nom, lambda _piece: grille)
    return lu, [(p["nom"], p["debut_semaine"], p["duree_semaines"]) for p in lu["phases"]]


@pytest.mark.parametrize("rotation", [0, 90], ids=["droite", "tournée"])
def test_les_lots_dans_une_colonne_a_gauche_et_les_dates_du_calendrier(lire, rotation):
    grille = lire(*PAR_GROUPE, rotation=rotation)
    assert (grille["semaines"], grille["lundi"]) == (list(range(5, 17)), "2027-02-01")
    lu, phases = _phases(grille, "lot1")
    assert (lu["debut"], lu["fin"], lu["semaines"], lu["du_lot"], lu["numeros"]) == ("2027-02-15", "2027-03-19", 5, True, None)
    assert phases == [("Installation de chantier", 1, 1), ("Terrassements", 2, 3), ("Réseaux", 4, 2)]
    assert lu["source"] == {"document": "Planning.pdf", "page": None, "excerpt": "Installation de chantier"}
    assert _phases(grille, "lot2")[1] == [("Substrat et nivellement", 1, 1), ("Plantations", 2, 3)]
    tous = _phases(grille, None)[0]
    assert (tous["debut"], tous["fin"], tous["du_lot"], tous["phases"]) == ("2027-02-01", "2027-04-09", False, [])


def _fusionne(taches, bordures, noms):
    """Chaque lot dans une cellule fusionnée devant ses lignes, et le nom de chaque tâche à droite de sa barre : `taches` = (nom, première et
    dernière colonne), `bordures` = les lignes entre deux lots, `noms` = (texte, sa hauteur en lignes)."""
    textes, cases, traits = tableau([])
    traits += [(99.5, HAUT, 100.5, HAUT + LIGNE * len(taches))] + [(100, HAUT + k * LIGNE - 0.5, _x(12), HAUT + k * LIGNE + 0.5) for k in bordures]
    for i, (nom, debut, fin) in enumerate(taches):
        y = HAUT + i * LIGNE
        cases.append((_x(debut), y, _x(fin + 1), y + LIGNE, BLEU))
        textes.append((nom, _x(fin + 1) + 2, y + 11))
    return textes + [(nom, 105, HAUT + rang * LIGNE + 11) for nom, rang in noms], cases, traits


def test_un_lot_devant_plusieurs_lignes_et_les_taches_a_droite_de_leur_barre(lire):
    """Plougonvelin : « Lot n°06 » centré devant ses trois lignes ne gardait que celle du milieu, « semaine 26, soit 1 semaine »."""
    grille = lire(*_fusionne(
        [("Terrassement", 0, 1), ("Dallage", 2, 2), ("Approvisionnement", 1, 1), ("Plinthes et portes", 5, 5), ("", 8, 8), ("Peinture", 9, 9)],
        bordures=(2, 5, 6), noms=[("Lot 1 Gros", 0), ("œuvre", 1), ("Lot 2 Menuiseries intérieures", 3), ("Lot 3 Peinture", 5)]))
    lots = ("lot1", "lot2", "lot3")
    lu, phases = _phases(grille, "lot2", lots)
    assert (lu["debut"], lu["fin"], lu["du_lot"]) == ("2027-02-08", "2027-04-02", True)
    assert phases == [("Approvisionnement", 1, 1), ("Plinthes et portes", 5, 1), ("Menuiseries intérieures", 8, 1)]
    assert _phases(grille, "lot1", lots)[1] == [("Terrassement", 1, 2), ("Dallage", 3, 1)]
    assert _phases(grille, "lot3", lots)[1] == [("Peinture", 1, 1)]


def test_une_remarque_loin_de_la_barre_n_est_pas_son_nom(lire):
    textes, cases, traits = _fusionne([("Terrassement", 0, 1), ("Dallage", 2, 2), ("Peinture", 9, 9)], bordures=(2,), noms=[("Lot 1 Gros œuvre", 0.5), ("Lot 3 Peinture", 2)])
    grille = lire([*textes, ("livraison le mardi", _x(11), HAUT + 11)], cases, traits)
    assert [t["nom"] for t in grille["taches"]][:2] == ["Terrassement", "Dallage"]


def test_des_lignes_sans_filet_gardent_chacune_leur_nom(lire):
    """Sans filet entre les lignes, le tableau n'est qu'une cellule : chaque nom reste à sa ligne, même avec une remarque après la barre."""
    dessin = _fusionne([("2 semaines", 0, 1), ("à confirmer", 2, 2), ("congés compris", 1, 4)], bordures=(3,), noms=[("Lot 1 Gros œuvre", 0), ("Lot 2 Bois", 1), ("Lot 3 Peinture", 2)])
    assert [t["nom"] for t in lire(*dessin)["taches"]] == ["Lot 1 Gros œuvre", "Lot 2 Bois", "Lot 3 Peinture"]


def test_un_lot_par_ligne_sans_l_annee_se_dit_en_semaines(lire):
    grille = lire(*tableau([("Période de préparation", (1, 2, NOIR)), ("Travaux du lot 6", (3, 11, NOIR)), ("Travaux du lot 7", (7, 11, NOIR))],
                           mois=[("FEVRIER", 0), ("MARS", 4)]))
    lu, phases = _phases(grille, "lot7", ("lot6", "lot7"))
    assert (lu["debut"], lu["fin"], lu["numeros"], lu["semaines"], lu["taches"]) == (None, None, [12, 16], 5, [])
    assert phases == [("Travaux du lot 7", 1, 5)]
    assert _phases(grille, None)[0]["numeros"] == [6, 16]


def test_le_numero_du_lot_en_tete_des_taches_et_une_ligne_sur_deux_grisee(lire):
    noms = ["PORTE C1", "05 PEINTURE : porte C1", "04 PORTE AUTO : dépose", "02 ELEC : alimentation", "04 PORTE AUTO : pose", "05 PEINTURE : retouches",
            "02 ELEC : essais", "01 MACONNERIE : seuil"]
    grille = lire(*tableau([(nom, (k + 1, k + 2, NOIR)) for k, nom in enumerate(noms)], semaines=range(1, 13), prefixe="", mois=[],
                           entete=[("Mois 1", _x(1), HAUT - 21), ("Mois 2", _x(5), HAUT - 21)], bandes=[(0, ROUGE), (11, ROUGE)], fond=GRIS))
    lots = [f"lot{n}" for n in range(1, 6)]
    assert _phases(grille, "lot4", lots)[1] == [("PORTE AUTO : dépose", 1, 2), ("PORTE AUTO : pose", 3, 2)]
    assert _phases(grille, "lot4", lots)[0]["numeros"] == [4, 7]
    assert _phases(grille, "lot5", lots)[1] == [("PEINTURE : porte C1", 1, 2), ("PEINTURE : retouches", 5, 2)]       # ses lignes sont les grisées
    assert _phases(grille, "lot3", lots)[0]["du_lot"] is False                # aucune tâche à son numéro : l'ensemble des travaux
    assert _phases(grille, "lot4", ["lot1", "lot4"])[0]["du_lot"] is False    # le lot 5 n'existe pas : ces numéros disent autre chose


def test_le_metier_ecrit_l_emporte_sur_un_numero_mal_tape(lire):
    """« 03 ELEC » dans le planning de l'acheteur, quand l'électricité est le lot 2 : le menuisier reprenait la tâche de l'électricien, et la
    sienne, tapée « 04 MENUISERIE », lui manquait."""
    noms = ["PORTE C1", "03 MENUISERIE : quincaillerie", "02 ELEC : essais", "VOLETS C2", "03 MENUISERIE : quincaillerie", "04 MENUISERIE porte C3",
            "03 ELEC : prises", "04 PORTE AUTO : pose", "04 PORTE AUTO : réglages"]
    grille = lire(*tableau([(nom, (1, 3, NOIR) if nom[0] in "PV" else (k % 4, k % 4, NOIR)) for k, nom in enumerate(noms)], semaines=range(1, 13), prefixe="",
                           mois=[], entete=[("Mois 1", _x(1), HAUT - 21), ("Mois 2", _x(5), HAUT - 21)]))
    lots = {"lot1": "Lot 1 - Maçonnerie", "lot2": "ELECTRICITE", "lot3": "Menuiseries extérieures", "lot4": "Porte automatique"}
    assert [nom for nom, *_ in _phases(grille, "lot3", lots)[1]] == [
        "MENUISERIE : quincaillerie", "MENUISERIE : quincaillerie (PORTE C1)", "MENUISERIE porte C3"]        # la première, hors des dates de ses volets
    assert [nom for nom, *_ in _phases(grille, "lot2", lots)[1]] == ["ELEC : essais", "ELEC : prises"]
    assert [nom for nom, *_ in _phases(grille, "lot4", lots)[1]] == ["PORTE AUTO : réglages", "PORTE AUTO : pose"]          # dans l'ordre des semaines
    # deux lots du même métier, ou des lots sans leur nom : le numéro décide
    for autres in ({**lots, "lot1": "Menuiseries intérieures"}, list(lots)):
        assert "ELEC : prises" in [nom for nom, *_ in _phases(grille, "lot3", list(autres))[1]]
    assert "MENUISERIE porte C3" in [nom for nom, *_ in _phases(grille, "lot4", {**lots, "lot1": "Menuiseries intérieures"})[1]]


def test_des_lignes_simplement_numerotees_ne_sont_pas_des_lots(lire):
    grille = lire(*tableau([(f"0{k} Tâche {'abcdef'[k]}", (k, k + 1, NOIR)) for k in range(1, 6)]))
    assert _phases(grille, "lot4", [f"lot{n}" for n in range(1, 6)])[0]["du_lot"] is False


def test_un_lot_en_titre_range_les_lignes_qui_le_suivent(lire):
    grille = lire(*tableau([("LOT 1 - VOIRIE",), ("Décapage", (1, 2, NOIR)), ("Enrobés", (3, 4, NOIR)), ("LOT 2 - PAYSAGE",), ("Semis", (5, 5, NOIR)), ("Clôtures", (6, 7, NOIR))]))
    assert _phases(grille, "lot2")[1] == [("Semis", 1, 1), ("Clôtures", 2, 2)]


def test_les_semaines_passent_la_nouvelle_annee(lire):
    grille = lire(*tableau([("Travaux du lot 1", (1, 9, NOIR)), ("Travaux du lot 2", (2, 3, NOIR))], semaines=[*range(47, 54), *range(1, 6)],
                           mois=[("nov-26", 0), ("déc-26", 3), ("janv-27", 8)]))
    assert grille["lundi"] == "2026-11-16"
    assert _phases(grille, "lot1")[0]["fin"] == "2027-01-22"


@pytest.mark.parametrize("mois", [[("févr-27", 0)], [("févr-27", 0), ("mai-27", 4)], [("févr-27", 0), ("mars-28", 4)], [("févr", 0), ("mars", 4)]],
                         ids=["un seul", "décalés", "deux années", "sans l'année"])
def test_des_mois_qui_ne_tombent_pas_sur_ces_semaines_ne_donnent_pas_de_dates(lire, mois):
    grille = lire(*tableau([("Travaux du lot 1", (1, 5, NOIR)), ("Travaux du lot 2", (2, 3, NOIR))], mois=mois))
    assert grille["lundi"] is None and len(grille["taches"]) == 2


DEUX_LOTS = [("Travaux du lot 1", (1, 5, NOIR)), ("Travaux du lot 2", (2, 3, NOIR))]


@pytest.mark.parametrize("dessin", [
    tableau(DEUX_LOTS, prefixe="", mois=[("Mars 2027", 3)]),                                                 # les jours d'un mois
    tableau(DEUX_LOTS, prefixe="", mois=[], entete=[("Mois", 250, HAUT - 5)]),                                 # des mois numérotés
    tableau(DEUX_LOTS, semaines=range(5, 9)),                                                                 # trop court pour être sûr
    tableau([(nom, (a + 0.5, b, c)) for nom, (a, b, c) in DEUX_LOTS]),                                         # des barres entre deux colonnes
    tableau([(nom, (a, b, BLANC)) for nom, (a, b, _) in DEUX_LOTS]),                                           # rien de colorié
    tableau([(f"Tâche {'abcdefgh'[k]}", *([(1, 2, NOIR)] if k < 3 else [])) for k in range(8)]),               # le reste est tracé autrement
    tableau([("", (1, 5, NOIR)), ("", (2, 3, NOIR))]),                                                        # des barres sans nom
    ([("Lot 1 Gros œuvre", 50, 100), ("Lot 2 Façades", 50, 120), ("sept. oct. nov. déc.", 200, 80)], [(200, 95, 400, 105, NOIR)], []),
], ids=["jours", "mois", "quatre semaines", "entre deux", "blanc", "à moitié", "sans nom", "à main levée"])
def test_au_moindre_doute_rien_ne_se_lit(lire, dessin):
    assert lire(*dessin) is None


def test_des_conges_sur_toute_la_hauteur_ne_sont_les_travaux_de_personne(lire):
    lignes = [(f"Lot {n} travaux", (n, n + 1, NOIR)) for n in range(1, 7)]
    seules, avec = lire(*tableau(lignes)), lire(*tableau(lignes, bandes=[(9, ROUGE)]))
    assert avec["taches"] == seules["taches"]
    morceaux = [(_x(9), HAUT + k * LIGNE, _x(10), HAUT + (k + 1) * LIGNE, ROUGE) for k in range(6)]     # la même bande, une case par ligne
    textes, cases, traits = tableau(lignes)
    assert lire(textes, cases + morceaux, traits)["taches"] == seules["taches"]
    partielle = (_x(9), HAUT, _x(10), HAUT + 4 * LIGNE, ROUGE)                                          # fusionnée sur quatre lignes : pas une tâche
    noms = [(f"Lot {n} travaux", (n % 6, n % 6 + 1, NOIR)) for n in range(1, 11)]
    textes, cases, traits = tableau(noms)
    assert lire(textes, [*cases, partielle], traits)["taches"] == lire(textes, cases, traits)["taches"]


def test_une_ligne_sans_lot_n_est_pas_donnee_au_lot_d_au_dessus(lire):
    lignes = [("Constat", (0, 0, NOIR)), ("Bordures", (2, 3, NOIR)), ("Voirie", (1, 8, NOIR)), ("Contrôle de l'acheteur", (4, 5, NOIR))]
    grille = lire(*tableau(lignes, groupes=[("Lot 1", 1, 2)]))
    assert _phases(grille, "lot1")[1] == [("Voirie", 1, 8), ("Bordures", 2, 2)]


def par_mois(lignes, parts=2, premier=0, prefixe="M", eclats=()):
    """Dix mois du chantier numérotés, coupés en `parts` cases ; une ligne = (nom, (premier mois, dernier mois non compris)…). Chaque case vide
    est remplie d'une teinte transparente, comme les écrit Pages."""
    textes = [(f"{prefixe}{premier + k}", GAUCHE + 20 + 40 * k - 2.6 * len(prefixe), HAUT - 5) for k in range(10)]
    cases, traits = [*eclats], [(120, HAUT - 0.5, GAUCHE + 400, HAUT + 0.5)]
    for i, (nom, *barres) in enumerate(lignes):
        y = HAUT + i * LIGNE
        textes.append((nom, 122, y + 11))
        traits.append((120, y + LIGNE - 0.5, GAUCHE + 400, y + LIGNE + 0.5))
        for k in range(10 * parts):
            pleine = any(debut <= premier + k / parts < fin for debut, fin in barres)
            cases.append((GAUCHE + 40 * k / parts, y, GAUCHE + 40 * (k + 1) / parts, y + LIGNE, BLEU if pleine else (k % 200, 80, 40, 0)))
    return textes, cases, traits


CHANTIER = [("Préparation", (1, 2)), ("LOT 1 - Voirie",), ("Réseaux", (2, 3.5)), ("Enrobés", (8, 9)), ("Clôtures et plantations", (3, 3.5), (8.5, 10)),
            ("LOT 2 - Paysage",), ("Semis", (4, 4.5), (5, 6)), ("OPR, tous les lots",), ("Réception", (9, 10))]


def test_une_colonne_par_mois_du_chantier(lire):
    grille = lire(*par_mois(CHANTIER))
    assert (grille["mois"][:4], grille["mois"][-1], len(grille["mois"])) == ([0.0, 0.5, 1.0, 1.5], 10.0, 21)
    lu, phases = _phases(grille, "lot1")
    # Les réseaux partent au début du mois 2, soit la neuvième semaine. Les clôtures puis, cinq mois plus tard, les plantations : deux passages,
    # chacun à sa place.
    assert phases == [("Réseaux", 1, 6), ("Clôtures et plantations", 5, 2), ("Enrobés", 27, 4), ("Clôtures et plantations", 29, 6)]
    assert (lu["debut"], lu["fin"], lu["numeros"], lu["mois"], lu["semaines"]) == (None, None, None, [2, 9], 34)
    lu, phases = _phases(grille, "lot2")
    assert (phases, lu["mois"]) == ([("Semis", 1, 9)], [4, 5])                 # quinze jours d'arrêt : le même passage ; la réception est à tous


@pytest.mark.parametrize("parts,prefixe", [(1, "M"), (4, "M"), (2, "Mois "), (4, "mois M")])
def test_le_mois_se_coupe_comme_ses_cases(lire, parts, prefixe):
    grille = lire(*par_mois([("Lot 1 Voirie", (2, 4)), ("Lot 2 Paysage", (4, 4 + 1 / parts))], parts, 1, prefixe))
    assert _phases(grille, "lot2")[0]["mois"] == [4, 4]
    assert [(grille["mois"][t["debut"]], grille["mois"][t["fin"] + 1]) for t in grille["taches"]] == [(2, 4), (4, 4 + 1 / parts)]


def test_un_tampon_pose_sur_la_grille_ne_change_rien(lire):
    eclats = [(_x(k), HAUT + LIGNE * 2 + 3, _x(k + 1), HAUT + LIGNE * 2 + 6, GRIS) for k in range(8, 14)] + [(140, HAUT + 34, 142, HAUT + 44, GRIS)]
    eclats += [(GAUCHE + 17 * k, HAUT + LIGNE * 4 + 3, GAUCHE + 17 * k + 13, HAUT + LIGNE * 4 + 6, GRIS) for k in range(6)]
    textes, cases, traits = par_mois(CHANTIER, eclats=eclats)
    deux_lignes = ("humides et secs", 122, HAUT + LIGNE * 2 + 15)
    jambage = (GAUCHE - 12, HAUT + LIGNE * 2 + 9.5, GAUCHE - 1, HAUT + LIGNE * 2 + 10.5)                 # d'une lettre du tampon, dans la colonne des noms
    propres, blanches, bordures = par_mois(CHANTIER)
    lue = lire([*propres, deux_lignes], blanches, bordures)
    assert lire([*textes, deux_lignes], cases, [*traits, jambage]) == lue and lue["taches"][1]["nom"] == "Réseaux humides et secs"


def test_des_mois_que_les_cases_ne_suivent_pas_ne_se_lisent_pas(lire):
    textes, _, traits = par_mois(CHANTIER)
    # Des barres au jour près, comme en trace un logiciel de planning.
    decalees = [(GAUCHE + 40 * k + 11 * k % 40, HAUT + k * LIGNE, GAUCHE + 40 * k + 11 * k % 40 + 23, HAUT + (k + 1) * LIGNE, BLEU) for k in range(9)]
    assert lire(textes, decalees, traits) is None


def test_des_mois_qui_ne_se_suivent_pas_ne_se_lisent_pas(lire):
    textes, cases, traits = par_mois([("Voirie", (0, 2)), ("Semis", (1, 3))])
    deux_fois = [(f"M{int(nom[1:]) % 5}", *place) if nom[1:].isdigit() else (nom, *place) for nom, *place in textes]
    assert lire(deux_fois, cases, traits) is None                                                       # M0 à M4, puis M0 à M4
    ecartes = [(nom, x + 60 * (nom[1:].isdigit() and int(nom[1:]) > 4), y) for nom, x, y in textes]
    assert lire(ecartes, cases, traits) is None                                                         # des colonnes sans numéro au milieu


def test_deux_grilles_ou_un_fichier_illisible_ne_se_lisent_pas(lire, tmp_path):
    assert lire(*PAR_GROUPE, pages=2) is None
    (abime := tmp_path / "abime.pdf").write_bytes(b"%PDF-1.4 rien")
    assert planning_dessine.lire_fichier(str(abime)) is None


def test_un_dessin_demesure_se_refuse_vite(lire):
    textes, cases, traits = PAR_GROUPE
    depart = time.perf_counter()
    assert lire(textes, cases * 600, traits) is None
    assert lire(textes, cases, traits * 500) is None
    assert lire([(str(k % 60), 20 + k % 40 * 20, 20 + k // 40 * 9) for k in range(2_000)], cases * 100, traits * 100) is None
    assert time.perf_counter() - depart < 10


# ─── Laissé dans son tableur ─────────────────────────────────────────────────

BLEU_XL, BLANC_XL, FOND_DU_THEME = "FF9BC2E6", "FFFFFFFF", Color(theme=0)


@pytest.fixture
def classeur(tmp_path):
    def _classeur(lignes, coloriees, fusions=(), onglets=1, cache=False):
        """`coloriees` : {(ligne, première colonne, dernière colonne): couleur}, numérotées depuis 1 comme dans un tableur."""
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for n in range(onglets):
            feuille = wb.create_sheet(f"Feuil{n}")
            for ligne in lignes:
                feuille.append(ligne)
            for (ligne, de, a), couleur in coloriees.items():
                for colonne in range(de, a + 1):
                    feuille.cell(ligne, colonne).fill = PatternFill("solid", fgColor=couleur)
            for zone in fusions:
                feuille.merge_cells(zone)
            if cache:
                feuille.sheet_state = "hidden"
        if cache:
            wb.create_sheet("Vide")
        wb.save(chemin := tmp_path / "planning.xlsx")
        return planning_tableur.lire_fichier(str(chemin))
    return _classeur


ENTETE = [None, None, *(f"S{n}" for n in range(9, 19))]


def test_le_meme_planning_dans_son_tableur(classeur):
    mois = [None, None, datetime(2027, 3, 1), None, None, None, "avr-27"]
    grille = classeur([mois, ENTETE, ["Lot 1 VRD", "Terrassements"], [None, "Réseaux"], [None, "Enrobés"], ["Lot 2 Paysage", "Semis"], [None, "Clôtures"]],
                      {(3, 3, 5): BLEU_XL, (4, 5, 6): BLEU_XL, (5, 7, 7): BLEU_XL, (6, 8, 8): BLEU_XL, (6, 9, 12): BLANC_XL, (7, 8, 12): BLEU_XL,
                       (4, 7, 12): FOND_DU_THEME}, fusions=["A3:A5", "A6:A7", "C1:F1", "G1:L1"])
    assert (grille["semaines"], grille["lundi"]) == (list(range(9, 19)), "2027-03-01")
    lu, phases = _phases(grille, "lot1")
    assert (lu["debut"], lu["fin"], phases) == ("2027-03-01", "2027-04-02", [("Terrassements", 1, 3), ("Réseaux", 3, 2), ("Enrobés", 5, 1)])
    assert _phases(grille, "lot2")[1] == [("Semis", 1, 1), ("Clôtures", 1, 5)]


def test_un_repere_de_la_couleur_de_sa_barre_devant_chaque_tache(classeur):
    """Vu sur un vrai dossier : « P1 | Dalle » a la couleur de sa barre, et la dernière colonne de noms touche la grille."""
    lignes = [ENTETE, *([f"P{n}", f"Tronçon {n}"] for n in range(1, 5))]
    coloriees = {(n + 1, de, a): f"FF00{n}{n}00" for n in range(1, 5) for de, a in ((1, 2), (n + 3, n + 4))}
    assert [(t["nom"], t["groupe"], t["debut"], t["fin"]) for t in classeur(lignes, coloriees)["taches"]] == [
        (f"P{n} Tronçon {n}", "", n, n + 1) for n in range(1, 5)]


def test_semaine_en_toutes_lettres_un_onglet_cache_et_deux_onglets(classeur):
    entete, lignes = [None, *(f"Semaine {n:02}" for n in range(1, 9))], [["Pose"], ["Dépose"]]
    coloriees = {(2, 3, 4): BLEU_XL, (3, 5, 6): BLEU_XL}
    assert [t["nom"] for t in classeur([entete, *lignes], coloriees)["taches"]] == ["Pose", "Dépose"]
    assert classeur([entete, *lignes], coloriees, cache=True) is None
    assert classeur([entete, *lignes], coloriees, onglets=2) is None


# ─── Une colonne par jour ────────────────────────────────────────────────────

JAUNE_XL, VERT_XL, ROUGE_XL = "FFFFFF00", "FF92D050", "FFFF0000"


def calendrier(lundis, noms, lettres="LMMJV", semaines=None, sans_quantieme=(), annee="27", vide_apres=()):
    """Les lignes d'un planning au jour : mois, « Semaine 26 », « L M M J V », quantièmes, puis un nom par ligne. `vide_apres` : les semaines
    suivies d'une colonne vide."""
    mois, numeros, jours, quantiemes = [None], [None], [None], [None]
    for k, lundi in enumerate(map(date.fromisoformat, lundis)):
        mois += [f"{'Mars Avril Mai Juin Juillet'.split()[lundi.month - 3]} {annee}".strip(), *[None] * (len(lettres) - 1)]
        numeros += [f"Semaine {(semaines or {}).get(k, lundi.isocalendar()[1]):02}", *[None] * (len(lettres) - 1)]
        jours += list(lettres)
        quantiemes += [None if k in sans_quantieme else (lundi + timedelta(days=j)).day for j in range(len(lettres))]
        if k in vide_apres:
            for ligne in (mois, numeros, jours, quantiemes):
                ligne.append(None)
    return [mois, numeros, jours, quantiemes, *([nom] for nom in noms)]


LUNDIS = ["2027-05-31", "2027-06-07", "2027-06-14", "2027-06-21", "2027-06-28", "2027-07-05"]
NOMS = ["OS de démarrage", "Lot 1 / Mobilier", "Amphi A", "Amphi B", "Lot 2 / Peinture", "Lot 3 / Sols", "Réception"]
# Lignes 5 à 11 ; colonne 2 = lundi 31 mai. En jaune, sur toute la hauteur : pas d'intervention possible. Le nom a la couleur de sa barre.
COLORIEES = {**{(n, 17, 19): JAUNE_XL for n in range(5, 12)}, **{(n, 30, 30): ROUGE_XL for n in range(5, 12)},
             (7, 2, 6): BLEU_XL, (8, 7, 16): BLEU_XL, (9, 1, 1): VERT_XL, (9, 25, 29): VERT_XL, (10, 26, 27): BLEU_XL, (11, 1, 1): ROUGE_XL}


def _dates(grille):
    return grille and [(t["groupe"], t["nom"], grille["jours"][t["debut"]], grille["jours"][t["fin"]]) for t in grille["taches"]]


def test_un_planning_au_jour_dit_les_jours_du_lot(classeur):
    grille = classeur(calendrier(LUNDIS, NOMS), COLORIEES)
    assert _dates(grille) == [
        ("Lot 1 / Mobilier", "Amphi A", "2027-05-31", "2027-06-04"), ("Lot 1 / Mobilier", "Amphi B", "2027-06-07", "2027-06-18"),
        ("", "Lot 2 / Peinture", "2027-07-01", "2027-07-07"), ("", "Lot 3 / Sols", "2027-07-02", "2027-07-05"), ("Lot 3 / Sols", "Réception", "2027-07-08", "2027-07-08")]
    lu, phases = _phases(grille, "lot2", ("lot1", "lot2", "lot3"))
    assert (lu["debut"], lu["fin"], lu["semaines"], lu["du_lot"], lu["numeros"], phases) == (
        "2027-07-01", "2027-07-07", 1, True, None, [("Lot 2 / Peinture", 1, 2)])


def test_une_semaine_sautee_mal_numerotee_ou_sans_quantieme(classeur):
    """Vu sur un vrai planning : deux mois séparés par une colonne vide, une semaine au mauvais numéro, des semaines sans leurs jours."""
    sautee = ["2027-03-15", *LUNDIS[1:]]
    grille = classeur(calendrier(sautee, NOMS[1:5], semaines={0: 17}, sans_quantieme=(0, 3), vide_apres=(0,)), {(5 + k, 2, a): BLEU_XL for k, a in ((1, 12), (2, 25), (3, 20))})
    assert [d[2:] for d in _dates(grille)] == [("2027-06-07", "2027-06-11"), ("2027-06-07", "2027-06-30"), ("2027-06-07", "2027-06-23")]
    assert grille["jours"][:7] == [None] * 6 + ["2027-06-07"]
    au_bord = classeur(calendrier(LUNDIS, NOMS[1:5], sans_quantieme=(0, 5)), {(5 + k, 2, 31): BLEU_XL for k in range(3)})
    assert {d[2:] for d in _dates(au_bord)} == {("2027-05-31", "2027-07-09")}               # elles se suivent : leurs numéros suffisent


@pytest.mark.parametrize("options", [
    {"annee": ""}, {"annee": "28"}, {"semaines": {0: 30, 1: 31, 2: 32}}, {"sans_quantieme": range(6)}, {"lettres": "ABCDE"},
], ids=["sans année", "une autre année", "des numéros démentis", "sans quantième", "pas des jours"])
def test_des_jours_que_rien_ne_confirme_ne_se_datent_pas(classeur, options):
    assert classeur(calendrier(LUNDIS, NOMS, **options), COLORIEES) is None


def test_sept_jours_par_semaine_et_le_meme_dessin_en_pdf(lire, classeur):
    sept = calendrier(LUNDIS, ["Lot 1 Gros œuvre", "Lot 2 Peinture"], lettres="LMMJVSD")
    assert [d[2:] for d in _dates(classeur(sept, {(5, 2, 14): BLEU_XL, (6, 37, 40): VERT_XL}))] == [("2027-05-31", "2027-06-12"), ("2027-07-05", "2027-07-08")]
    pas, haut = 12, 60
    textes = [(str(v), (300 if x else 20) + (x - 1) * pas * (x > 0) + 2, haut + 14 * y) for y, ligne in enumerate(sept) for x, v in enumerate(ligne) if v is not None]
    bas = [haut + 14 * y + 4 for y in range(3, 6)]
    traits = [(20, y - 0.5, 300 + 42 * pas, y + 0.5) for y in bas]
    cases = [(300 + de * pas, y + 1, 300 + a * pas, y + 13, couleur) for y, de, a, couleur in ((bas[0], 0, 13, BLEU), (bas[1], 35, 39, ROUGE))]
    assert _dates(lire(textes, cases, traits)) == [("", "Lot 1 Gros œuvre", "2027-05-31", "2027-06-12"), ("", "Lot 2 Peinture", "2027-07-05", "2027-07-08")]


def test_un_tableur_abime_ou_demesure_ne_se_lit_pas(classeur, tmp_path):
    (abime := tmp_path / "abime.xlsx").write_bytes(b"PK rien")
    assert planning_tableur.lire_fichier(str(abime)) is None
    depart = time.perf_counter()
    assert classeur([["x"] * 250] * 900, {(1, 1, 250): BLEU_XL}) is None
    assert time.perf_counter() - depart < 10


# ─── L'écran « Rédiger » ─────────────────────────────────────────────────────

@pytest.fixture
def deposes(tmp_path, monkeypatch):
    from services import file_storage
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path)
    planning_acheteur._grille.cache_clear()

    def _deposer(pid, nom, octets):
        chemin = tmp_path / "projects" / pid / nom
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(octets)
    yield _deposer
    planning_acheteur._grille.cache_clear()


def test_l_ecran_recoit_les_travaux_du_lot_ouvert(client, db_session, test_org, deposes, monkeypatch):
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Lot 1 VRD\nLot 2 Paysage", ["all"], False))
    deposes(pid, "Planning.pdf", pdf_dessin(*PAR_GROUPE))
    lu = _lu(client, pid)
    assert (lu["debut"], lu["fin"], [p["nom"] for p in lu["phases"]]) == ("2027-03-15", "2027-04-09", ["Substrat et nivellement", "Plantations"])
    def relu(_chemin):
        pytest.fail("lu une seconde fois")
    monkeypatch.setattr(planning_dessine, "lire_fichier", relu)
    assert _lu(client, pid) == lu


def test_l_ecran_lit_aussi_le_tableur(client, db_session, test_org, deposes, tmp_path, classeur):
    assert classeur([ENTETE, ["Lot 1", "Réseaux"], ["Lot 2", "Clôtures"]], {(2, 3, 5): BLEU_XL, (3, 6, 8): BLEU_XL})
    pid = _ao(db_session, test_org.id, ("Planning.xlsx", "planning", "Lot 1\tRéseaux\nLot 2\tClôtures", ["all"], False))
    deposes(pid, "Planning.xlsx", (tmp_path / "planning.xlsx").read_bytes())
    lu = _lu(client, pid)
    assert (lu["numeros"], lu["semaines"], lu["du_lot"]) == ([12, 14], 3, True)


def test_un_planning_qui_ecrit_ses_dates_ne_se_regarde_pas(client, db_session, test_org, deposes, monkeypatch):
    monkeypatch.setattr(planning_dessine, "lire_fichier", lambda _chemin: pytest.fail("cases lues pour rien"))
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Lot 2 01/03/27 30/04/27", ["all"], False))
    deposes(pid, "Planning.pdf", pdf_dessin(*PAR_GROUPE))
    assert _lu(client, pid)["debut"] == "2027-03-01"


def test_une_lecture_qui_n_aboutit_pas_laisse_le_planning_a_ouvrir_et_se_retente(client, db_session, test_org, deposes, monkeypatch):
    def echoue(*_a, **_k):
        raise TravailPdfiumEchoue("attente")
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Lot 1\nLot 2", ["all"], False))
    deposes(pid, "Planning.pdf", pdf_dessin(*PAR_GROUPE))
    with monkeypatch.context() as m:
        m.setattr(extraction_processus, "lire_hors_api", echoue)
        assert _lu(client, pid)["semaines"] is None
    assert _lu(client, pid)["semaines"] == 4


def test_aucune_connexion_n_est_tenue_pendant_la_lecture(client, db_session, test_org, test_user, deposes, monkeypatch):
    from database import engine
    pid, tenues, lire_vraiment = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Lot 1\nLot 2", ["all"], False)), [], planning_dessine.lire_fichier
    deposes(pid, "Planning.pdf", pdf_dessin(*PAR_GROUPE))
    _liberer_la_session_du_test(db_session, test_user)
    monkeypatch.setattr(planning_dessine, "lire_fichier", lambda chemin: tenues.append(engine.pool.checkedout()) or lire_vraiment(chemin))
    assert _lu(client, pid)["semaines"] == 4 and tenues == [0]


def test_la_redaction_recoit_les_semaines_et_non_les_etiquettes(tmp_path, deposes, monkeypatch):
    from services.ai.memoire_dossier import texte_du_dossier

    def piece(nom, octets, texte="S5 S6 Terrassements Réseaux", type_="planning"):
        deposes("p", nom, octets)
        return SimpleNamespace(id=nom, type=type_, file_name=nom, file_url=f"/uploads/projects/p/{nom}", pdf_preview_url=None, extracted_text=texte,
                               is_user_completed=False, related_lots=["all"])

    def dit(*pieces):
        return texte_du_dossier(list(pieces), plannings={p.id: lu for p in pieces if (lu := planning_acheteur.texte_dessine(p))})

    dessin = pdf_dessin(*PAR_GROUPE)
    assert dit(piece("Planning.pdf", dessin)) == (
        "=== PLANNING DE L'ACHETEUR — Planning.pdf ===\nRelevé sur les cases coloriées de son tableau, en semaines (S5 commence le lundi 01/02/2027) :\n"
        "- Notification des entreprises : S5\n- Lot 1 VRD, Installation de chantier : S7\n- Lot 1 VRD, Terrassements : S8 à S10\n- Lot 1 VRD, Réseaux : S10 à S11\n"
        "- Lot 2 Paysage, Substrat et nivellement : S11\n- Lot 2 Paysage, Plantations : S12 à S14")
    assert "(numérotées par l'acheteur, sans date)" in dit(piece("Sans année.pdf", pdf_dessin(*tableau(DEUX_LOTS, mois=[]))))
    assert "Terrassements 01/03/27 12/03/27" in dit(piece("Daté.pdf", dessin, "Terrassements 01/03/27 12/03/27 " * 9))        # il les écrit lui-même
    assert "S5 S6" in dit(piece("Plan.pdf", dessin, "S5 S6 " * 90, "plan"))
    assert "PIÈCES DU DOSSIER QUE TU N'AS PAS" in dit(piece("Image.pdf", pdf_texte(["Lot 1"])))
    assert ("en mois du chantier numérotés par l'acheteur, sans date :\n- Préparation : M1 (1 mois)\n- LOT 1 - Voirie, Réseaux : M2 à M3 (1,5 mois)\n- LOT 1 - Voirie, Enrobés : M8 (1 mois)\n"
            in dit(piece("Par mois.pdf", pdf_dessin(*par_mois(CHANTIER)))))
    monkeypatch.setattr(planning_acheteur, "cases_coloriees", lambda _p: {
        "jours": ["2027-07-01", None, "2027-07-05"], "semaines": [], "lundi": None, "taches": [{"nom": "Peinture", "groupe": "Lot 2", "debut": 0, "fin": 2}]})
    assert "une colonne par jour :\n- Lot 2, Peinture : du 01/07/2027 au 05/07/2027" in dit(piece("Au jour.pdf", dessin))


def test_un_planning_sans_fichier_ou_sans_grille_se_dit_a_ouvrir(client, db_session, test_org, deposes):
    pid = _ao(db_session, test_org.id, ("Planning.pdf", "planning", "Lot 1\nLot 2", ["all"], False))
    assert _lu(client, pid)["semaines"] is None                 # plus sur le disque
    deposes(pid, "Planning.pdf", pdf_texte(["Lot 1\nLot 2"]))
    lu = _lu(client, pid)
    assert (lu["semaines"], lu["phases"], lu["source"]["document"]) == (None, [], "Planning.pdf")
