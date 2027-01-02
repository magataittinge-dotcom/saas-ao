"""Le type d'une pièce d'après le nom de son fichier (services/type_de_piece.py) : ce qui reste « Autre » n'est jamais lu par l'analyse.

Des noms courants chez les acheteurs publics, relevés ou de la même forme : une table par type."""
import pytest

from models.project import PROJECT_DOC_TYPES
from services.type_de_piece import d_apres_le_nom, d_apres_un_dossier, reunion

NOMS = {
    "rc": """R.C.pdf|R_C.pdf|RC_v2.pdf|RCv2.pdf|02RC.pdf|1.RC.pdf|RPAO.pdf|Lettre de consultation.pdf|Règlement.pdf|ReglementDeConsultation.pdf
        Règlement de la consultation – MAPA.pdf|DCE_RC_2024.pdf|RC et ses annexes.pdf|RC-AE.pdf|RC - visite obligatoire.pdf|RC - Planning.pdf
        RC lot amiante.pdf|RC Réfection façades mairie.pdf|RC aménagement 2e étage.pdf|RC - Marché à prix global et forfaitaire.pdf
        RC exploitation du chauffage.pdf""",
    "ccap": """C.C.A.P..pdf|C_C_A_P.pdf|02 - C.C.A.P. commun.pdf|CCAPv2.pdf|CCAP01.pdf|CCAP - Retenue de garantie.pdf|Annexe 1 au CCAP.pdf
        Cahier des clauses administratives particulières.pdf|CCAP travaux de retrait plomb.pdf|CCAP valant acte d'engagement.pdf""",
    "cctp": """CCTP - Répartition des prestations niveau de finition.pdf|NOTES COMMUNES A TOUS LES CORPS D_ETAT.pdf|Lot 00 - Clauses communes.pdf|ANNEXE AU CCTP (DETAIL DES POSTES DE LA DPGF).pdf|C.C.T.P. Lot 01.pdf|C C T P lot 2.pdf|CCTPLot03.pdf|LOT1CCTP.pdf|CCTC Lot 00.pdf|CCT Commun.pdf|Cahier des clauses techniques communes.pdf
        Cahier des prescriptions techniques.pdf|Cahier des charges techniques.pdf|Spécifications techniques détaillées.pdf|Lot 00 - Généralités.pdf
        Descriptif des travaux.pdf|Devis descriptif lot 3.pdf|Descriptif quantitatif lot 4.pdf|Notice descriptive des travaux.pdf|600 G - DCE - CHARTE DE CHANTIER A FAIBLES NUISANCES.pdf|26-032 Charte chantier vert.odt
        CCTP Lot 1 Retrait amiante.pdf|CCTP lot 8 Façades ITE.pdf|CCTP - Notice acoustique.pdf|CCTP–DPGF lot 3.pdf|CCTP - Annexe 2 - Plans.pdf
        Lot 03_charpente_DCE.pdf|DCE lot 3.pdf|Cahier des charges fonctionnel SSI - V1 - Lot 7.pdf|Lot 12 - Cahier de charges du SSI.docx""",
    "ccp": """CCP.pdf|C.C.P. valant A.E..pdf|CCATP.pdf|C.C.A.T.P.pdf|CCAPTP.pdf|CCAP-CCTP.pdf|CCAP et CCTP communs.pdf|AE-CCAP-CCTP.pdf|2024-15 CDC.pdf
        Cahier des charges - Réfection toiture.pdf|Cahier des clauses particulières.pdf|Cahier des clauses administratives et techniques.pdf""",
    "pieces_reunies": """DCE.pdf|D.C.E..pdf|2024-12 DCE complet.pdf|DCE final.pdf|Dossier_de_consultation_entreprises_ecole.pdf
        DCE - Dossier de consultation des entreprises.pdf|RC-CCAP-CCTP.pdf|RC–CCAP–CCTP.pdf|RC-AE-CCAP-CCTP-DPGF.pdf|RC valant CCP.pdf|RC-CCAP.pdf
        Lettre de consultation valant cahier des charges.pdf""",
    "acte_engagement_template": """A.E.pdf|3-AE lot 1.docx|01 AE LOT 02.docx|Mairie_AE_Lot_02.pdf|Commune_AE_2024.docx|AE1.docx|ATTRI 1.doc|DC3.doc|ActeEngagement.docx
        AE valant CCP.pdf|Acte d'engagement valant CCAP.pdf|Acte d'engagement - DPGF.docx|Annexe 2 - Acte d'engagement.docx
        Acte d'engagement et son annexe de sous-traitance.pdf""",
    "dpgf_template": """D.P.G.F.xls|Cadre de DPGF.xls|Décomposition du prix.xls|Devis.xlsx|Annexe financière à l'AE.xlsx|CCTP-DPGF lot 3.xlsx|AE - DPGF.xlsx
        DPGF rectificative.pdf""",
    "bpu_template": "B.P.U.xlsx|Bordereau des prix.pdf|Bordereau.xls|Bordereau de prix.ods|Série de prix.xls|BPF.xlsx",
    "dqe_template": "D.Q.E.xls|Détail estimatif.xls|Devis quantitatif.xls|DEVIS ESTIMATIF.xls|Quantitatif lot 2.pdf|Métrés.xlsx",
    "dc1_template": "D.C.1.doc|Imprimé DC1.doc",
    "cadre_reponse": """CRT lot 2.docx|Trame de mémoire technique.pdf|Mémoire technique à compléter.pdf|Mémoire technique.docx
        Annexe 3 au RC - cadre du mémoire technique.docx|RC annexe 1 cadre de réponse.pdf""",
    "attestation_visite_template": "Certificat de visite.docx|Bon de visite.docx|PV de visite.pdf|RC - Annexe 2 - Attestation de visite.pdf",
    "planning": "Calendrier prévisionnel des travaux.pdf|Phasage.pdf|Plan de phasage.pdf|GANTT.pdf|Planning détaillé.xls",
    "diagnostic": """54493913_RIT_2.pdf|RCT phase PRO.pdf|RICT.pdf|Etude de sols.pdf|Etude geo.pdf|Rapport géotechnique.pdf|G2-PRO.pdf|DTA.pdf|Sondages.pdf|Repérage amiante avant travaux.pdf
        Annexe CCTP - Diagnostic amiante.pdf|Dossier amiante travaux.pdf|Amiante.pdf|Additif 1 - Etude de sol.pdf""",
    "pgc_sps": "PGC.pdf|P.G.C..pdf|Plan général de coordination.pdf",
    "dt": """DT-DICT.pdf|RDT.pdf|RDT réseau de chaleur.pdf|GRDF.pdf|05 - DT GRDF.pdf|DT.pdf|2026050312345A07_DT_Regie-des-Eaux--Val-Sud_412345678.pdf|2026050312345A07_Reponse_Regie-des-Eaux_412345679.pdf
        Récépissé_2026050312345TPF.pdf|2649011111.264901RDT02-20260507-101112.pdf|RE_DT.12345678.1.envoi.pdf|2026050312345A07_Tableau_recapitulatif partie 1.pdf|Investigations complémentaires réseaux.pdf|19-991_Détection_Réseaux.pdf""",
    "plan": """Plans_Fluides_DCE_PLOMB_BOULANGERIE.pdf|Pré-PIC_ind0.pdf|Elévations.pdf|DCE 48  REPARTITION CCTP - Niv 1.pdf|Limites des prestations CCTP RDC.pdf|Profil en long.pdf|Implantation.pdf|Façades et coupes.pdf|DCE 04 - PLAN DE REPERAGE - Réseaux.pdf|Plan RC.pdf|Plans du RC et étage.pdf
        CCTP.dwg|Plan R+1.pdf|6-Détail casquette brise soleil.pdf|Détails.pdf|Synoptique ventilation.pdf
        Schéma électrique.pdf|Forum - RDC - localisation BSO.pdf|11. PRO_pièce-graphique.pdf|Documents graphiques.pdf|600 B - DCE - PROPOSITION PIC.pdf""",
    "notice": "Notice descriptive.pdf|Notice paysagère.pdf|ETUDE THERMIQUE - RESIDENCE DES TILLEULS - DCE.pdf|600 H - DCE - RT THERMIQUE ELTS PAR ELTS.pdf|RE2020.pdf|Tableau des surfaces.xls|Tableau des quantités.pdf|TABLEAUX DES SURFACES - INDICE B.pdf|Étude acoustique.pdf",
    "additif": """Réponses aux questions DPGF.pdf|Réponses aux questions amiante.pdf|Questions réponses DPGF.xlsx|Additif n°2 - nouveau calendrier.pdf
        Additif n°3 - CCTP et DPGF lot 2.pdf""",
    "avis": """AAPC.pdf|01 - Avis.pdf|vrd_01_-_aapc.pdf|Avis d'appel public à la concurrence.pdf|Avis de marché.pdf|annonce-AAP-janvier-2025.pdf|BOAMP.pdf
        Avis_dattribution_marche_tx.pdf|Avis d'attribution.pdf|Annonce légale marché école.pdf|Avis appel public marché à prix global.pdf""",
    "dc4_template": """DC4 sous-traitance.doc|D.C.4.pdf|Annexe AE - sous-traitance.docx|vrd_05_-_annexe_AE_-_sous-traitance.pdf|DC4.xlsx
        12. Annexe AE DC4 Ecole.docx|Annexe 1 à l'AE - Demande d'acceptation d'un sous-traitant.pdf|Déclaration de sous-traitance.pdf|Acte spécial.doc""",
    "information": """CCAG travaux.pdf|Cahier des clauses administratives générales.pdf|Cerfa 13824-04 signé.pdf|cerfa_16702-01 - DP - A signer.pdf|Récépissé dépôt demande DP.pdf|Arrêté non opposition DP.pdf|arrêté_DP_0350012600205.pdf|PC 035 001 26 A0012.pdf|prescriptions_ABF.pdf|Avis architecte des bâtiments de France.pdf|Guide fabricant conduits 3CEp.pdf|Déclaration préalable.pdf|Arrêté permis de construire.pdf|Liste des pièces du DCE.pdf|DENT_TABLEAU DE DIFFUSION-Ind2.pdf|DCE - Nomenclature des pièces.pdf|Liste des lots + Estimation.pdf|Bordereau de pièces.xls|Liste des plans.pdf
        00 - Bordereau des pièces - RC CCAP CCTP.pdf|Sommaire DCE.pdf|Charte BIM.pdf|2026-01-13-Charte Graphique DWG.pdf|Convention BIM.pdf
        Cahier des charges BIM.pdf|Note explicative DC1.pdf|Notice d'utilisation DC2.pdf|762 - DOE.pdf|CCTP lot 2 - DOE (3).pdf""",
    # Rien de sûr : l'écran le demande au client
    "autre": """Guide du candidat.pdf|Lot 3 Façades.pdf|Lot n°1 - Amiante.pdf|Ravalement façades.pdf|Réhabilitation RDC école.pdf|Portes coupe-feu.pdf|01 Terrassement.pdf|DCE_MAIRIE_2024.pdf
        Annexe 1 à l'acte d'engagement.docx|Annexe RC.pdf|Attestation RC pro.pdf|Bâtiment A et E.pdf|Contrat de sous-traitance.pdf|Avis technique 14-15.pdf
        Liste des pièces à fournir.pdf|Avis favorable commission.pdf|Nomenclature des sols.pdf|Détail des prix.pdf|Détail financier.pdf|Détail de l'offre.pdf|Détail notation.pdf|Sous-traitants.pdf
        2026050312345_Reponse.pdf|Devis 2026139912345TPF.pdf|RE_DT à prévoir.pdf|Règlement intérieur.pdf|Règlement de voirie.pdf|Prescriptions réglementaires.pdf|Charte chantier propre à signer.pdf|Schéma directeur.pdf|Etat descriptif de division.pdf
        CCTP lot 3.xlsx
        Liste des CCTP.pdf|NF DTU 20.1 CCT.pdf
        RC Pro 2026.pdf|RC SMABTP.pdf|RC exploitation.pdf|Notes CCTP.docx|Synthèse du RC.docx|Descriptif de l'entreprise.pdf|Mémoire technique.pdf""",
}


# Les dossiers d'une archive, par le type des pièces qu'ils rangent
DOSSIERS = {
    "plan": """Plans|05 - Plans|5_Plans_ARCHI|PLANS DWG|DWG|Pièces graphiques|Documents graphiques|Dossier graphique|Pièces dessinées|Carnet de plans|Plan
        Plan de masse|3-Plans et coupes|Plans façades|LOT 3 - PLANS|PlansPDF|Plans - Ecole Pasteur""",
    "diagnostic": "Diagnostics|Diagnostics amiante plomb|06 - DIAGNOSTICS TECHNIQUES|Diag|Etudes de sol|Etude de sol G2 PRO|Géotechnique|DTA|RAAT|RICT|ETUDES PREALABLES|2 - Pollution|Analyses de sols|ITV|Inspections télévisées|Inspection des réseaux",
    "pgc_sps": "PGC|PGC SPS|SPS|CSPS|Plan Général de Coordination",
    "dt": "DT-DICT|DICT|Dossier_2026050312345TPF_DT",
    "planning": "Planning|Calendrier prévisionnel",
    "notice": "Notices|Notice de sécurité",
    "information": "Demande d_autorisation d_urbanisme|Permis de construire|3 - Déclaration préalable|Chartes|01-Chartes|Charte BIM|Fiches techniques|FT RESINEO|05 - FT|Etude d'Impact|DPV|Permissions de voirie",
    "additif": "Additif n°1|Modificatif n°2|Questions réponses|Q-R",
    "cctp": "CCTP|03-CCTP|3 - C.C.T.P.|CCTP par lots|CCTP LOT 3|Cahier des clauses techniques particulières|Prescriptions techniques particulières",
    "acte_engagement_template": "AE|2 - AE|Actes d'engagement|Acte d’engagement|02_ACTE_ENGAGEMENT|ATTRI1",
    "dpgf_template": "DPGF|04 - DPGF|D.P.G.F.|Cadres DPGF|DPGF Lot 2",
    "bpu_template": "BPU|Bordereaux de prix",
    "dqe_template": "DQE",
    "cadre_reponse": "Cadre de réponse|Cadre de mémoire technique",
    "dc1_template": "DC1",
    "attestation_visite_template": "Attestation de visite",
    # De plusieurs sortes, ou des annexes : chaque pièce y dit elle-même ce qu'elle est
    "autre": """Annexes|Annexe|Annexes CCTP|RC|CCAP|CCAP-CCTP|Plans et CCTP|DPGF et DQE|Pièces écrites|Pièces écrites et plans|Pièces administratives|DC1-DC2
        PLANS ET NOTICES|CCP|RC AE CCAP""",
    # Un lot, un ouvrage, un lieu : rien sur les pièces
    "": """DCE|Lot 3|LOT 03 - FACADES|Lot 1 Amiante|Amiante|Façades|Bâtiment A|Ecole Pasteur|PDF|Word|Pièces techniques|Dossier technique|DT|1|Plan d'eau de Valfleury
        Entretien des plans d'eau|Plan de relance 2026|Plan local d'urbanisme|Centre de contrôle technique|Construction d'un étage
        Notices descriptives|Généralités|Candidature|Offre|Mémoire|Prix|Tome 1|phase AE|Détails|Cahier des charges|Travaux d'implantation|Charte de chantier""",
}


def _table(noms):
    return [nom.strip() for nom in noms.replace("\n", "|").split("|")]


@pytest.mark.parametrize("type_", NOMS)
def test_le_type_se_lit_dans_le_nom(type_):
    noms = _table(NOMS[type_])
    assert type_ in PROJECT_DOC_TYPES and {nom: d_apres_le_nom(nom) for nom in noms} == dict.fromkeys(noms, type_)


@pytest.mark.parametrize("type_", DOSSIERS)
def test_le_type_que_dit_un_dossier(type_):
    noms = _table(DOSSIERS[type_])
    assert (not type_ or type_ in PROJECT_DOC_TYPES) and {nom: d_apres_un_dossier(nom) for nom in noms} == dict.fromkeys(noms, type_)


@pytest.mark.parametrize("chemin, type_", [
    ("Plans/A-101.pdf", "plan"), ("Plans/ARCHI/101.pdf", "plan"), ("CCTP/Lot 01 Gros œuvre.pdf", "cctp"), ("CCTP/Lot 1/Peinture.pdf", "cctp"),
    # Le nom l'emporte sur son dossier ; son dossier, sur un mot de dessin (« façades », « RDC » disent aussi un lot, un lieu)
    ("Plans/CCTP.pdf", "cctp"), ("CCTP/Plans/P2.pdf", "plan"), ("Façades.pdf", "plan"), ("CCTP/Façades.pdf", "cctp"), ("DPGF/Façades.xlsx", "dpgf_template"),
    # Des clauses, seulement juste dessous : ni une annexe, ni une fiche, ni un classeur
    ("CCTP/Annexes/Etude.pdf", "autre"), ("CCTP/Annexe 2 - Etude.pdf", "autre"), ("CCTP/Fiches techniques/Pompe.pdf", "information"), ("Fiches techniques/Luminaire à compléter.docx", "autre"), ("CCTP/Ouvrages.xlsx", "autre"),
    # Tout ce que range un additif en est un, sauf ce que son nom ou un dossier plus proche dit
    ("Additif 1/Courrier.pdf", "additif"), ("Additif 1/Divers/Courrier.pdf", "additif"), ("Additif 1/Plans/P2.pdf", "plan"), ("Additif 1/RC.pdf", "rc"),
    ("Chartes/02-Annexes/Équipements/Fenêtres.xlsx", "information"), ("Chartes/Charte chantier propre.pdf", "cctp"), ("Chartes/Charte chantier propre à signer.pdf", "autre"),
    ("ETUDES PREALABLES/Bulletins 2026/SOL_P05_H1.pdf", "diagnostic"), ("ETUDES PREALABLES/Plans/P2.pdf", "plan"), ("FT Résinéo/CCTP.pdf", "cctp"),
    # Les prescriptions d'un ouvrage du lot : sans lui, rien ne dit à qui elles s'adressent
    ("LOT 07/Cahier des charges fonctionnel SSI.pdf", "cctp"), ("LOT 07/Annexes/Cahier des charges du SSI.pdf", "cctp"), ("Cahier des charges fonctionnel SSI.pdf", "autre"),
    ("LOT 07/Cahier des charges du DOE.pdf", "autre"), ("LOT 07/Cahier des charges BIM.pdf", "information"), ("LOT 07/Cahier des charges de cession.pdf", "autre"),
    ("LOT 07/Cahier des charges SSI.xlsx", "autre"), ("LOT 07/Plans/Cahier des charges SSI.pdf", "plan"),
    # « CRT », rangé avec une charte graphique : le cahier des réalisations techniques du géomètre, pas un cadre de réponse
    ("Annexes/Charte graphique/CRT_DAO_topo/Agglo_CRT_Topo_V1.pdf", "information"), ("Annexes/Charte graphique/Cadre de réponse.pdf", "cadre_reponse"), ("Annexes/CRT Lot 2.pdf", "cadre_reponse"),
    ("LOT 03 - FACADES/Document1.pdf", "autre"), ("Plan d'eau de Valfleury/Document1.pdf", "autre")])
def test_le_type_d_une_piece_rangee(chemin, type_):
    *dossiers, nom = chemin.split("/")
    assert d_apres_le_nom(nom, dossiers) == type_


@pytest.mark.parametrize("pieces, type_", [
    (["rc"], "rc"), (["rc", "acte_engagement_template"], "rc"), (["ccap"], "ccap"), (["cctp"], "cctp"),
    (["ccap", "rc"], "pieces_reunies"), (["rc", "cctp"], "pieces_reunies"), (["rc", "acte_engagement_template", "ccp"], "pieces_reunies"),
    (["ccap", "cctp"], "ccp"), (["acte_engagement_template", "cctp"], "ccp"), (["ccp", "cctp"], "ccp"),
    (["ccap", "acte_engagement_template"], "ccap"), (["acte_engagement_template", "ccp"], "acte_engagement_template")])
def test_un_fichier_en_reunit_plusieurs(pieces, type_):
    assert reunion(pieces) == type_


def test_les_accents_d_un_mac_et_ceux_de_windows_se_valent():
    assert {d_apres_le_nom(nom) for nom in ("Re\u0300glement de la consultation.pdf", "R\u00e8glement de la consultation.pdf")} == {"rc"}
