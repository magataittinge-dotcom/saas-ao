"""Article du RC qui porte un passage (bloc 9, tranche 4) — RC inventés, jamais de texte réel."""
import pytest

from services.rc_article import LecteurRc, article_avant

RC = """RÈGLEMENT DE LA CONSULTATION
Commune de Valdoie-sur-Mer

ARTICLE 4 – Contenu du dossier
Le dossier comprend les pièces suivantes.

Article 5.2 : Présentation des candidatures
Les candidats remettent les formulaires DC1 et DC2.
Les formulaires doivent être signés par une personne habilitée à engager l'entreprise.
1. Un extrait Kbis de moins de trois mois
2. Une attestation d'assurance

6.1 Jugement des offres
Les offres sont jugées selon les critères pondérés ci-dessous.
"""


def test_cite_l_article_qui_precede_le_passage():
    assert article_avant(RC, "Les formulaires doivent être signés par une personne habilitée") \
        == "Article 5.2 — Présentation des candidatures"


def test_numero_a_points_sans_mot_article():
    assert article_avant(RC, "Les offres sont jugées selon les critères pondérés") \
        == "Article 6.1 — Jugement des offres"


CCAP = """1.4 - Dispositions générales
1-4.2 – Dispositions applicables en cas d’intervenants étrangers
Une attestation sur l'honneur indique si le titulaire emploie des salariés étrangers.
2-1- Pièces particulières
L'acte d'engagement et ses annexes éventuelles.
3.2 -Décomposition en tranches :
Le marché ne comporte qu'une tranche ferme.
05-53 82 81 80 est le numéro de la mairie.
12-2026 Mois d'établissement des prix, comme il est dit plus haut.
05-53-82-81-80 Mairie
2026-49 Délibération du conseil
Les candidats la joignent aux heures ouvrables.
"""


@pytest.mark.parametrize("extrait, article", [
    ("Une attestation sur l'honneur indique si le titulaire", "Article 1-4.2 — Dispositions applicables en cas d'intervenants étrangers"),
    ("L'acte d'engagement et ses annexes éventuelles", "Article 2-1 — Pièces particulières"),
    ("Le marché ne comporte qu'une tranche ferme", "Article 3.2 — Décomposition en tranches"),
    ("Les candidats la joignent aux heures ouvrables", "Article 3.2 — Décomposition en tranches"),
    ("comme il est dit plus haut", "Article 3.2 — Décomposition en tranches"),        # ni un téléphone ni une date ne font un article
])
def test_les_articles_d_un_ccap_se_numerotent_aussi_avec_des_tirets(extrait, article):
    """« 8-5.3 » n'était pas reconnu : le passage se citait sous le dernier article à points, plusieurs pages plus haut."""
    assert article_avant(CCAP, extrait) == article


def test_un_element_de_liste_n_est_pas_un_article():
    assert article_avant(RC, "Une attestation d'assurance") == "Article 5.2 — Présentation des candidatures"


def test_premier_article_et_accents_ou_casse_indifferents():
    assert article_avant(RC, "LE DOSSIER COMPREND LES PIECES SUIVANTES") == "Article 4 — Contenu du dossier"


def test_aucun_intitule_avant_le_passage_ou_extrait_introuvable():
    assert article_avant(RC, "Commune de Valdoie-sur-Mer, maître de l'ouvrage") is None
    assert article_avant(RC, "Un passage qui n'existe pas du tout dans ce texte") is None
    assert article_avant(None, "x" * 30) is None and article_avant(RC, None) is None
    assert article_avant(RC, "trop court") is None


REGLEMENT = """2.3 – Variantes........................... 6
4.3 - Confidentialité..................... 10
5 - Contenu du dossier.................... 11
6 - Présentation des offres............... 12
8.2 - Attribution des marchés ............ 17
2.3 – Variantes
Aucune variante n'est admise dans la consultation.
4.3 - Confidentialité
Les candidats respectent les mesures de sécurité du site.
5 - Contenu du dossier
L'acte d'engagement (AE) et ses annexes sont fournis :
1 - Une clause de confidentialité signée par le titulaire
6 - Présentation des offres
Une traduction en français accompagne les pièces étrangères.
8.2 - Attribution des marchés
2.1 - Méthodologie d'exécution en site occupé
2.3 – Qualité des fournitures jugée sur les fiches techniques
Chaque candidat se verra attribuer une note globale sur 100.
"""


@pytest.mark.parametrize("extrait, article", [
    ("Aucune variante n'est admise", "Article 2.3 — Variantes"),
    ("L'acte d'engagement (AE) et ses annexes sont fournis", "Article 5 — Contenu du dossier"),
    ("Une clause de confidentialité signée par le titulaire", "Article 5 — Contenu du dossier"),            # un élément de liste, absent du sommaire
    ("Une traduction en français accompagne", "Article 6 — Présentation des offres"),
    ("Chaque candidat se verra attribuer une note", "Article 8.2 — Attribution des marchés")])
def test_un_article_sans_sous_numero_se_reconnait_au_sommaire_et_un_critere_n_en_est_pas_un(extrait, article):
    assert article_avant(REGLEMENT, extrait) == article


def test_une_annexe_qui_repart_a_un_garde_ses_articles():
    texte = "1.1 Objet\nLa présente consultation porte sur la halle.\n1.2 Durée\nDix semaines en tout.\nANNEXE\n1.1 Accès au site\nLe badge.\n1.2 Horaires du site\nDe sept à dix-sept heures."
    assert article_avant(texte, "De sept à dix-sept heures") == "Article 1.2 — Horaires du site"



def test_un_numero_mal_lu_ne_cache_pas_les_articles_suivants():
    """Un scan lit « 11.11 » pour « 11.1.1 » ; une citation d'article ouvre une ligne."""
    texte = ("11.1 Candidature\nLes pièces de la candidature.\n11.11 Renseignements\nLe candidat donne son identité.\n11.1.2 Présentation\nLe DUME remplace les formulaires.\n"
             "article 13.2.3\nle titulaire avise le maître d'œuvre.\n11.2 Offre\nLe mémoire et son planning détaillé.")
    assert article_avant(texte, "Le DUME remplace les formulaires") == "Article 11.1.2 — Présentation"
    assert article_avant(texte, "Le mémoire et son planning détaillé") == "Article 11.2 — Offre"


def test_un_sommaire_qui_numerote_les_articles_autrement_garde_leur_numero():
    texte = "6. ARTICLE 5 – DELAIS ........... 4\n6. ARTICLE 5 – DELAIS\nLes travaux durent dix semaines."
    assert article_avant(texte, "Les travaux durent dix semaines") == "Article 5 — DELAIS"


DEUX_FOIS = """SOMMAIRE
4.3 - Confidentialité ....................................................10
5 - Contenu du dossier de consultation..........................................................................................
6.1 - Documents à produire................
4.3 - Confidentialité
Les candidats respectent l'obligation de confidentialité.
5 - Contenu du dossier de consultation
Le dossier contient les pièces suivantes :
- L'attestation de visite facultative
- L'acte d'engagement (AE) et ses annexes :
o annexe 1 : clause de confidentialité
6.1 - Documents à produire
Pièces de l'offre :
Libellés Signature
L'acte d'engagement (AE) et ses annexes Oui
La décomposition du prix global et forfaitaire Non
"""


def test_un_extrait_ecrit_deux_fois_se_lit_la_ou_l_ecran_le_montre():
    """Le règlement liste l'acte d'engagement dans le dossier remis, puis dans l'offre à rendre."""
    lecteur, extrait = LecteurRc(DEUX_FOIS), "L'acte d'engagement (AE) et ses annexes"
    offre = {"avant": "Libellés Signature", "passage": extrait, "apres": "Oui La décomposition du prix"}
    assert lecteur.article_avant(extrait, offre) == "Article 6.1 — Documents à produire"
    assert lecteur.phrase(extrait, 300, offre) == (extrait, "oui")
    remis = {"avant": "- L'attestation de visite facultative -", "passage": extrait, "apres": ": o annexe 1"}
    assert lecteur.article_avant(extrait, remis) == "Article 5 — Contenu du dossier de consultation"
    # Sans citation, ou avec une citation d'ailleurs : comme avant, le premier qui l'écrit ainsi.
    assert {lecteur.article_avant(extrait), lecteur.article_avant(extrait, {"avant": "Sans rapport", "apres": ""})} == {
        "Article 5 — Contenu du dossier de consultation"}


def test_un_sommaire_dont_les_pages_n_ont_pas_ete_lues_annonce_quand_meme_les_articles():
    assert article_avant(DEUX_FOIS, "Le dossier contient les pièces suivantes") == "Article 5 — Contenu du dossier de consultation"


NUMEROTE_PAR_WORD = """SOMMAIRE
ARTICLE 1 - OBJET DE LA CONSULTATION\t4
1.1 - Objet de la consultation\t4
5.4 - Documents constitutifs de la candidature\t7
5.5 - Documents constitutifs de l’offre\t8
6.2 - Copie de sauvegarde\t10
9.2 - Juridiction compétente\t13
Copie de sauvegarde
Le présent règlement compte quatorze pages.
OBJET DE LA CONSULTATION
Objet de la consultation :
Le marché a pour objet un vestiaire.
Documents constitutifs de la candidature
Chaque candidat produit un dossier complet comprenant les pièces suivantes datées et signées :
pièce 1 : les pouvoirs du signataire ;
Documents constitutifs de l'offre
le bordereau des prix complété ;
Copie de sauvegarde
Elle porte la mention :
COPIE DE SAUVEGARDE
Travaux d'un vestiaire.
"""


@pytest.mark.parametrize("extrait, article", [
    ("Le présent règlement compte quatorze pages", None),               # entre le sommaire et le premier article
    ("Le marché a pour objet un vestiaire", "Article 1.1 — Objet de la consultation"),
    ("pièce 1 : les pouvoirs du signataire", "Article 5.4 — Documents constitutifs de la candidature"),
    ("le bordereau des prix complété", "Article 5.5 — Documents constitutifs de l'offre"),
    ("Travaux d'un vestiaire", "Article 6.2 — Copie de sauvegarde"),
    ("9.2 - Juridiction compétente", "Article 9.2 — Juridiction compétente 13"),        # un passage du sommaire lui-même
])
def test_des_articles_que_word_numerote_seul_prennent_leur_numero_au_sommaire(extrait, article):
    assert article_avant(NUMEROTE_PAR_WORD, extrait) == article


def test_la_signature_des_pieces_de_la_candidature_ne_vaut_pas_pour_l_offre():
    lecteur = LecteurRc(NUMEROTE_PAR_WORD)
    assert "datées et signées" in lecteur.signature_d_ensemble("pièce 1 : les pouvoirs du signataire")
    assert lecteur.signature_d_ensemble("le bordereau des prix complété") is None


# Vu sur un vrai règlement d'hôpital : la numérotation automatique du premier rang et l'espace après « 11.2 » se perdent dans le PDF.
SANS_LEUR_NUMERO = """SOMMAIRE
OBJET DE LA CONSULTATION ................................ 2
FORME DU MARCHE ................................ 2
2.1 CARACTERISTIQUES ................................ 2
2.2 DUREE ................................ 2
DOCUMENTS DE CANDIDATURE A REMETTRE ................................ 3
CONTENU DES OFFRES ................................ 4
4.1 DISPOSITIONS GENERALES ................................ 4
4.2 ELEMENTS CONSTITUTIFS DE L’OFFRE ................................ 4
Objet de la consultation
Le marché porte sur le dévoiement des réseaux.
Forme du marché
2.1Caractéristiques
Le marché est ordinaire.
2.2Durée
Quatre mois en tout.
Documents de candidature à remettre
Tout candidat devra produire un formulaire de candidature.
Contenu des offres
4.1Dispositions générales
La langue française est la seule autorisée.
4.2Eléments constitutifs de l’offre
Le mémoire technique et son planning.
"""


@pytest.mark.parametrize("extrait, article", [
    ("Le marché porte sur le dévoiement des réseaux", "Article 1 — Objet de la consultation"),
    ("Quatre mois en tout", "Article 2.2 — Durée"),
    ("Tout candidat devra produire un formulaire", "Article 3 — Documents de candidature à remettre"),
    ("Le mémoire technique et son planning", "Article 4.2 — Eléments constitutifs de l'offre")])
def test_les_numeros_perdus_du_premier_rang_se_comptent_au_sommaire(extrait, article):
    assert article_avant(SANS_LEUR_NUMERO, extrait) == article


def test_un_compte_que_le_sommaire_dement_ne_numerote_rien():
    faux = SANS_LEUR_NUMERO.replace("FORME DU MARCHE ................................ 2\n", "FORME DU MARCHE\n", 1)      # un titre lu sans sa page
    assert article_avant(faux, "Tout candidat devra produire un formulaire") == "Article 2.2 — Durée"
    assert article_avant(faux, "Le mémoire technique et son planning") == "Article 4.2 — Eléments constitutifs de l'offre"


def test_un_nombre_colle_a_une_unite_n_ouvre_pas_un_article():
    texte = "3.1 Portique\nLe portique tient la charge.\n3.2T de charge utile\n3.5KVA\nLa charge se vérifie."
    assert article_avant(texte, "La charge se vérifie") == "Article 3.1 — Portique"


def test_un_tableau_qui_finit_par_des_nombres_n_est_pas_un_sommaire():
    texte = "2.1 Remise des plis\nLes plis sont déposés en ligne.\n2.2 Prix\t40\n2.3 Délai\t60\nChaque note est sur vingt points."
    assert article_avant(texte, "Chaque note est sur vingt points") == "Article 2.3 — Délai 60"


def test_un_article_dont_le_corps_ecrit_le_numero_ne_se_reprend_pas_a_son_titre_seul():
    texte = ("1.1 - Objet de la consultation\t4\n5.4 - Documents de la candidature\t7\n6.2 - Copie de sauvegarde\t10\n9.2 - Juridiction compétente\t13\n"
             "1.1 - Objet de la consultation\nUn vestiaire.\n5.4 - Documents de la candidature\nLe DC1.\n6.2 - Copie de sauvegarde\nElle porte :\n"
             "Objet de la consultation :\nLe nom du candidat est écrit dessous.")
    assert article_avant(texte, "Le nom du candidat est écrit dessous") == "Article 6.2 — Copie de sauvegarde"


SOUS_CRITERES = """ARTICLE 5 — ANALYSE DES PLIS
5.1. Critères de sélection des candidatures
Les candidatures sont examinées.
5.2. Critères de choix de l'offre
1- Valeur technique 40
1.1 Méthodologie d'exécution :
1.2 Moyens humains et matériels 10
1.3 Techniques et fiches produits :
- Fiches techniques des produits
2- Respect du planning 10
- Transmission du planning d'exécution signé par l'entreprise
ARTICLE 6 — AUTRES RENSEIGNEMENTS
Les questions se posent sur le profil d'acheteur.
"""


def test_les_sous_criteres_numerotes_ne_sont_pas_des_articles():
    """« Article 1.3 — Techniques et fiches produits » était dit source du planning, écrit à l'article 5.2, deux sous-critères plus bas."""
    assert article_avant(SOUS_CRITERES, "Transmission du planning d'exécution signé par l'entreprise") == "Article 5.2 — Critères de choix de l'offre"
    assert article_avant(SOUS_CRITERES, "Les questions se posent sur le profil d'acheteur") == "Article 6 — AUTRES RENSEIGNEMENTS"


def test_une_annexe_numerotee_garde_ses_articles():
    """Elle repart à 1.1 et rien ne reprend la suite d'avant ; celle qui a plus d'articles que le règlement ne la reprend pas non plus."""
    annexe = "ARTICLE 2 — DÉPÔT DES PLIS\nLe pli est déposé.\nANNEXE\n1.1 Objet de l'annexe\nElle décrit le site.\n1.2 Accès\n2.1 Horaires\n3.1 Sécurité\nLe port du casque est obligatoire.\n"
    assert article_avant(annexe, "Elle décrit le site") == "Article 1.1 — Objet de l'annexe"
    assert article_avant(annexe, "Le port du casque est obligatoire") == "Article 3.1 — Sécurité"


def test_un_mot_qui_finit_par_n_finit_aussi_la_phrase():
    """« …à l'attribution. » passait pour l'abrègement « n. » : la phrase suivante était lue avec elle."""
    from services.listes_texte import Texte
    from services.rc_article import phrase_entiere

    def dite(texte: str, mot: str) -> str:
        return phrase_entiere(Texte(texte), texte.index(mot), texte.index(mot) + len(mot))[0].strip()

    deux = "Si les options sont retenues, elles le seront à l'attribution.\nVous devez chiffrer ces options dès la consultation. Le prix compte."
    assert dite(deux, "chiffrer") == "Vous devez chiffrer ces options dès la consultation."
    assert dite(deux, "retenues") == "Si les options sont retenues, elles le seront à l'attribution."
    assert dite("Le mémoire suit l'annexe n. 3 du règlement. Il compte vingt pages.", "suit") == "Le mémoire suit l'annexe n. 3 du règlement."
