"""« voir 3.3 », dans le fichier de l'acheteur : son 3.3 n'est pas le nôtre."""
import pytest

from services import structure_memoire as sm
from services.renvois_memoire import dans_le_memoire, en_titres, numeros_de

TITRES = {"4": "« Réception »", "5": "« Déchets » du fichier « Annexe 3 »", "2.1": "« Encadrement »", "3.1": "« Planning »", "3.2": None, "3.3": "« Coordination »"}


@pytest.mark.parametrize("ecrit, lu", [
    ("Le calendrier figure au 3.1.", "Le calendrier figure dans « Planning »."),
    ("L'OPC arrête l'ordre de passage (voir 3.3).", "L'OPC arrête l'ordre de passage (voir « Coordination »)."),
    ("| Essais | Voir chapitre 4 |", "| Essais | Voir chapitre « Réception » |"),
    ("Les filières sont au chapitre 5.", "Les filières sont au chapitre « Déchets » du fichier « Annexe 3 »."),
    ("voir **3.1** et 3.3", "voir **« Planning »** et « Coordination »"),
    ("décrites en 3.1, 3.2 et 3.3 ;", "décrites dans « Planning », 3.2 et « Coordination » ;"),       # le cadre imprime 3.2
    ("« Planning du lot, rubrique 3.1 »", "« Planning du lot, rubrique “Planning” »"),
    ("au 2.1 du présent mémoire", "dans « Encadrement » du présent mémoire"),
    ("compatibles avec les accès (voir 4).", "compatibles avec les accès (voir « Réception »)."),                 # un chapitre, son seul numéro
    ("Leur articulation avec le calendrier figure au 4.", "Leur articulation avec le calendrier figure dans « Réception »."),
    ("Chaque produit du tableau 2.1 est présenté.", "Chaque produit du tableau « Encadrement » est présenté."),
    ("Les filières sont décrites au 5 ; le tri au 4.", "Les filières sont décrites dans « Déchets » du fichier « Annexe 3 » ; le tri au 4."),
])
def test_un_renvoi_dit_le_titre_de_la_partie(ecrit, lu):
    assert en_titres(ecrit, TITRES) == lu


@pytest.mark.parametrize("texte", [
    "au 2.1 du CCTP", "voir 2.1 et 3.3 du CCAP", "le CCTP, au 2.1, demande", "selon CCTP §2.1", "article 3.1", "chapitre 5 des Généralités",     # le dossier
    "en 4 jours", "en 5 semaines", "au 4 mars", "dans 4 mois", "en 2.1 m", "en 3.3 mm²", "au 3.10", "en 3.1.2", "lot 2.1", "en 2.15",        # des nombres
    "voir 4 exemples", "du 2 au 4.", "l'équipe passe de 2 à 4 puis au 5.", "décrit au 4 du CCTP", "détaillé en 5 semaines.", "voir 9.",        # pas un chapitre
    "voir 3.2", "voir 7.4", "voir 3.1 et 7.4", "le tableau 5 et le tableau 2.1 du CCTP",                                       # imprimé par le cadre, ou aucune partie du plan
])
def test_le_reste_ne_change_pas(texte):
    assert en_titres(texte, TITRES) == texte


def test_tous_les_textes_du_memoire_et_eux_seuls():
    contenu = {"preambule": "voir 3.1", "partie_a": {"references": "voir 3.3", "nombre": 3}, "_plan": {"parties": [{"titre": "voir 3.1"}]}}
    lu = dans_le_memoire(contenu, TITRES)
    assert lu == {**contenu, "preambule": "voir « Planning »", "partie_a": {"references": "voir « Coordination »", "nombre": 3}}
    assert dans_le_memoire(contenu, {"3.1": None}) is contenu


def test_les_numeros_d_un_chapitre_et_de_ses_parties():
    chapitre = sm.Chapitre("att", "2. Moyens. Humains", (sm.Section("partie_a", "references", "", "2. Moyens"), sm.Section("partie_a", "ajout_1", "2.1 Équipe dédiée", "x")))
    assert list(numeros_de(chapitre)) == [("2", "Moyens. Humains"), ("2.1", "Équipe dédiée")]

def test_la_sous_section_4_de_l_amiante_n_est_pas_un_renvoi():
    titres = {"4": "« Qualité »", "4.1": "« Programme »"}
    assert en_titres("Attestation amiante sous-section 4, opérateur de la sous-section 4.", titres) == "Attestation amiante sous-section 4, opérateur de la sous-section 4."
    assert en_titres("voir la sous-section 4.1, puis la section 4.", titres) == "voir la sous-section « Programme », puis la section « Qualité »."
