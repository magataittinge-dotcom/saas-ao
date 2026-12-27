"""« Les propositions doivent être signées de manière électronique lors de la remise des offres » : le règlement ne nomme aucune pièce, il les
veut toutes signées au dépôt. L'écran disait l'acte d'engagement « à signer à l'attribution ». Textes inventés."""
from types import SimpleNamespace

import pytest

from models.compliance_item import ComplianceItem
from models.project import ProjectDocument
from services.critical_fields import build_critical_fields
from services.critical_fields_pages import termes_du_fait
from services.rc_article import LecteurRc
from services.signature_demandee import peut_se_signer
from tests.test_signature_source_rc import EXTRAIT_SIGNE, PID, RC_TEXTE, _lignes, _seed

AE, DC1, MEMOIRE = "acte_engagement_template", "dc1_template", "memoire_technique"


def _vises(phrase: str) -> list[bool]:
    lecteur = LecteurRc(f"Article 4 – Remise des offres\nLe pli est déposé sur le profil d'acheteur.\n{phrase}\nLes frais d'accès sont à la charge du candidat.")
    return [bool(lecteur.signature_du_pli(type_)) for type_ in (DC1, AE, MEMOIRE)]


@pytest.mark.parametrize("phrase, vises", [
    ("Les propositions doivent être signées de manière électronique par les candidats lors de la remise\ndes offres.", (1, 1, 1)),
    ("Les candidatures et les offres seront obligatoirement signées électroniquement.", (1, 1, 1)),
    ("Les documents transmis par voie électronique doivent être signés individuellement.", (1, 1, 1)),
    ("Chaque document remis dans l'offre devra être signé par une personne habilitée.", (1, 1, 1)),
    ("L'offre doit être signée électroniquement au moment du dépôt.", (0, 1, 1)),
    ("Les candidatures doivent être signées avant leur remise.", (1, 0, 0)),
    ("L’acte d’engagement doit impérativement être signé lors du dépôt de l'offre.", (0, 1, 0)),
    ("La signature électronique est obligatoire au dépôt des plis.", (1, 1, 1)),
    ("La signature électronique de l'offre est exigée dès la remise du pli.", (0, 1, 1)),
])
def test_ce_que_la_phrase_veut_signe(phrase, vises):
    assert _vises(phrase) == [bool(v) for v in vises]


@pytest.mark.parametrize("phrase", [
    "Les offres ne doivent pas être signées au dépôt.",
    "La signature électronique n'est pas obligatoire pour déposer une offre.",
    "L'acte d'engagement sera signé par l'attributaire après la remise de son offre.",
    "Chaque document pour lequel une signature est requise doit être signé électroniquement lors du dépôt.",
    "Les documents à signer sont signés un par un avant la remise de l'offre.",
    "En cas de groupement, l'acte d'engagement devra être signé par tous les membres dans l'offre.",
    "Le contrat remis avec l'offre est signé des deux parties.",
    "Les pièces remises par le candidat retenu seront signées électroniquement.",
    "La signature électronique des offres est obligatoire uniquement pour le marché.",
    "Les documents de la copie de sauvegarde doivent être signés avec l'offre.",
    "Les offres sont déposées sur une plateforme. Un registre de chantier est signé chaque semaine.",
    "Les plans sont signés par l'architecte.",
    "Les documents sont signés par le maître d'œuvre.",
])
def test_ce_qui_ne_vise_pas_tout_le_pli(phrase):
    assert _vises(phrase) == [False] * 3


def test_un_reglement_qui_dit_aussi_le_contraire_ne_demande_rien():
    exigee = "Les offres doivent être signées lors de leur dépôt."
    assert _vises(exigee) != [False] * 3
    assert _vises(f"{exigee} La signature électronique n'est pas exigée au stade du dépôt des plis.") == [False] * 3


def test_l_offre_que_l_absence_de_signature_n_ecarte_pas_n_a_pas_a_etre_signee():
    """Vu sur un vrai règlement, qui veut plus loin « les fichiers constitutifs de l'offre signés »."""
    exigee = "Les fichiers constitutifs de la candidature et de l'offre doivent être signés avec la plateforme avant leur remise. Les offres doivent être signées au dépôt."
    assert _vises(exigee) != [False] * 3
    assert _vises("L’absence ou l’invalidité de la signature électronique n’entraînera pas\nl’élimination du candidat, invité en cas d’attribution à signer "
                  f"les documents de son offre. {exigee}") == [False] * 3
    assert _vises(f"{exigee} L'absence de signature entraînera l'élimination du candidat.") != [False] * 3


def test_un_kbis_ne_se_signe_pas():
    lecteur = LecteurRc("Les propositions doivent être signées lors de la remise des offres.")
    assert lecteur.signature_du_pli("kbis") is None and not peut_se_signer("kbis")


def test_la_liste_des_pieces_le_dit_sur_chaque_piece_a_signer(client, db_session, test_org):
    _seed(db_session, test_org.id)
    rc = db_session.get(ProjectDocument, "pd-rc")
    rc.extracted_text = RC_TEXTE.replace(EXTRAIT_SIGNE, "") + "\nL'offre comprend :\nActe d'engagement\nLes propositions doivent être signées de manière " \
        "électronique par les candidats lors de la remise\ndes offres.\n"
    db_session.get(ComplianceItem, "ex-dc1").source_excerpt = "Les candidats remettent le formulaire DC1 et le formulaire DC2."
    db_session.add(ComplianceItem(id="ex-ae", project_id=PID, exigence_text="Remettre l'acte d'engagement", source_document="RC.pdf", source_page=9,
                                  source_excerpt="Acte d'engagement", category="offre", priority="obligatoire", status="non_couvert", lot="_commun"))
    db_session.commit()
    lignes = _lignes(client)
    phrase = "(« Les propositions doivent être signées de manière électronique par les candidats lors de la remise des offres », signature : oui)"
    for type_ in (AE, DC1, "dc2_template"):
        assert lignes[type_]["signature_required"] is True and lignes[type_]["source_in_rc"].endswith(phrase), type_


def test_le_fait_se_lit_dans_le_reglement_seul_avec_sa_phrase():
    """Il s'apprend en décidant (« À vérifier avant de vous engager ») : un certificat de signature se commande à l'avance."""
    def champ(*pieces):
        lues = [SimpleNamespace(file_name=f"{type_}.pdf", type=type_, extracted_text=texte, uploaded_at=None) for type_, texte in pieces]
        return build_critical_fields({}, [], lues)["signature_offre"]
    exigee = "Les propositions doivent être signées de manière électronique lors de la remise des offres."
    assert champ(("cctp", None), ("rc", f"Le pli est déposé sur le profil. {exigee}")) == {
        "value": "electronique", "source": {"document": "rc.pdf", "page": None, "excerpt": exigee}}
    assert champ(("rc", "L'offre doit être signée au moment de son dépôt."))["value"] == "signee"
    assert champ(("ccap", exigee), ("rc", "Rien à en dire.")) == {"value": None, "source": None}
    assert termes_du_fait("signature_offre", "electronique")
