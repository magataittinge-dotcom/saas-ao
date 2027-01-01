"""Les questions auxquelles l'acheteur a déjà répondu (services/questions_repondues.py). Textes INVENTÉS, sans IA."""
import time

import pytest

from models.organization import Organization
from models.project import Project, ProjectDocument
from services import questions_repondues as qr
from services.titre_de_piece import PAGE

PID = "proj-repondu"
VISITE = "Pourriez-vous préciser si la visite des lieux est obligatoire, si une seule des deux dates suffit et s'il faut s'inscrire au préalable ?"
DELAI = "Pourriez-vous préciser si une période de préparation est prévue et si elle est comprise dans le délai de 10 mois ?"
MEMOIRE = "Pourriez-vous préciser si un candidat à plusieurs lots doit remettre un mémoire technique par lot ?"
REPONSE = ("Mairie de Valfleury\nEn réponse à une question posée par un candidat, l'acheteur a l'honneur de préciser :\n"
           "Question 1 : « Visite obligatoire ou recommandée ? Pour tous les lots ou pour certains lots uniquement ?\nInscription préalable sur l'un des 2 créneaux ? »\n"
           "Réponse :\nLa visite est très fortement recommandée pour le lot 1.\n")
CARRELAGE = "Question 2 : « Bonjour, le CCTP prévoit un PVC à l'étage et les plans un carrelage. A quoi doit-on se fier ? Cordialement »\nRéponse : un PVC.\n"


def test_la_question_que_l_acheteur_a_deja_tranchee():
    repondues = qr.deja_repondues([DELAI, VISITE, MEMOIRE], [("Réponse 2.pdf", CARRELAGE), ("Réponse 1.pdf", CARRELAGE + PAGE + REPONSE)])
    assert list(repondues) == [VISITE]
    assert repondues[VISITE][:2] == ("Réponse 1.pdf", 2)
    assert repondues[VISITE].extrait.startswith("Visite obligatoire ou recommandée ? Pour tous") and repondues[VISITE].extrait.endswith("2 créneaux ?")


def test_les_questions_qui_se_suivent_n_en_font_qu_une():
    posees = [" ".join(texte.split()) for _, texte in qr.questions_posees(REPONSE + CARRELAGE)]
    assert [p[:18] for p in posees] == ["Visite obligatoire", "A quoi doit-on se "]
    assert qr.questions_posees("La visite est facultative. Elle est conseillée.") == []


@pytest.mark.parametrize("sans_rapport", [
    "Quelle est la date de la visite ?",                                                                        # un seul mot commun
    "Les travaux du candidat, ses offres et ses documents techniques sont-ils concernés ?",                    # les mots de toutes les questions
    "La visite est obligatoire, il faut s'inscrire au préalable.",                                               # l'acheteur l'écrit : ce n'est pas une question posée
])
def test_dans_le_doute_rien(sans_rapport):
    assert qr.deja_repondues([VISITE], [("Réponse 1.pdf", sans_rapport)]) == {}


def test_un_sujet_a_peine_effleure_n_est_pas_dit_repondu():
    longue = ("La visite obligatoire donne-t-elle lieu à un certificat signé du représentant de la mairie, daté, tamponné, avec les horaires, les "
              "réserves relevées et une inscription préalable ?")
    assert qr.deja_repondues([longue], [("Réponse 1.pdf", REPONSE)]) == {}
    vague = "Les documents techniques du candidat doivent-ils être joints à son offre ?"
    assert qr.deja_repondues([vague], [("Réponse 1.pdf", "Un candidat peut-il rédiger ses documents techniques et son offre en anglais ?")]) == {}


def test_la_reponse_la_plus_recente_l_emporte():
    assert qr.deja_repondues([VISITE], [("Réponse 5.docx", REPONSE), ("Réponse 1.pdf", REPONSE)])[VISITE][:2] == ("Réponse 5.docx", None)


@pytest.mark.parametrize("motif", ["a", "a ", "a?", "question ? ", "« ", "\n", "Visite obligatoire, inscription préalable ?\nRéponse : ", "à ", "."])
def test_un_recueil_demesure_se_lit_vite(motif):
    debut = time.perf_counter()
    qr.deja_repondues([VISITE], [("Réponses.pdf", motif * (400_000 // len(motif)))])
    assert time.perf_counter() - debut < 3


RECUEIL = ("LOT 07 : SERRURERIE\nQuestion N°25 - 09/12/2026 :\nEst-il obligatoire de signer l'acte d'engagement au moment de la remise des offres ?\n"
           "Réponse 14/12/2026 : \nà L’acte d’engagement doit être signé au moment de la remise des offres.\nà Le CCAP reste à l’acheteur.\nTCE \n"
           "Question N°26 - 11/12/2026 :\nPeut-on signer l'acte à la main ?\nRéponse 14/12/2026 :\nOui\n")
SIGNER = "Pourriez-vous préciser si l'acte d'engagement et le CCAP doivent être signés dès le dépôt de l'offre, ou seulement par le candidat retenu à la notification ?"


def test_signer_au_depot_et_signer_a_la_remise_sont_une_meme_question():
    """Salle de sports, janvier 2027 : l'acheteur l'avait tranché dans sa réponse 25, et Synorix proposait encore de le demander."""
    dite = qr.deja_repondues([SIGNER], [("Questions.pdf", RECUEIL)])[SIGNER]
    assert dite.reponse == "L’acte d’engagement doit être signé au moment de la remise des offres. Le CCAP reste à l’acheteur."


@pytest.mark.parametrize("apres, lue", [
    ("\nRéponse CEREMA \nLe plan montre\nles accès à conserver.\n\n\nPage 2", "Le plan montre les accès à conserver."),     # sans deux-points, jusqu'au bas de la page
    (" Merci.\n\uf046Réponse : \n Il faut un PVC.\n- Question 3 – Bennes : combien ?", "Il faut un PVC."),                 # la case à cocher d'un formulaire Word
    ("\nRéponse : oui\nLot 02 : VRD\nAutre chose", "oui"),
    ("\nRéponse : " + "Les modules restent en place. " * 30, "Les modules restent en place. " * 30),                         # longue : coupée, et elle le montre
    ("\nQuestion 2 : et le sable ?\nRéponse : du lavé.", None),                                                            # la réponse est celle d'une autre
    ("\nRéponse : Bonjour, pouvez-vous transmettre les plans ?", None),                                                    # la question suivante, pas une réponse
    ("\nRéponse 1 à une demande de renseignements", None),
    ("\nLe plan montre les accès.", None),
])
def test_la_reponse_telle_que_l_acheteur_l_ecrit(apres, lue):
    question = "Visite obligatoire ou recommandée ? Inscription préalable sur l'un des créneaux ?"
    dite = qr.deja_repondues([VISITE], [("Réponse.docx", question + apres)])[VISITE].reponse
    assert dite == lue or (len(lue) > qr.MAX_REPONSE >= len(dite) and dite.endswith("…") and lue.startswith(dite[:-1]))


def _projet(db, org_id, pid=PID, points=(DELAI, VISITE)):
    db.add(Project(id=pid, organization_id=org_id, name="AO inventé", selected_lot="lot2", infos_marche={"points_a_eclaircir": [
        {"question": q, "pourquoi": "", "extrait": "La visite", "source_document": "RC.pdf"} for q in points]}))
    db.commit()


def _depose(db, nom, texte, type_="additif", lots=None, pid=PID):
    db.add(ProjectDocument(project_id=pid, type=type_, file_url="x", file_name=nom, extracted_text=texte, related_lots=lots))
    db.commit()


def test_la_route_les_dit_des_que_la_reponse_est_deposee(client, db_session, test_org):
    _projet(db_session, test_org.id)
    lire = lambda: client.get(f"/api/projects/{PID}/questions-repondues").json()     # noqa: E731
    _depose(db_session, "RC.pdf", REPONSE, "rc")
    _depose(db_session, "Réponse au lot 5.pdf", REPONSE, lots=["lot5"])
    assert lire() == []                                                  # ni le règlement, ni ce qui répond sur un autre lot
    _depose(db_session, "Réponse 1.pdf", REPONSE)
    assert [(r["question"], r["document"], r["page"], r["reponse"]) for r in lire()] == [
        (VISITE, "Réponse 1.pdf", 1, "La visite est très fortement recommandée pour le lot 1.")]


def test_sans_question_preparee_rien(client, db_session, test_org):
    _projet(db_session, test_org.id, points=())
    _depose(db_session, "Réponse 1.pdf", REPONSE)
    assert client.get(f"/api/projects/{PID}/questions-repondues").json() == []


def test_le_dossier_d_une_autre_organisation_reste_introuvable(client, db_session, test_org):
    db_session.add(Organization(id="org-autre", name="Autre entreprise (inventée)"))
    db_session.commit()
    _projet(db_session, "org-autre", "proj-autre")
    assert client.get("/api/projects/proj-autre/questions-repondues").status_code == 404
