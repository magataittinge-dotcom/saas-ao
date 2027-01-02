"""Le type d'une pièce lu dans son texte (services/titre_de_piece.py), quand son nom ne le dit pas : « Lot 3 Façades.pdf », « Document1.pdf »
restaient « Autre », et l'analyse ne les lisait jamais.

Des premières pages inventées, dans les styles courants : « | » sépare les lignes, « ¶ » les pages."""
import io
import time
import zipfile
from datetime import timedelta

import pytest

import routers.projects as projects_mod
from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import ProjectDocument
from services.checklist_builder import generate_checklist_from_db
from services.titre_de_piece import PAGE, apres_lecture
from services.type_de_piece import d_apres_le_nom
from tests.pdf_fabrique import pdf_texte
from tests.test_depot_pieces_separees import PID, TROUVES, _ao, _attendre, _piece, disque, recherches  # noqa: F401

SANS_NOM = "Document1.pdf"
CORPS = ("Le présent document fixe les conditions dans lesquelles\nles entreprises remettent leur offre pour les travaux.\n"
         "Il est remis gratuitement.")


def _texte(pages: str) -> str:
    return PAGE.join(page.replace("|", "\n") + "\n" + CORPS for page in pages.split("¶"))


def _au_bord(*lignes: tuple[str, int]) -> str:
    """Un titre courant par page : (ligne, nombre de pages)."""
    pages = [ligne for ligne, n in lignes for _ in range(n)]
    return PAGE.join(f"{ligne.format(i)}\ntexte {i}\nsuite du texte\nencore {i}\net fin" for i, ligne in enumerate(pages, 1))


PREMIERES_PAGES = {
    "rc": """COMMUNE DE VALFLEURY|MARCHE PUBLIC DE TRAVAUX|REGLEMENT DE LA CONSULTATION|(R.C.)|Maître de l'ouvrage : Commune de Valfleury
        Règlement de la consultation|Procédure adaptée ouverte
        MARCHE PUBLIC DE TRAVAUX – REGLEMENT DE LA CONSULTATION
        Mairie de Valfleury|RÈGLEMENT DE|CONSULTATION|(RC)
        R.C.|REGLEMENT DE CONSULTATION
        REGLEMENT PARTICULIER DE LA CONSULTATION
        REGLEMENT DE L'APPEL D'OFFRES
        LETTRE DE CONSULTATION
        AVIS D'APPEL PUBLIC A LA CONCURRENCE|VALANT REGLEMENT DE LA CONSULTATION
        AAPC VALANT REGLEMENT DE CONSULTATION
        DOSSIER DE CONSULTATION DES ENTREPRISES|Règlement de la consultation|Réfection de la toiture du gymnase
        DCE - Règlement de consultation
        PIECE N°1 : REGLEMENT DE CONSULTATION
        Règlement de la Consultation des Entreprises (R.C.E)
        Règlement de la consultation – Réfection de la toiture du gymnase
        Consultation n° 2026-14|Règlement de la consultation n° 2026-14
        N° 2026-14 – REGLEMENT DE LA CONSULTATION – Page 1/12
        [ REGLEMENT DE LA CONSULTATION ]
        « Règlement de la consultation »
        a|b|c|d|e|f|g|h|i|j|k|l|m|n|o|p|q|r|s|t|u|v|w|x|REGLEMENT DE LA CONSULTATION
        Couverture¶REGLEMENT DE LA CONSULTATION""",
    "ccap": """CAHIER DES CLAUSES ADMINISTRATIVES|PARTICULIERES|(C.C.A.P.)
        CAHIER DES|CLAUSES ADMINISTRATIVES|PARTICULIERES
        C.C.A.P.
        CCAP n° 2026-05
        MARCHÉ DE TRAVAUX|Cahier des Clauses Administratives Particulières|Commun à tous les lots
        PIECE N° 3|CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES
        Marché de travaux n° 26-03|Cahier des clauses administratives particulières (CCAP)""",
    "cctp": """Réhabilitation de l'école|CAHIER DES CLAUSES TECHNIQUES PARTICULIERES|LOT N°3 – FACADES
        LOT N° 03|FACADES|C.C.T.P.
        CCTP LOT 3 : FACADES
        Lot n°03 - Façades – CCTP
        C.C.T.P LOT N°3
        CCTP_2026_LOT 3
        PHASE DCE|CCTP|Juin 2026
        REHABILITATION DU GYMNASE – DCE – CCTP
        Cahier des Clauses Techniques Particulières (CCTP) – Lot 2 : Gros œuvre
        PRESCRIPTIONS TECHNIQUES PARTICULIERES
        DESCRIPTIF DES TRAVAUX
        DEVIS DESCRIPTIF
        Notice descriptive des travaux""",
    "ccp": """CAHIER DES CLAUSES PARTICULIERES|(C.C.P.)
        CAHIER DES CLAUSES ADMINISTRATIVES ET TECHNIQUES PARTICULIERES|(CCATP)
        CAHIER DES CHARGES
        C.C.A.P. – C.C.T.P.
        CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES|ET|CAHIER DES CLAUSES TECHNIQUES PARTICULIERES
        Cahier des clauses particulières (CCP)|Valant acte d'engagement""",
    "acte_engagement_template": """MARCHES PUBLICS|ACTE D'ENGAGEMENT1|ATTRI1
        ACTE D’ENGAGEMENT (A.E.)
        Acte d'engagement - Lot n°2
        ACTE D'ENGAGEMENT|VALANT CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES""",
    "pieces_reunies": """REGLEMENT DE LA CONSULTATION¶suite¶CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES
        Page de garde¶REGLEMENT DE CONSULTATION¶suite¶suite¶suite¶suite¶suite¶suite¶CAHIER DES CLAUSES TECHNIQUES|PARTICULIERES
        REGLEMENT DE LA CONSULTATION¶ACTE D'ENGAGEMENT¶CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES¶CAHIER DES CLAUSES TECHNIQUES|PARTICULIERES""",
    "dc1_template": "MARCHES PUBLICS|LETTRE DE CANDIDATURE – HABILITATION DU MANDATAIRE|DC1",
    "dc2_template": "MARCHES PUBLICS|DECLARATION DU CANDIDAT INDIVIDUEL OU DU MEMBRE DU GROUPEMENT|DC2",
    "dpgf_template": """Lot 3|DECOMPOSITION DU PRIX GLOBAL ET FORFAITAIRE|(D.P.G.F.)|Désignation U Quantité
        DPGF - LOT N°2 - GROS OEUVRE|Désignation U Quantité
        Cadre de décomposition du prix global et forfaitaire|Lot 2""",
    "bpu_template": """BORDEREAU DES PRIX UNITAIRES
        BPU""",
    "dqe_template": "Détail quantitatif estimatif (DQE)",
    "attestation_visite_template": """ATTESTATION DE VISITE
        FICHE DE VISITE (à remettre avec l’offre)|Référence : 2026_043""",
    "additif": """ADDITIF N°1 AU|REGLEMENT DE LA CONSULTATION
        Commune de Valfleury|Réponses aux questions des candidats
        Report de la date limite de remise des offres
        AVIS RECTIFICATIF
        QUESTIONS / REPONSES
        15 janvier 2027 – Additif n°1
        Modification du dossier de consultation""",
    "diagnostic": """RAPPORT DE REPERAGE AMIANTE AVANT TRAVAUX
        Diagnostic amiante avant travaux""",
    "notice": "NOTICE DE SECURITE INCENDIE",
    "pgc_sps": "PLAN GENERAL DE COORDINATION|EN MATIERE DE SECURITE",
    "avis": """Avis de marché|Identification de l'acheteur|Règlement de la consultation : sur le profil d'acheteur
        AVIS D'APPEL PUBLIC A LA CONCURRENCE|Maître d'ouvrage|REGLEMENT DE LA CONSULTATION
        Commune de Valfleury|AVIS d’ATTRIBUTION""",
    "dc4_template": """Déclaration de sous-traitance|DC4|ACTE D'ENGAGEMENT
        DC4 – Déclaration de sous-traitance Réfection du parvis Page : 1 / 6""",
    "information": """CAHIER DES CLAUSES ADMINISTRATIVES GENERALES|APPLICABLES AUX MARCHES DE TRAVAUX
        BORDEREAU DES PIECES|1 Règlement de la consultation|2 Acte d'engagement|3 C.C.A.P.|4 C.C.T.P.
        Extension de l'école|LISTE DES LOTS|1 Gros œuvre|2 Peinture""",
    # Une liste, une phrase, une annexe, une pièce de l'entreprise : rien de sûr
    "autre": """LISTE DES PIECES A FOURNIR|1 Règlement de la consultation signé|2 Acte d'engagement
        Dossier de consultation des entreprises|Règlement de la consultation|Acte d'engagement|CCAP|CCTP
        Pièces du dossier|- Règlement de la consultation|- plan de masse
        Liste des candidats|REGLEMENT DE LA CONSULTATION
        Sommaire|REGLEMENT DE LA CONSULTATION........3|ACTE D'ENGAGEMENT........12
        Objet : règlement de la consultation|Madame, Monsieur,
        Madame, Monsieur,|Veuillez trouver ci-joint le|règlement de la consultation de l'opération citée en objet.
        Le cahier des clauses administratives particulières est joint.
        Compte rendu de visite|Le CCTP|et le règlement de la consultation seront modifiés.
        PROCES-VERBAL D'OUVERTURE DES PLIS|REGLEMENT DE LA CONSULTATION
        RAPPORT D'ANALYSE DES OFFRES|1. Objet de la consultation|2. Conditions de la consultation|3. Examen des candidatures|4. Critères de jugement|5. Présentation des offres
        CAHIER DES CLAUSES TECHNIQUES GENERALES|Fascicule 65
        CAHIER DES CHARGES BIM
        CAHIER DES CHARGES FONCTIONNEL DU SSI
        ANNEXE 3 AU CCTP|ETUDE THERMIQUE
        REGLEMENT DE VOIRIE
        REGLEMENT INTERIEUR DU CHANTIER
        DELIBERATION DU CONSEIL MUNICIPAL
        Programme de l'opération|1. Contexte|2. Besoins|3. Contraintes|4. Planning
        Mémoire technique|SARL Dupont, 25 salariés
        PRESENTATION DE L'ENTREPRISE|1. Moyens humains|2. Moyens matériels|3. Références|4. Organisation du chantier|5. Sécurité
        KBIS|Extrait d'immatriculation principale au registre du commerce et des sociétés
        Attestation d'assurance|Responsabilité civile décennale RC
        rapport¶suite¶suite¶suite¶suite¶suite¶suite¶CAHIER DES CLAUSES TECHNIQUES PARTICULIERES¶suite
        Madame, Monsieur,|Vous trouverez dans ce dossier :|CCTP ;|plans du lot 3 ;
        Programme de l'opération|1. Objet de la consultation|2. Contexte|3. Conditions de la consultation|4. Besoins
        SARL Négoce – DEVIS N° 24-118|CCTP Lot 3|Désignation
        Négoce de matériaux¶CONDITIONS DE VENTE|1. Dispositions générales|2. Prix|3. Pénalités de retard|4. Assurances|5. Résiliation
        CONTRAT DE SOUS-TRAITANCE|Marché public, CCAG-Travaux¶1. Pièces contractuelles|2. Prix|3. Avance|4. Retenue de garantie|5. Pénalités
        Avis Technique 7/16-1234|Isolation extérieure¶CAHIER DES PRESCRIPTIONS TECHNIQUES PARTICULIERES
        Compte rendu de visite|CCTP
        SARL Dupont|MEMOIRE TECHNIQUE¶1. Généralités|2. Installation de chantier|3. Nature des matériaux|4. Mise en œuvre|5. Contrôles et essais""",
}


@pytest.mark.parametrize("type_", PREMIERES_PAGES)
def test_le_titre_de_la_premiere_page_dit_le_type(type_):
    pages = [page.strip() for page in PREMIERES_PAGES[type_].splitlines()]
    assert {page: apres_lecture(SANS_NOM, "autre", _texte(page)) for page in pages} == dict.fromkeys(pages, type_)


@pytest.mark.parametrize("type_, texte", ids=lambda valeur: valeur.split("\n")[0], argvalues=[
    ("rc", _au_bord(("Réhabilitation de la salle – consultation 26-14 – VALFLEURY RC", 4))),
    ("ccap", _au_bord(("C.C.A.P. - Réhabilitation de l'école - Page {}/5", 5))),
    ("cctp", _au_bord(("Page de garde", 1), ("Bureau d'études CCTP – Lot n°9 Électricité – Extension", 5))),
    ("ccap", _au_bord(("Valfleury – CCAP", 2))),
    ("pieces_reunies", _au_bord(("Règlement de la consultation – Page {}", 5), ("C.C.A.P. – Page {}", 6), ("CCTP – Page {}", 8))),
    ("acte_engagement_template", _au_bord(("AE valant CCAP – Page {}", 5))),
    ("autre", _au_bord(("Bureau d'études CCTP – Lot n°9 Électricité – Extension", 2), ("Valfleury", 6))),
    # les initiales d'un rédacteur, un registre du commerce, une annexe, l'en-tête d'un tableau, un titre d'article
    ("autre", _au_bord(("Affaire 24118 – Rédacteur RC", 7))),
    ("autre", _au_bord(("SARL Dupont – RC Lyon 123 456 789 – Capital 10 000 € – consultation", 7))),
    ("autre", _au_bord(("Annexe 2 au CCTP – Étude thermique", 7))),
    ("autre", _au_bord(("Art. CCTP Désignation U Quantité P.U.", 7))),
    ("autre", _au_bord(("PLU de Valfleury – Règlement écrit – Page {}", 7))),
    ("autre", _au_bord(("1 – GENERALITES", 7))),
])
def test_la_ligne_qui_revient_au_bord_des_pages_dit_le_type(type_, texte):
    assert apres_lecture(SANS_NOM, "autre", texte) == type_


@pytest.mark.parametrize("tete, type_", [
    ("MARCHE PUBLIC DE TRAVAUX|REGLEMENT DE LA CONSULTATION|(RC)|ANNEXE – PLAN D’ACTIONS ENVIRONNEMENTALES", "rc"),
    ("Annexe 1 : cadre de réponse", "rc"),
    ("CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES", "pieces_reunies"),
    ("Article 1 : objet du marché", "pieces_reunies"),
])
def test_le_pied_recopie_sur_l_annexe_d_un_reglement_n_en_fait_pas_un_ccap(tete, type_):
    """Tribunal : les cinq pages de l'annexe du règlement portaient « … CCAP » en tête ; le règlement était relu avec les cahiers techniques."""
    annexe = [f"Valfleury – Cours et façades CCAP\n{tete if i == 1 else 'suite'}\ntexte {i}\nencore {i}\net fin".replace("|", "\n") for i in range(1, 6)]
    texte = PAGE.join([_au_bord(("Règlement de la consultation – Page {}", 6)), *annexe])
    assert apres_lecture("RC.pdf", "rc", texte) == type_


ARTICLES = {
    "rc": "1 - Objet et étendue de la consultation 3|1.1 - Objet 3|2 - Conditions de la consultation 3|3 - Contenu du dossier de consultation 4"
          "|4 - Présentation des candidatures et des offres 5|5 - Conditions d'envoi ou de remise des plis 6|6 - Renseignements complémentaires 7",
    "ccap": "1 - Dispositions générales du contrat|2 - Pièces contractuelles|3 - Durée et délais d'exécution|4 - Prix|5 - Garanties Financières"
            "|6 - Avance|7 - Modalités de règlement des comptes|Le CCAG-Travaux s'applique.",
    # Ils sont aussi ceux d'une fiche technique ou d'un mémoire d'entreprise
    "autre": "3.1 GENERALITES|3.1.1 Objet|3.2 PRESCRIPTIONS TECHNIQUES GENERALES|3.3 DESCRIPTION DES OUVRAGES|3.3.1 Travaux préparatoires"
             "|3.4 LIMITES DE PRESTATIONS",
}


@pytest.mark.parametrize("type_", ARTICLES)
def test_sans_titre_ses_articles_le_disent(type_):
    """Une couverture en image : la première ligne lue est celle du sommaire."""
    assert apres_lecture(SANS_NOM, "autre", _texte(f"SOMMAIRE|{ARTICLES[type_]}¶suite")) == type_


def test_des_articles_de_deux_pieces_ne_disent_rien():
    assert apres_lecture(SANS_NOM, "autre", _texte(f"SOMMAIRE|{ARTICLES['rc']}|{ARTICLES['ccap']}")) == "autre"


_CONTRAT = ("Commune de Valfleury|Contrat|Montant HT :|Pièces contractuelles|Les pièces du contrat sont, par ordre de priorité :"
            "|Le présent contrat (valant {})|Le cahier des clauses techniques particulières|Remise des offres par les candidats")


@pytest.mark.parametrize("nom, page, type_", [
    # un nom de clauses est cru, et complété
    ("RC.pdf", "REGLEMENT DE LA CONSULTATION¶suite¶CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES", "pieces_reunies"),
    ("CCAP.pdf", "CCAP¶suite¶CAHIER DES CLAUSES TECHNIQUES PARTICULIERES", "ccp"),
    ("RC.pdf", "REGLEMENT DE LA CONSULTATION¶suite¶ACTE D'ENGAGEMENT", "rc"),
    ("CCTP Lot 2.pdf", "REFECTION DU GYMNASE", "cctp"),
    # un plan, une notice cèdent à un titre sans équivoque
    ("Plan de travail lot 3.pdf", "CAHIER DES CLAUSES TECHNIQUES PARTICULIERES", "cctp"),
    ("Plan de masse.pdf", "Plan de masse|CCTP|Echelle 1/100", "plan"),
    ("Notice acoustique.pdf", "Annexe 2 au CCTP|NOTICE ACOUSTIQUE", "notice"),
    ("Notice.pdf", "REGLEMENT DE LA CONSULTATION : voir page 3", "notice"),
    # les autres noms sont crus
    ("Acte d'engagement.pdf", "CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES", "acte_engagement_template"),
    ("Additif n°1.pdf", "REGLEMENT DE LA CONSULTATION", "additif"),
    ("DCE.pdf", "CAHIER DES CLAUSES TECHNIQUES PARTICULIERES", "pieces_reunies"),
    # le cahier d'un chantier fini, que l'acheteur joint à titre d'information
    ("762 - DOE.pdf", "CAHIER DES CLAUSES TECHNIQUES PARTICULIERES", "information"),
    # un Word n'a pas de pages : ses titres y sont cherchés partout, et sa trame de mémoire est à remplir
    ("Pièce 1.docx", "Commune de Valfleury||||REGLEMENT DE LA CONSULTATION||Article 1 – Objet", "rc"),
    ("Annexe.docx", "ANNEXE 1 AU|REGLEMENT DE LA CONSULTATION|CADRE DE MEMOIRE TECHNIQUE", "cadre_reponse"),
    ("Annexe.docx", "MEMOIRE TECHNIQUE|A compléter par le candidat", "cadre_reponse"),
    ("Annexe.docx", "Critères de jugement|Mémoire technique : 40 %|Mémoire technique (40 %)", "autre"),
    # « RC » est aussi l'assurance de l'entreprise ; d'un scan, son nom est cru
    ("RC Dupont.pdf", "Responsabilité civile" + "|Le contrat garantit les travaux de l'assuré." * 20, "autre"),
    ("RC Dupont.pdf", "Responsabilité civile", "rc"),
    ("RC Mairie.pdf", "Réfection du préau" + "|Les candidats remettent une offre." * 20, "rc"),
    ("Dossier complet gymnase.docx", "REGLEMENT DE LA CONSULTATION" + "|suite" * 60 + "|CAHIER DES CLAUSES TECHNIQUES PARTICULIERES", "pieces_reunies"),
    # un classeur : ses colonnes le disent, jamais un titre
    ("Lot 3.xlsx", "Désignation\tU\tQuantité\tP.U.\tMontant|Terrassement\tm3\t120\t\t", "dpgf_template"),
    ("Lot 3.xlsx", "REGLEMENT DE LA CONSULTATION|Contact\tTéléphone", "autre"), ("Lot 3.xlsx", "Ouvrage\tUnité\tQuantité|Enduit\tm2\t12", "dpgf_template"),
    # Une nomenclature, des analyses de sol, un calcul RE2020 ne se chiffrent pas
    ("Tableau des surfaces.xls", "Désignation\tU\tQuantité|Parvis\tm2\t110", "dpgf_template"),
    ("Tableau des surfaces.xls", "Désignation\tNature\tSurface / ml|Parvis\tGranit\t110 m2", "notice"),
    ("Monte-charge.xlsx", "Repère\tDésignation\tFabricant\tQuantité|A1\tTreuil\tX\t1", "autre"),
    ("Résultats.xlsx", "Désignation d'échantillon\tUnité\tP01\tP05|Arsenic\tmg/kg\t12\t9", "autre"),
    ("Composants.xlsx", "Nom\tLot\tQuantité\tImpact CO2 total\tDurée de vie|Dalle\t2\t12\t340\t50", "autre"),
    ("Scan.pdf", "", "autre"),
    # « Contrat » : la pièce dit d'elle-même ce qu'elle est
    ("B04 Contrat Lot 4.doc", _CONTRAT.format("acte d’engagement et cahier des clauses administratives particulières"), "ccap"),
    ("Contrat.docx", _CONTRAT.format("acte d'engagement et C.C.A.P."), "ccap"),
    ("Contrat.pdf", _CONTRAT.format("acte d'engagement et cahier des clauses|administratives particulières"), "ccap"),
    ("Contrat.docx", _CONTRAT.format("acte d'engagement, CCAP et CCTP"), "ccp"),
    ("Contrat.docx", _CONTRAT.format("acte d'engagement et cahier des clauses particulières"), "ccp"),
    ("Contrat.docx", _CONTRAT.format("acte d'engagement"), "acte_engagement_template"),
    ("Contrat.docx", "Commune de Valfleury|Contrat|Le candidat signe l'acte d'engagement et le cahier des clauses administratives particulières.", "autre"),
    ("RC.pdf", _CONTRAT.format("acte d'engagement et CCAP"), "rc"),
])
def test_ce_que_le_nom_dit_deja(nom, page, type_):
    texte = page and _texte(page)
    assert apres_lecture(nom, d_apres_le_nom(nom), texte) == type_


_CARNET = "26ABC_MAIRIE_EXTENSION_DCE_Ind B.pdf"
_PLANCHES = ["PLAN REZ DE CHAUSSÉE - EXISTANT - 1:100 eme", "COUPE AA - ÉTAT PROJETÉ - 1/50", "Façade Ouest\nÉchelle : 1/200", "Légende générale"]


def test_un_carnet_de_dessins_se_reconnait_a_ses_echelles():
    """Le carnet de plans d'un architecte ne porte que le nom de l'opération : 67 pages « à classer »."""
    assert apres_lecture(_CARNET, "autre", PAGE.join(["MAIRIE\nIND B", *_PLANCHES, *_PLANCHES[:3]])) == "plan"
    # Un rapport qui montre deux plans, une notice où un plan sur trois l'emporte : la pièce reste demandée au client
    assert apres_lecture(_CARNET, "autre", PAGE.join(_PLANCHES[:2])) == "autre"
    assert apres_lecture(_CARNET, "autre", PAGE.join([*_PLANCHES[:3], *["Le bâtiment est décrit ci-après."] * 6])) == "autre"
    assert apres_lecture(_CARNET, "autre", PAGE.join(["Plan de masse établi le 1/10/2026", "Coupe du 1/100 000e, détail 21/50", "Niveau 1/2"] * 2)) == "autre"


def test_un_crt_dont_la_garde_dit_un_cahier_technique_n_est_pas_un_cadre_a_remplir():
    garde = "Prestations de topographie et récolements\nSpécifications des fichiers numériques\nCahier des Réalisations\nTechniques\nV1\n"
    assert apres_lecture("Agglo_CRT_Topo.pdf", "cadre_reponse", garde) == "autre"
    assert apres_lecture("CRT Lot 2.pdf", "cadre_reponse", "Cadre de réponse technique\nMoyens humains\n") == "cadre_reponse"
    assert apres_lecture("Topo.pdf", "cadre_reponse", garde) == "cadre_reponse"        # le client l'a dit


# Le Relecq-Kerhuon : les « cahiers des charges » du maître d'ouvrage, à côté du vrai CCAP, passaient deux fois à l'analyse.
_REGLES = "Le remblai est compacté par couches de 20 cm. Le lit de pose est en gravillon 4/6. Les implantations sont sur les plans annexés à la consultation.\n" * 80


@pytest.mark.parametrize("nom, texte, attendu", [
    ("Cahier des charges EDP_Partie 4_Terrassement.pdf", _REGLES, "cctp"),
    ("CCTP Cahier des charges rénovation toitures.pdf", _REGLES + "La réception suit le CCAG.", "ccp"),                # deux mots du contrat : un doute
    ("CCTP Cahier des charges rénovation toitures.pdf", _REGLES.replace("consultation", "mission") + "La réception suit le CCAG.", "cctp"),
    ("Cahier des charges.pdf", _REGLES + "Article 5. Délai d'exécution : 8 semaines.", "ccp"),                       # le contrat d'une petite commune
    ("Cahier des charges.pdf", _REGLES + "La note est reçue en avance de phase.", "cctp"),
    ("Cahier des charges.pdf", _REGLES[:900], "ccp"),                                                                # trop court pour le dire
    ("Cahier des charges et clauses administratives.pdf", _REGLES, "ccp"),                                          # son nom promet les clauses
    ("CCP Terrassement.pdf", _REGLES, "ccp"),
])
def test_un_cahier_des_charges_sans_contrat_est_technique(nom, texte, attendu):
    assert apres_lecture(nom, d_apres_le_nom(nom), texte) == attendu


_METRES = "Métrés du réseau EU 1\nTronçon\tCanalisation\tDimensions (mm)\tLongueur 2d\tFouille (m³)\n54456\tPVC\t200\t13,28\t66,47\n"


@pytest.mark.parametrize("nom, texte, attendu", [
    ("Réseaux - Métrés par tronçons.xlsx", _METRES, "information"),
    ("Réseaux - Métrés par tronçons.xlsx", "", "dqe_template"),
    ("Métrés.xlsx", "Désignation\tU\tQuantité\tPrix unitaire\nTuyau PVC\tml\t12\t\n", "dqe_template"),
    ("Cadre de quantités et prix.xlsx", _METRES, None),
    ("Devis quantitatif - métrés.xlsx", _METRES, "dqe_template"),
    ("Métré estimatif.xlsx", _METRES, "dqe_template"),
])
def test_les_mesures_d_un_geometre_ne_sont_pas_un_tableau_a_chiffrer(nom, texte, attendu):
    d_abord = d_apres_le_nom(nom)
    assert apres_lecture(nom, d_abord, texte) == (attendu or d_abord)


def test_le_rapport_amiante_des_enrobes_se_reconnait_a_son_titre():
    """Au nom du laboratoire : « ENROBE_MA26112.pdf »."""
    garde = ("Laboratoire Exemple\nModèle de rapport version 0.0\nRapport de Repérage des matériaux et produits contenant de l'amiante avant\n"
             "réalisation de travaux et HAP sur les enrobés\nTEXTES DE REFERENCES\n")
    assert apres_lecture("ENROBE_MA26112.pdf", "autre", garde) == "diagnostic"


def test_le_type_choisi_par_le_client_reste():
    assert apres_lecture("Lot 3 Façades.pdf", "plan", _texte("CAHIER DES CLAUSES TECHNIQUES PARTICULIERES")) == "plan"
    assert apres_lecture("RC.pdf", "autre", _texte("REGLEMENT DE LA CONSULTATION")) == "autre"


@pytest.mark.parametrize("nom, texte", [
    ("Titres.pdf", PAGE.join(["CAHIER DES CLAUSES TECHNIQUES PARTICULIERES\nREGLEMENT DE LA CONSULTATION"] * 5_000)),
    ("Titres.docx", "CAHIER DES CLAUSES TECHNIQUES PARTICULIERES\nREGLEMENT DE LA CONSULTATION\n" * 10_000),
    ("Tirets.docx", "- " * 200_000), ("Cahiers.docx", "cahier des " * 40_000), ("Tableau.pdf", ("a § " * 60 + "\n") * 5_000),
], ids=["pages", "word", "tirets", "ligne", "tableau"])
def test_un_texte_hostile_ne_fige_pas_l_api(nom, texte):
    """Tous les clients partagent le même processus."""
    debut = time.perf_counter()
    apres_lecture(nom, "autre", texte)
    assert time.perf_counter() - debut < 5


# ─── Au dépôt ─────────────────────────────────────────────────────────────────

CCTP = "Réhabilitation de l'école\nCAHIER DES CLAUSES TECHNIQUES PARTICULIERES\nLOT N°3 – FACADES\n" + CORPS
REGLEMENT = "Commune de Valfleury\nREGLEMENT DE LA CONSULTATION\n" + CORPS


def _deposer(client, nom, contenu, format_="application/pdf"):
    reponse = client.post(f"/api/projects/{PID}/documents", files={"file": (nom, contenu, format_)})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def _pieces(client):
    return {p["file_name"]: (p["type"], p["related_lots"], p["en_lecture"]) for p in client.get(f"/api/projects/{PID}/documents").json()}


def test_une_piece_deposee_seule_prend_le_type_de_son_texte(client, db_session, test_org, disque):
    _ao(db_session, test_org.id)
    assert _deposer(client, "Lot 3 Façades.pdf", pdf_texte([CCTP]))["type"] == "autre"      # la réponse part avant la lecture
    assert _pieces(client) == {"Lot 3 Façades.pdf": ("cctp", ["3"], False)}


def test_la_liste_dit_les_pieces_qui_attendent_leur_lecture(client, db_session, test_org):
    """Leur type n'est encore que celui de leur nom : l'écran ne demande pas de les classer."""
    _ao(db_session, test_org.id)
    _piece(db_session, "muette", nom="Document1.pdf", type_="autre", age=timedelta(0))
    _piece(db_session, "vide", "", nom="Scan.pdf", type_="autre")
    assert _pieces(client) == {"Document1.pdf": ("autre", None, True), "Scan.pdf": ("autre", None, False)}


def test_les_pieces_d_une_archive_prennent_le_type_de_leur_texte(client, db_session, test_org, disque, recherches):
    _ao(db_session, test_org.id)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("Document1.pdf", pdf_texte([REGLEMENT]))
        z.writestr("Lot 3 Façades.pdf", pdf_texte([CCTP]))
    assert _deposer(client, "DCE.zip", archive.getvalue(), "application/zip")["extracted_count"] == 2
    _attendre()
    assert _pieces(client) == {"Document1.pdf": ("rc", ["all"], False), "Lot 3 Façades.pdf": ("cctp", ["3"], False)}


def test_un_gros_pdf_au_nom_muet_est_lu_tout_de_suite_si_sa_premiere_page_est_une_piece_cle(db_session, test_org, disque, monkeypatch):
    """Reporté comme un plan, le règlement d'un gros dossier manquait à l'analyse lancée entre-temps."""
    _ao(db_session, test_org.id, "extracting_text")
    (disque / PID).mkdir()
    infos = []
    for piece, nom, page in (("rc", "Document1.pdf", REGLEMENT), ("photos", "Photos.pdf", "Vues du site"), ("casse", "Abimé.pdf", None)):
        _piece(db_session, piece, nom=nom, type_="autre")
        (disque / PID / nom).write_bytes(pdf_texte([page]) if page else b"%PDF-1.4 rompu")
        infos.append((piece, nom, "autre", 600_000, f"/uploads/{PID}/{nom}"))
    reportees = []
    monkeypatch.setattr(projects_mod, "_extraire_phase_2", lambda _projet, pieces: reportees.extend(pieces))
    projects_mod._extract_all_parallel(PID, infos)
    db_session.expire_all()
    pieces = {p.id: p for p in db_session.query(ProjectDocument)}
    assert (pieces["rc"].type, "REGLEMENT DE LA CONSULTATION" in pieces["rc"].extracted_text) == ("rc", True)
    assert sorted(reportees) == [("casse", "Abimé.pdf"), ("photos", "Photos.pdf")]
    assert {pieces[p].extracted_text for p in ("casse", "photos")} == {"[document volumineux - Abimé.pdf]", "[document volumineux - Photos.pdf]"}


def test_un_gros_pdf_lu_plus_tard_prend_aussi_son_type(db_session, test_org, disque):
    _ao(db_session, test_org.id, "ready", lots_detectes=TROUVES)
    (disque / PID).mkdir()
    (disque / PID / "Document1.pdf").write_bytes(pdf_texte(["Couverture"] * 6 + ["Valfleury – CCAP\ntexte"] * 4))
    _piece(db_session, "ccap", "[document volumineux - Document1.pdf]", nom="Document1.pdf", type_="autre")
    projects_mod._extraire_phase_2(PID, [("ccap", "Document1.pdf")])
    db_session.expire_all()
    piece = db_session.get(ProjectDocument, "ccap")
    assert (piece.type, piece.related_lots, piece.project.lots_detectes) == ("ccap", ["all"], None)


@pytest.mark.parametrize("quand", ["premiere lecture", "lecture reportee"])
def test_le_type_choisi_pendant_la_lecture_reste(client, db_session, test_org, disque, monkeypatch, quand):
    _ao(db_session, test_org.id)
    _piece(db_session, "p", None if quand == "premiere lecture" else "[document volumineux - Façades.pdf]", nom="Lot 3 Façades.pdf", type_="autre")
    (disque / PID).mkdir()
    (disque / PID / "Lot 3 Façades.pdf").write_bytes(b"%PDF-1.4")

    def lire(*_a, **_k):
        assert client.patch(f"/api/projects/{PID}/documents/p", json={"type": "notice"}).status_code == 200
        return CCTP, 1, None
    monkeypatch.setattr(projects_mod, "_extraire_piece", lire)
    if quand == "premiere lecture":
        projects_mod._extract_text_from_url_background("p", f"/uploads/{PID}/Lot 3 Façades.pdf", "Lot 3 Façades.pdf")
    else:
        projects_mod._extraire_phase_2(PID, [("p", "Lot 3 Façades.pdf")])
    db_session.expire_all()
    piece = db_session.get(ProjectDocument, "p")
    assert (piece.type, piece.related_lots, piece.extracted_text) == ("notice", ["info"], CCTP)


def test_le_type_lu_refait_la_liste_des_pieces_et_les_lots(db_session, test_org, disque):
    """Comme le type choisi à la main : la trame reconnue prend sa ligne, un règlement fait rechercher les lots."""
    _ao(db_session, test_org.id, lots_detectes=TROUVES)
    db_session.add(ComplianceItem(project_id=PID, exigence_text="Compléter le formulaire DC1", category="candidature", priority="obligatoire",
                                  status="non_couvert", lot="_commun", source_excerpt="Compléter le formulaire DC1"))
    db_session.commit()
    generate_checklist_from_db(db_session, PID, test_org.id)
    (disque / PID).mkdir()
    (disque / PID / "Document2.pdf").write_bytes(pdf_texte(["ACTE D'ENGAGEMENT\n" + CORPS]))
    _piece(db_session, "ae", nom="Document2.pdf", type_="autre")
    projects_mod._extract_text_from_url_background("ae", f"/uploads/{PID}/Document2.pdf", "Document2.pdf")
    db_session.expire_all()
    assert db_session.get(ProjectDocument, "ae").project.lots_detectes is None
    assert db_session.query(ChecklistItem).filter(ChecklistItem.template_project_doc_id == "ae").count() == 1


_ARRETE = ("Décrets, arrêtés, circulaires\nTEXTES GÉNÉRAUX\nArrêté du 30 mars 2021 portant approbation du cahier des clauses administratives générales\n"
           "des marchés publics de travaux\nNOR : XXXX\n" + CORPS)


@pytest.mark.parametrize("nom", ["CCAG travaux 2021.pdf", "C.C.A.G. Travaux.pdf", "CCTG - Fascicule 70.pdf", "Cahier des clauses administratives générales.pdf"])
def test_le_ccag_joint_au_dossier_est_pour_information(nom):
    """Le texte public, 266 000 signes, partait à l'analyse comme un second CCAP."""
    assert d_apres_le_nom(nom) == "information"
    assert apres_lecture(nom, "information", _ARRETE + PAGE + "CHAPITRE 1\nCahier des clauses administratives particulières") == "information"


def test_le_texte_public_se_reconnait_aussi_a_son_titre():
    assert apres_lecture("Annexe 4.pdf", "autre", _ARRETE) == "autre"           # une annexe : l'acheteur a pu y écrire
    assert apres_lecture("Document 4.pdf", "autre", _ARRETE) == "information"


@pytest.mark.parametrize("nom,texte,attendu", [
    ("CCAP dérogations CCAG.pdf", "", "ccap"), ("CCAP - CCAG Travaux.pdf", "", "ccap"), ("Dérogations au CCAG.pdf", "", "autre"),
    ("Document 5.pdf", "CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIÈRES\nLe CCAG est celui de l'\narrêté du 30 mars 2021.\n" + CORPS, "ccap")])
def test_une_piece_du_marche_qui_cite_le_ccag_reste_la_sienne(nom, texte, attendu):
    type_ = d_apres_le_nom(nom)
    assert (apres_lecture(nom, type_, texte) if texte else type_) == attendu
