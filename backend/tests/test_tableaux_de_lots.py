"""Les lots d'un règlement se trouvent sans IA, quel que soit le titre de leur tableau.

« N° du lot | Désignation » ou « Lot | Corps d'état » ne donnaient aucun lot, ou le premier seul ; « Lot 1 », son nom à la ligne d'en
dessous, aucun non plus, puisqu'un lot sans nom ne s'affiche pas. L'appel à l'IA qui devait rattraper cela ne recevait que les trois
lignes qui suivent le mot « lot ».

Textes inventés, aux formes vues dans de vrais règlements."""
import time

import pytest

from services import lot_detector as LD
from services.ai.lot_fallback import collect_lot_excerpts

RC = "RÈGLEMENT DE LA CONSULTATION\nArticle 1 – Objet\nRéfection de l'école\nArticle 2 – Allotissement\n"
SUITE = "\nArticle 3 – Durée\nLe délai est de 6 mois.\nArticle 4 – Variantes\nElles sont interdites.\n"
LOTS = [("01", "Gros œuvre"), ("02", "Charpente, couverture"), ("03", "Plomberie, chauffage")]
NOMS = [f"Lot {n} — {nom}" for n, nom in LOTS]


def noms(texte: str, type_: str = "rc") -> list[str]:
    return [d.nom for d in LD._detect_lots_from_rc_text(RC + texte + SUITE, type_)]


ENTETES = [
    "N° lot|Désignation", "N° du lot|Désignation", "N° de lot|Libellé", "N° des lots|Désignation des lots", "N° du lot|Intitulé du lot", "N°Lot|Description",
    "Numéro de lot|Désignation des travaux", "N° DU LOT|DÉSIGNATION DES TRAVAUX", "N°|Désignation du lot", "N°|Intitulé des lots", "Réf.|Lot",
    "Lot|Désignation", "Lots|Corps d’état", "Lot|Corps d'état", "LOT|TRAVAUX", "Lot(s)|Nature des travaux", "Lot n°|Dénomination", "Lot|Objet", "Lot|Intitulé|CPV",
    "Désignation|Lot",
]


@pytest.mark.parametrize("entete", ENTETES)
@pytest.mark.parametrize("separateur", ["\t", " "], ids=["Word", "PDF"])
def test_une_rangee_par_ligne(entete, separateur):
    assert noms("\n".join([entete.replace("|", separateur), *(f"{n}{separateur}{nom}" for n, nom in LOTS)])) == NOMS


@pytest.mark.parametrize("entete", ENTETES)
def test_une_cellule_par_ligne(entete):
    assert noms("\n".join([entete.replace("|", "\n"), *(f"{n}\n{nom}" for n, nom in LOTS)])) == NOMS


@pytest.mark.parametrize("texte", [
    "N°\nde lot\nDésignation\n01 Gros œuvre\n02 Charpente, couverture\n03 Plomberie, chauffage",                                  # un en-tête coupé par sa colonne
    "Lot CPV Désignation\n01 45223220-4 Gros œuvre\n02 45261000 Charpente, couverture\n03 CPV 45330000-9 Plomberie, chauffage",      # une colonne avant l'intitulé
    "Lot\tMontant estimé HT\tDésignation\n01\t120 000 € HT\tGros œuvre\n02\t45 000,50 €\tCharpente, couverture\n03\t9 000 euros\tPlomberie, chauffage",
    # Le tableau reprend en haut de la page suivante, sous son en-tête
    "N° du lot Désignation\n01 Gros œuvre\nVille des Grèbes\nRèglement de la consultation\nPage 3 sur 9\nN° du lot Désignation\n02 Charpente, couverture\n03 Plomberie, chauffage",
    # Le tableau des visites, plus loin, ne cite qu'une partie des lots
    "N° du lot Désignation\n01 Gros œuvre\n02 Charpente, couverture\n03 Plomberie, chauffage\nArticle 6\nLe site se visite.\nAvant le 3 mars.\nLot Désignation\n02 Charpente (toiture)\n03 Chaufferie",
])
def test_un_tableau_comme_on_les_trouve(texte):
    if "Page 3" in texte:       # une seule rangée sur la première page : elle suit bien un en-tête de tableau, mais deux lots font une liste
        texte = texte.replace("01 Gros œuvre\n", "01 Gros œuvre\n02 Charpente, couverture\n", 1)
    assert noms(texte) == NOMS


def test_deux_lots_font_une_liste_mais_pas_deux_articles():
    assert noms("LOT\nINTITULÉ\n1\nVoirie\n2\nEspaces verts") == ["Lot 1 — Voirie", "Lot 2 — Espaces verts"]
    assert noms("LOT\nINTITULÉ\n4\nVoirie\n5\nEspaces verts") == []


@pytest.mark.parametrize("texte", [
    "SOMMAIRE\n2 Allotissement – liste des lots\n3 Durée du marché\n4 Variantes",
    "SOMMAIRE\n2.1 Liste des lots ........ 4\n3 Durée du marché ........ 5\n4 Variantes ........ 6",
    "Lots désignés plus bas.\n3 exemplaires sont remis.\n12 jours de délai.",
    "Lot travaux : les pièces du marché sont, dans l'ordre :\n1 Acte d'engagement\n2 CCAP\n3 CCTP",
])
def test_un_sommaire_n_est_pas_un_tableau(texte):
    """Le lot 3 s'appelait « Durée du marché »."""
    assert noms(texte) == []
    assert noms(texte + "\nLot 1 : Gros œuvre\nLot 2 : Charpente") == ["Lot 1 — Gros œuvre", "Lot 2 — Charpente"]


# ─── La liste sous la phrase qui l'annonce ───────────────────────────────────

@pytest.mark.parametrize("annonce", ["Les travaux sont répartis en 3 lots :", "Le marché est divisé en trois (3) lots désignés ci-dessous", "Le marché comporte 3 lots",
                                     "Les travaux, d'une durée de six mois, sont décomposés en\n3 lots :", "Le marché est alloti en 3 lots :\nN° Désignation"])
@pytest.mark.parametrize("rangee", ["{n} - {nom}", "{n}. {nom}", "{n}) {nom}", "• {n} : {nom}", "{n}\t{nom}", "{n}\n{nom}"])
def test_autant_de_lignes_que_la_phrase_annonce_de_lots(annonce, rangee):
    assert noms("\n".join([annonce, *(rangee.format(n=n, nom=nom) for n, nom in LOTS)])) == NOMS


@pytest.mark.parametrize("texte", [
    "Le marché est divisé en 2 lots. Les critères sont :\n1. Prix des prestations\n2. Valeur technique",       # la phrase ne finit pas sur les lots
    "Pour les 2 lots, les critères sont :\n1. Prix des prestations\n2. Valeur technique",
    "Les critères de chacun des lots :\n1. Prix des prestations\n2. Valeur technique",                       # aucun nombre
    "Le marché est divisé en 3 lots\n1. Objet\n2. Durée\n3. Variantes\n4. Délai",                            # une ligne de trop
    "Le marché est divisé en 3 lots\n1. Objet\n2. Durée",                                                   # une de moins
    "Le marché est divisé en 2 lots\n4. Durée\n5. Variantes",
])
def test_une_autre_liste_ne_nomme_pas_les_lots(texte):
    assert noms(texte) == []


# ─── « Lot 1 », et son nom à la ligne ────────────────────────────────────────

@pytest.mark.parametrize("modele", ["Lot {n}\n{nom}", "LOT N° {n} :\n{nom}", "- Lot {n} –\n{nom}", "Lot\n{n}\n{nom}", "Lot n°\n{n}\n{nom}\n45 000 €", "Lot {n}\n\n: {nom}",
                                    "Lot numéro {n} : {nom}", "Lot {n} ({nom})", "Lot {n} “{nom}”"])
def test_un_nom_sous_son_numero(modele):
    assert noms("\n".join(modele.format(n=n, nom=nom) for n, nom in LOTS)) == NOMS


def test_un_nom_en_capitales_sans_accents():
    """« DESAMIANTAGE » s'ouvre comme « des »."""
    assert noms("Lot 1\nDESAMIANTAGE\nLot 2\nDEMOLITION") == ["Lot 1 — DESAMIANTAGE", "Lot 2 — DEMOLITION"]
    assert noms("- Lot Desamiantage\n- Lot Demolition") == ["Lot — Desamiantage", "Lot — Demolition"]


def test_un_nom_a_la_ligne_reste_entier():
    assert noms("Lot 1\nDémolition – Gros œuvre –\nCarrelage\nLot 2\nCharpente")[0] == "Lot 1 — Démolition – Gros œuvre – Carrelage"


@pytest.mark.parametrize("texte", [
    "Lot 1\nVisite obligatoire\nLot 2\nVisite conseillée", "Lot 1\nMontant estimé : 12 000 €\nLot 2\nMontant estimé : 14 000 €", "Lot 1\nOui\nLot 2\nNon",
    "Lot 1\nAttestation à joindre\nLot 2\nAttestation à joindre",                                        # le même texte sous chacun : une autre colonne
    "Lot 1\nLes candidats visitent le site.\nLot 2\nIls sont prévenus.\nLot 3\nmardi",
    "Lot 1\nGros œuvre",                                                                                # un seul : une phrase coupée par la marge
])
def test_ce_qui_suit_un_numero_n_est_pas_toujours_son_nom(texte):
    assert not any("—" in nom for nom in noms(texte))


def test_hors_d_un_reglement_le_nom_n_est_pas_a_la_ligne():
    """Un avis d'attribution donne l'entreprise retenue sous chaque lot."""
    avis = "Avis d'attribution\nLot 1\nSARL Untel\nLot 2\nEntreprise Dupont et fils\n"
    assert [d.nom for d in LD._detect_lots_from_rc_text(avis, "autre")] == ["Lot 1", "Lot 2"]


def test_un_titre_l_emporte_sur_une_phrase():
    """Le lot 1 s'appelait « Doit être terminé avant le lot 2 »."""
    attendus = ["Lot 1 — Gros œuvre", "Lot 2 — Charpente"]
    assert noms("Le lot 1 doit être terminé avant le lot 2.\nLot 1 : Gros œuvre\nLot 2 : Charpente") == attendus
    assert noms("LOT 1\nVisite obligatoire\nLot 1 Gros œuvre\nLot 2 Charpente\nLot 2 : visite conseillée") == attendus
    assert noms("Lot 1\nTerrassement\nLot 2\nCharpente\nLot 1 : Gros œuvre") == attendus
    assert noms("Lot 1 : 12 000 €\nLot 2 : 14 000 €\nLot 1 : Gros œuvre\nLot 2 : Charpente") == attendus
    assert noms("Le lot 1 commence.\nLot 1\nGros œuvre\nLot 2\nCharpente") == attendus
    # sans titre, la première phrase, comme avant ; un premier titre n'est pas remplacé
    assert noms("Le lot 1 gros œuvre commence.\nLe lot 1 finit.")[0] == "Lot 1 — Gros œuvre commence"
    assert noms("Lot 1 “GROS ŒUVRE”\nLot 2 “CHARPENTE”\n9h00 Lot 1 - Gros œuvre")[0] == "Lot 1 — GROS ŒUVRE"
    assert noms("Lot 3 : Portes\nLot 3 et 4 : Menuiseries") == ["Lot 3 — Portes", "Lot 4 — Menuiseries"]


def test_la_nomenclature_n_est_pas_le_nom_du_lot():
    """Vu sur un marché d'entretien : « 507110000-2 Services de réparation… » s'affichait à la place de « Courant fort », et le code
    mal recopié d'un autre (sept chiffres) à la place de « Faux plafonds »."""
    codes = ("Lot 1 : 507110000-2 Services d'entretien d'installations électriques\nLot 2 : 44115200-1 – Matériel de plomberie/4330000-9 "
             "Travaux\nLot 3 et 4 : 5421152-4 – Installation de cloisons /44112310-4 – Cloisons\n")
    vrais = "LOT 1: COURANT FORT 400 000 € HT\nLOT 2: PLOMBERIE 500 000 € HT\nLOT 3: FAUX PLAFONDS\nLOT 4: MACONNERIE\n"
    assert noms(codes + vrais) == ["Lot 1 — COURANT FORT", "Lot 2 — PLOMBERIE", "Lot 3 — FAUX PLAFONDS", "Lot 4 — MACONNERIE"]
    # le même titre, écrit plus loin avec ses accents
    assert noms(codes + vrais + "- Lot 4 : Maçonnerie\n- Lot 3 : Portes")[2:] == ["Lot 3 — FAUX PLAFONDS", "Lot 4 — Maçonnerie"]
    # le dossier ne les nomme nulle part ailleurs : le libellé de la nomenclature, sans son code
    assert noms(codes) == ["Lot 1 — Services d'entretien d'installations électriques", "Lot 2 — Matériel de plomberie",
                           "Lot 3 — Installation de cloisons", "Lot 4 — Installation de cloisons"]


def test_un_numero_de_page_n_est_pas_un_nom():
    assert noms("Critères de jugement, lot n°1 : ............ 11\nCritères, lot n°2 : ............ 12\nLot 1 Peinture\nLot 2 Sols") == [
        "Lot 1 — Peinture", "Lot 2 — Sols"]


def test_un_titre_qui_finit_par_le_mot_lot_ne_numerote_pas():
    assert noms("N° Capacité économique et financière du candidat Lot\n1 Déclarations de banques\n2 Preuve d'une assurance") == []


# ─── Ce que l'IA reçoit quand rien n'est sûr, et le temps que cela prend ─────

def test_l_ia_recoit_la_liste_entiere():
    metiers = [f"Métier {i}" for i in range(1, 13)]
    for entete in ("N° du lot\nCorps d'état", "Les travaux sont répartis en douze lots :"):
        extraits = collect_lot_excerpts({"RC.pdf": RC + "\n".join([entete, *(f"{metier}\n{i}" for i, metier in enumerate(metiers, 1))]) + SUITE + "Fin\n" * 60})
        assert all(metier in extraits for metier in metiers) and extraits.count("Fin") < 40


@pytest.mark.parametrize("ligne", ["Lot 1 : " * 240, "lot 1 " * 330, "\t" * 2000, "Lot\t" * 490, "N° du lot Désignation", "1 répartis en 3 lots", "Lot Annexe 3", "Lot 1 : Annexe 3 " * 110])
def test_un_reglement_piege_n_arrete_pas_le_serveur(ligne):
    """500 lignes « Lot 1 : Lot 1 : … » occupaient tout le serveur 34 secondes."""
    depart = time.perf_counter()
    noms((ligne + "\n") * 499)
    collect_lot_excerpts({"RC.pdf": (ligne + "\n") * 499})
    assert time.perf_counter() - depart < 5


def test_les_codes_cpv_ranges_sous_chaque_lot_ne_coupent_pas_le_tableau():
    """Une ligne par code sous le nom du lot : seul le premier lot restait."""
    tableau = ("Lot Désignation Code CPV\n01 Ventilation\n45331000-6 : Travaux d'installation de chauffage\n45331210-1 : Travaux de ventilation\n"
               "02 Mobilier de laboratoire\n39180000-7 : Mobilier de laboratoire\n03 Courants forts et faibles\n45311000-0 : Travaux de câblage\n")
    assert noms(tableau) == ["Lot 01 — Ventilation", "Lot 02 — Mobilier de laboratoire", "Lot 03 — Courants forts et faibles"]
    # le code entre le numéro et le nom
    assert noms("Lot 1\n45331210-1 : Travaux de ventilation\nCHAUFFAGE\nLot 2\n45261000-4 : Travaux de couverture\nTOITURE\n") == [
        "Lot 1 — CHAUFFAGE", "Lot 2 — TOITURE"]
