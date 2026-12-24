"""Le type d'une pièce d'après le nom de son fichier (services/type_de_piece.py) : ce qui reste « Autre » n'est jamais lu par l'analyse.

Des noms courants chez les acheteurs publics, relevés ou de la même forme : une table par type."""
import pytest

from models.project import PROJECT_DOC_TYPES
from services.type_de_piece import d_apres_le_nom, reunion

NOMS = {
    "rc": """R.C.pdf|R_C.pdf|RC_v2.pdf|RCv2.pdf|02RC.pdf|1.RC.pdf|RPAO.pdf|Lettre de consultation.pdf|Règlement.pdf|ReglementDeConsultation.pdf
        Règlement de la consultation – MAPA.pdf|DCE_RC_2024.pdf|RC et ses annexes.pdf|RC-AE.pdf|RC - visite obligatoire.pdf|RC - Planning.pdf
        RC lot amiante.pdf|RC Réfection façades mairie.pdf|RC aménagement 2e étage.pdf|RC - Marché à prix global et forfaitaire.pdf""",
    "ccap": """C.C.A.P..pdf|C_C_A_P.pdf|02 - C.C.A.P. commun.pdf|CCAPv2.pdf|CCAP01.pdf|CCAP - Retenue de garantie.pdf|Annexe 1 au CCAP.pdf
        Cahier des clauses administratives particulières.pdf|CCAP travaux de retrait plomb.pdf|CCAP valant acte d'engagement.pdf""",
    "cctp": """C.C.T.P. Lot 01.pdf|C C T P lot 2.pdf|CCTPLot03.pdf|LOT1CCTP.pdf|CCTC Lot 00.pdf|CCT Commun.pdf|Cahier des clauses techniques communes.pdf
        Cahier des prescriptions techniques.pdf|Cahier des charges techniques.pdf|Spécifications techniques détaillées.pdf|Lot 00 - Généralités.pdf
        Descriptif des travaux.pdf|Devis descriptif lot 3.pdf|Descriptif quantitatif lot 4.pdf|Notice descriptive des travaux.pdf
        CCTP Lot 1 Retrait amiante.pdf|CCTP lot 8 Façades ITE.pdf|CCTP - Notice acoustique.pdf|CCTP–DPGF lot 3.pdf|CCTP - Annexe 2 - Plans.pdf
        Lot 03_charpente_DCE.pdf|DCE lot 3.pdf""",
    "ccp": """CCP.pdf|C.C.P. valant A.E..pdf|CCATP.pdf|C.C.A.T.P.pdf|CCAPTP.pdf|CCAP-CCTP.pdf|CCAP et CCTP communs.pdf|AE-CCAP-CCTP.pdf|2024-15 CDC.pdf
        Cahier des charges - Réfection toiture.pdf|Cahier des clauses particulières.pdf|Cahier des clauses administratives et techniques.pdf""",
    "pieces_reunies": """DCE.pdf|D.C.E..pdf|2024-12 DCE complet.pdf|DCE final.pdf|Dossier_de_consultation_entreprises_ecole.pdf
        DCE - Dossier de consultation des entreprises.pdf|RC-CCAP-CCTP.pdf|RC–CCAP–CCTP.pdf|RC-AE-CCAP-CCTP-DPGF.pdf|RC valant CCP.pdf|RC-CCAP.pdf
        Lettre de consultation valant cahier des charges.pdf""",
    "acte_engagement_template": """A.E.pdf|3-AE lot 1.docx|01 AE LOT 02.docx|Mairie_AE_Lot_02.pdf|Commune_AE_2024.docx|AE1.docx|ATTRI 1.doc|DC3.doc|ActeEngagement.docx
        AE valant CCP.pdf|Acte d'engagement valant CCAP.pdf|Acte d'engagement - DPGF.docx|Annexe 2 - Acte d'engagement.docx""",
    "dpgf_template": """D.P.G.F.xls|Cadre de DPGF.xls|Décomposition du prix.xls|Devis.xlsx|Annexe financière à l'AE.xlsx|CCTP-DPGF lot 3.xlsx|AE - DPGF.xlsx
        DPGF rectificative.pdf""",
    "bpu_template": "B.P.U.xlsx|Bordereau des prix.pdf|Bordereau.xls|Bordereau de prix.ods|Série de prix.xls|BPF.xlsx",
    "dqe_template": "D.Q.E.xls|Détail estimatif.xls|Devis quantitatif.xls|DEVIS ESTIMATIF.xls|Quantitatif lot 2.pdf|Métrés.xlsx",
    "dc1_template": "D.C.1.doc|Imprimé DC1.doc",
    "cadre_reponse": """CRT lot 2.docx|Trame de mémoire technique.pdf|Mémoire technique à compléter.pdf|Mémoire technique.docx
        Annexe 3 au RC - cadre du mémoire technique.docx|RC annexe 1 cadre de réponse.pdf""",
    "attestation_visite_template": "Certificat de visite.docx|Bon de visite.docx|PV de visite.pdf|RC - Annexe 2 - Attestation de visite.pdf",
    "planning": "Calendrier prévisionnel des travaux.pdf|Phasage.pdf|Plan de phasage.pdf|GANTT.pdf|Planning détaillé.xls",
    "diagnostic": """RICT.pdf|Etude de sols.pdf|Rapport géotechnique.pdf|G2-PRO.pdf|DTA.pdf|Sondages.pdf|Repérage amiante avant travaux.pdf
        Annexe CCTP - Diagnostic amiante.pdf|Dossier amiante travaux.pdf|Amiante.pdf|Additif 1 - Etude de sol.pdf""",
    "pgc_sps": "PGC.pdf|P.G.C..pdf|Plan général de coordination.pdf",
    "dt": "DT-DICT.pdf|05 - DT GRDF.pdf|DT.pdf",
    "plan": """Elévations.pdf|Profil en long.pdf|Implantation.pdf|Façades et coupes.pdf|DCE 04 - PLAN DE REPERAGE - Réseaux.pdf|Plan RC.pdf|Plans du RC et étage.pdf
        CCTP.dwg|Plan R+1.pdf""",
    "notice": "Notice descriptive.pdf|Notice paysagère.pdf",
    "additif": """Réponses aux questions DPGF.pdf|Réponses aux questions amiante.pdf|Questions réponses DPGF.xlsx|Additif n°2 - nouveau calendrier.pdf
        Additif n°3 - CCTP et DPGF lot 2.pdf""",
    # Rien de sûr : l'écran le demande au client
    "autre": """Lot 3 Façades.pdf|Lot n°1 - Amiante.pdf|Ravalement façades.pdf|Réhabilitation RDC école.pdf|Portes coupe-feu.pdf|01 Terrassement.pdf|DCE_MAIRIE_2024.pdf
        Annexe 1 à l'acte d'engagement.docx|Annexe AE - sous-traitance.docx|Annexe RC.pdf|Attestation RC pro.pdf|Bâtiment A et E.pdf|DC4 sous-traitance.doc
        Règlement intérieur.pdf|Règlement de voirie.pdf|Prescriptions réglementaires.pdf|Cahier des charges BIM.pdf|Etat descriptif de division.pdf
        CCAG travaux.pdf|Cahier des clauses administratives générales.pdf|Liste des pièces du DCE.pdf|Sommaire DCE.pdf|Bordereau de pièces.xls|CCTP lot 3.xlsx""",
}


@pytest.mark.parametrize("type_", NOMS)
def test_le_type_se_lit_dans_le_nom(type_):
    noms = [nom.strip() for nom in NOMS[type_].replace("\n", "|").split("|")]
    assert type_ in PROJECT_DOC_TYPES and {nom: d_apres_le_nom(nom) for nom in noms} == dict.fromkeys(noms, type_)


@pytest.mark.parametrize("pieces, type_", [
    (["rc"], "rc"), (["rc", "acte_engagement_template"], "rc"), (["ccap"], "ccap"), (["cctp"], "cctp"),
    (["ccap", "rc"], "pieces_reunies"), (["rc", "cctp"], "pieces_reunies"), (["rc", "acte_engagement_template", "ccp"], "pieces_reunies"),
    (["ccap", "cctp"], "ccp"), (["acte_engagement_template", "cctp"], "ccp"), (["ccp", "cctp"], "ccp"),
    (["ccap", "acte_engagement_template"], "ccap"), (["acte_engagement_template", "ccp"], "acte_engagement_template")])
def test_un_fichier_en_reunit_plusieurs(pieces, type_):
    assert reunion(pieces) == type_


def test_les_accents_d_un_mac_et_ceux_de_windows_se_valent():
    assert {d_apres_le_nom(nom) for nom in ("Re\u0300glement de la consultation.pdf", "R\u00e8glement de la consultation.pdf")} == {"rc"}
