"""La trame que le règlement écrit sous les sous-critères qu'il note (``services/trame_des_notes.py``), et la limite de pages d'une de ses parties.
Texte inventé, de la forme d'un vrai règlement de réseau d'assainissement (janvier 2027)."""
import pytest

from services import plan_chapitres as pc
from services.ai.memoire_appels import consigne_de_longueur
from services.limite_pages import avec_celle_du_tout, limite_de_pages, limite_par_chapitre, pour_ces_chapitres
from services.longueur_redaction import Longueur
from services.trame_des_notes import lire

NOMS = ["Les moyens humains dédiés au chantier", "Les moyens matériels dédiés au chantier", "Le planning", "Réduction des émissions de GES",
        "Gestion des déchets et recyclage", "Préservation du milieu environnant"]
EN_TETE = "Règlement de Consultation\nDate de mise à jour : 24/03/2026\nRC – 2026-12 – Renouvellement du réseau, rue des Tilleuls\n"
TRAME = (
    f"{EN_TETE}B – Détail du mémoire technique\nCe document comprendra toutes justifications suivant la trame ci-dessous :\nTECHNIQUE :\n"
    "MOYENS HUMAINS DÉDIÉS AU CHANTIER\nOrganigramme\nConducteur de travaux identifié\n"
    f"MOYENS MATÉRIELS DÉDIÉS AU CHANTIER\nListe du matériel principal : terrassement, blindage, compactage, levage, découpe, signalisation\nMatériels de détection des réseaux\n{EN_TETE}"
    "Page 8/15\nGestion des risques réseaux : repérage, marquage-piquetage, prévention des\ndommages aux réseaux\n"
    "PLANNING\nPlanning détaillé et lisible\nAdéquation moyens / délai\nENVIRONNEMENT :\n"
    "Réduction des émissions de gaz à effet de serre\nÉmissions estimées pendant l’exécution du marché\nMoyens avec mesures chiffrées pour réduire les émissions\n"
    "Gestion des déchets et recyclage\nOrganisation du tri et du stockage des déchets\n"
    "Préservation du milieu environnant des travaux\nPrévention des fuites et pollutions accidentelles\nIl n’est pas demandé ici un paragraphe RSE mais des informations concrètes\n"
    "adaptées au dossier.\nPartie limitée à 2 pages dans le mémoire (maximum annexes comprises). Le corps du texte doit\nêtre rédigé en « Arial ».\n---------\n"
    f"Le mémoire technique du candidat doit être limité à 25 pages maximum annexes comprises.\n{EN_TETE}")
NOTATION = "Critères\n" + "".join(f"{nom}\n{n} points\n" for n, nom in enumerate(NOMS, 3)) + "Prix\n50 points\n"
CRITERES = [
    {"nom": "Valeur technique", "poids": 40, "sous_criteres": [{"nom": nom, "poids": n} for n, nom in enumerate(NOMS[:3], 3)]},
    {"nom": "Valeur environnementale", "poids": 10, "sous_criteres": [{"nom": nom, "poids": 2} for nom in NOMS[3:]]},
    {"nom": "Prix", "poids": 50, "sous_criteres": []},
]


def _liste(*textes, criteres=CRITERES, lot=None):
    return pc.liste_des_notes(criteres, [{"texte": t, "source": {"type": "champ", "document": "RC.pdf", "page": None}} for t in textes], lot)


def _limite(liste, *textes):
    du_tout = limite_de_pages([{"texte": t, "source": {"type": "champ", "document": "RC.pdf", "page": None}} for t in textes])
    return avec_celle_du_tout(limite_par_chapitre(liste["parties"], pc.titre_court, liste["ensembles"]), du_tout)


def test_les_lignes_sous_chaque_titre_sont_ses_points():
    lue = lire(NOMS, TRAME)
    assert lue.points == [
        ["Organigramme", "Conducteur de travaux identifié"],
        ["Liste du matériel principal : terrassement, blindage, compactage, levage, découpe, signalisation", "Matériels de détection des réseaux",
         "Gestion des risques réseaux : repérage, marquage-piquetage, prévention des dommages aux réseaux"],
        ["Planning détaillé et lisible", "Adéquation moyens / délai"],                         # ni « ENVIRONNEMENT : », ni l'en-tête de la page suivante
        ["Émissions estimées pendant l’exécution du marché", "Moyens avec mesures chiffrées pour réduire les émissions"],
        ["Organisation du tri et du stockage des déchets"],
        ["Prévention des fuites et pollutions accidentelles"]]
    assert lue.titres[0] == "MOYENS HUMAINS DÉDIÉS AU CHANTIER" and lue.titres[3] == "Réduction des émissions de gaz à effet de serre"
    assert {k: ligne[:28] for k, ligne in lue.fin.items()} == {5: "Partie limitée à 2 pages dan"}


@pytest.mark.parametrize("texte", [
    NOTATION,                                                                                  # des points entre les titres, aucune ligne
    "\n".join(NOMS),
    TRAME.replace("PLANNING\n", "").replace("Gestion des déchets et recyclage\n", ""),         # quatre titres sur six
    "".join(f"{nom}\nLe candidat décrira ici ce qu'il propose.\n" for nom in NOMS),            # des phrases
    "".join(f"{nom}\n{'Les dispositions prises pour ce chantier, ' * 5}\n" for nom in NOMS),
    "".join(f"{nom}\nUn point\n" for nom in reversed(NOMS)),                                   # un autre ordre : d'autres titres
    "".join(f"{nom}\nUn point\n{'ligne de texte courant\n' * 60}" for nom in NOMS),
    "",
], ids=["notation", "titres-seuls", "titres-absents", "phrases", "longs", "ordre", "eloignes", "vide"])
def test_dans_le_doute_pas_de_trame(texte):
    assert lire(NOMS, texte) is None


def test_deux_titres_ne_font_pas_une_trame():
    assert lire(NOMS[:2], TRAME) is None


def test_un_reglement_piege_ne_ralentit_pas():
    import time
    debut = time.perf_counter()
    lire(NOMS, "Gestion des déchets et recyclage\n" * 30_000)
    lire(NOMS, "x " * 400_000)
    assert time.perf_counter() - debut < 4


def test_la_trame_detaille_les_chapitres_sans_en_faire_des_parties():
    liste = _liste(NOTATION + TRAME)
    planning = liste["parties"][2]
    assert planning["details"] == "- Planning détaillé et lisible\n- Adéquation moyens / délai" and planning["source"]["extrait"] == "PLANNING"
    assert not any(p["sous"] for p in liste["parties"]), "deux lignes sur un même planning ne font pas deux parties"
    assert [p["id"] for p in liste["parties"]] == [p["id"] for p in _liste(NOTATION)["parties"]]
    assert _liste(NOTATION)["ensembles"] == [] and not any(p["details"] for p in _liste(NOTATION)["parties"])


def test_des_puces_sous_un_titre_gardent_la_main():
    a_puces = TRAME.replace("Organigramme\nConducteur de travaux identifié", "- Organigramme\n- Conducteur de travaux identifié")
    liste = _liste(a_puces)
    assert [s["libelle"] for s in liste["parties"][0]["sous"]] == ["Organigramme", "Conducteur de travaux identifié"] and liste["ensembles"] == []


def test_un_point_d_un_autre_lot_n_est_pas_demande():
    texte = TRAME.replace("Adéquation moyens / délai", "Pour le lot 2 : coupures d'eau")
    assert _liste(texte, lot="lot1")["parties"][2]["details"] == "- Planning détaillé et lisible"
    assert "coupures" in _liste(texte, lot="lot2")["parties"][2]["details"]


def test_la_limite_d_une_partie_borne_ses_chapitres_ensemble_et_le_memoire_garde_la_sienne():
    liste = _liste(TRAME)
    ids = [p["id"] for p in liste["parties"]]
    limite = _limite(liste, TRAME)
    assert limite["pages"] == limite["en_tout"]["pages"] == 25
    assert limite["chapitres"] == [{"id": ids[3], "nom": "Valeur environnementale", "pages": 2, "avec": ids[4:]}]
    [fichier] = limite["fichiers"]
    assert fichier["chapitres"] == ids[3:] and fichier["avec"] == ["annexes"]
    assert fichier["source"]["extrait"] == "Partie limitée à 2 pages dans le mémoire (maximum annexes comprises)."
    consigne = consigne_de_longueur(Longueur(limite, {}))
    assert consigne.startswith("2 pages au plus pour l'ensemble des 3 chapitres de « Valeur environnementale » ; 25 pages au plus pour tout le mémoire, annexes comprises.")
    reste = pour_ces_chapitres(limite, [ids[0], ids[4], ids[5]])
    assert reste["chapitres"] == [{"id": ids[4], "nom": "Valeur environnementale", "pages": 2, "avec": [ids[5]]}] and reste["pages"] == 25
    assert pour_ces_chapitres(limite, [ids[0]]) == limite["en_tout"]


@pytest.mark.parametrize("avant, apres, nom, rangs", [
    ("Partie limitée à 2 pages", "Ce chapitre est limité à 2 pages", "Préservation du milieu environnant", [5]),
    ("Partie limitée à 2 pages", "Critère limité à 2 pages", "Valeur environnementale", [3, 4, 5]),
    ("Adéquation moyens / délai", "Partie limitée à 1 page", "Planning", [2]),
    ("Adéquation moyens / délai", "Partie limitée à 15 pages", "Valeur technique", [0, 1, 2]),
    ("Conducteur de travaux identifié", "Partie limitée à 1 page", "Moyens humains dédiés au chantier", [0]),     # pas le dernier titre du critère : lui seul
])
def test_ce_que_borne_la_ligne(avant, apres, nom, rangs):
    texte = TRAME.replace(avant, apres)
    if "Partie limitée à 2 pages" in texte:
        texte = texte.replace("Partie limitée à 2 pages dans le mémoire (maximum annexes comprises). ", "")
    liste = _liste(texte)
    [dite] = limite_par_chapitre(liste["parties"], pc.titre_court, liste["ensembles"])["chapitres"]
    assert (dite["nom"], [dite["id"], *dite["avec"]]) == (nom, [liste["parties"][k]["id"] for k in rangs])


def test_un_chapitre_deja_limite_garde_sa_limite():
    """« Préservation du milieu », « 1 page maximum » dessous, puis « Partie limitée à 2 pages » sous tout le critère : une seule des deux s'applique."""
    liste = _liste(TRAME)
    borne = {**liste["parties"][4], "details": "1 page maximum"}
    parties = [*liste["parties"][:4], borne, *liste["parties"][5:]]
    chapitres = limite_par_chapitre(parties, pc.titre_court, liste["ensembles"])["chapitres"]
    assert [(c["id"], c["pages"], c["avec"]) for c in chapitres] == [(borne["id"], 1, [])]


@pytest.mark.parametrize("ligne", ["Le CV du conducteur tient en 1 page maximum", "Le mémoire est limité à 30 pages", "Partie limitée à quelques lignes"])
def test_une_autre_longueur_ne_borne_pas_la_partie(ligne):
    liste = _liste(TRAME.replace("Partie limitée à 2 pages dans le mémoire (maximum annexes comprises).", f"{ligne}."))
    assert limite_par_chapitre(liste["parties"], pc.titre_court, liste["ensembles"]) is None
