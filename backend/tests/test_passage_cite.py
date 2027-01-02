"""Le passage du règlement cité sous une pièce : sa phrase entière, et la signature que demande la colonne « Signature ».

Vu sur un vrai règlement (tableaux « Libellés | Signature ») : l'écran citait « elles doivent être accompagnées d'une », et disait l'acte
d'engagement à signer à l'attribution alors que l'acheteur le veut signé dans l'offre. Règlement inventé, de la même forme."""
import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import ProjectDocument
from services.checklist_typology import plan_checklist
from services.rc_article import LecteurRc
from services.signature_demandee import a_rendre_signee, extrait_exige_signature, suite_signee
from tests.test_pieces_demandees import _demande, _piece
from tests.test_pieces_par_lot import AO, _lignes, _refaire, _trames, ao  # noqa: F401

RC = """Article 5 - Les pièces de la candidature
Libellés Signature 
Déclaration sur l'honneur pour justifier que le candidat n'entre dans aucun des cas 
d'interdiction de soumissionner
Oui 
Relevé d'Identité Bancaire Non 
Indication des techniciens ou des organismes techniques, qu'ils soient ou non
intégrés au candidat, et notamment des responsables du
contrôle de la qualité
Non 

Pour présenter leur candidature, les candidats peuvent utiliser le formulaire DC1 (lettre 
de candidature). Il est gratuit.
Article 6 - Les pièces de l'offre
Pièces de l'offre Signature (oui/non)
L'acte d'engagement (AE) et ses annexes Oui 
Le mémoire technique justifiant des dispositions que compte prendre le candidat pour 
mener à bien sa prestation. Ce document sert au jugement.
(Organisation, méthodologie et délais).
Oui 
Le cahier des clauses administratives particulières (CCAP) Non 
Le cahier des clauses techniques particulières (CCTP) Oui 
La décomposition du prix global forfaitaire (DPGF) - sous format xls et pdf Oui

L'offre, qu'elle soit présentée par une entreprise ou par un groupement, devra indiquer tous les sous-
traitants connus lors de son dépôt. Leur acceptation est demandée
à l'acheteur.
Si les offres sont rédigées dans une autre langue, elles doivent être accompagnées d'une
traduction en français.
Le candidat joint aussi :
\uf0b7 une attestation d’assurance couvrant les 
travaux de l’année ;
- un planning
Article 7 - La remise
Le pli est remis avant la date limite. La demande de l'acheteur est satisfaite ou non
"""


@pytest.mark.parametrize("extrait, phrase, signature", [
    # l'analyse s'arrête au bout de la ligne du PDF, ou commence au milieu de la phrase
    ("elles doivent être accompagnées d'une", "Si les offres sont rédigées dans une autre langue, elles doivent être accompagnées d'une "
     "traduction en français.", None),
    ("devra indiquer tous les sous-", "L'offre, qu'elle soit présentée par une entreprise ou par un groupement, devra indiquer tous les "
     "sous-traitants connus lors de son dépôt.", None),
    ("une attestation d'assurance couvrant les", "une attestation d’assurance couvrant les travaux de l’année", None),
    ("un planning", "un planning", None),
    # une ligne du tableau ne déborde pas sur la suivante, et sa réponse n'est pas dans la phrase
    ("L'acte d'engagement (AE)", "L'acte d'engagement (AE) et ses annexes", "oui"),
    ("L'acte d'engagement (AE) et ses annexes Oui", "L'acte d'engagement (AE) et ses annexes", "oui"),
    ("Relevé d'Identité Bancaire", "Relevé d'Identité Bancaire", "non"),
    ("Le mémoire technique justifiant des dispositions que compte prendre le candidat pour",
     "Le mémoire technique justifiant des dispositions que compte prendre le candidat pour mener à bien sa prestation.", "oui"),
    ("Indication des techniciens ou des organismes techniques, qu'ils", "Indication des techniciens ou des organismes techniques, qu'ils soient "
     "ou non intégrés au candidat, et notamment des responsables du contrôle de la qualité", "non"),
    # hors du tableau : après lui, ou sous un autre article
    ("les candidats peuvent utiliser le formulaire DC1", "Pour présenter leur candidature, les candidats peuvent utiliser le formulaire DC1 "
     "(lettre de candidature).", None),
    ("La demande de l'acheteur est satisfaite", "La demande de l'acheteur est satisfaite ou non", None),
    ("Une phrase que le règlement n'écrit pas", "Une phrase que le règlement n'écrit pas", None),
])
def test_la_phrase_entiere_et_la_colonne_signature(extrait, phrase, signature):
    assert LecteurRc(RC).phrase(extrait, 300) == (phrase, signature)


def test_une_phrase_entre_deux_tableaux_n_a_pas_la_reponse_du_suivant():
    texte = ("Libellés Signature\nDéclaration sur l'honneur Oui\nLes candidats utilisent les formulaires DC1 et DC2, ou le DUME.\nPièces de l'offre :\n"
             "Libellés Signature\nL'acte d'engagement (AE) Oui\n")
    assert LecteurRc(texte).phrase("Les candidats utilisent les formulaires DC1 et DC2", 300)[1] is None
    assert LecteurRc(texte).phrase("Déclaration sur l'honneur", 300)[1] == "oui"


@pytest.mark.parametrize("lignes, signature", [("Le bordereau des prix Oui", "oui"), ("Le bordereau des prix Non", "non"),
                                               ("Le bordereau des prix Oui\nLe bordereau des prix Non", None), ("Le mémoire Oui", None)])
def test_une_piece_citee_dans_la_liste_du_dossier_prend_la_reponse_de_sa_ligne(lignes, signature):
    texte = f"Article 4 - Contenu du dossier\nLe bordereau des prix\nLe CCAP\nArticle 6 - Pièces de l'offre\nLibellés Signature\n{lignes}\n"
    assert LecteurRc(texte).phrase("Le bordereau des prix", 300) == ("Le bordereau des prix", signature)


def test_une_phrase_trop_longue_part_de_l_extrait_et_se_coupe_a_un_mot():
    lue, _ = LecteurRc(RC).phrase("devra indiquer tous les sous-", 60)
    assert lue.startswith("… devra indiquer tous les sous-traitants") and lue.endswith("…") and len(lue) <= 60


LONG = """Preuve d'assurance
couvrant la
Responsabilité civile professionnelle

En cas d'appui d'une filiale ou d'une maison mère, les capacités d'entreprises du même groupe ne pourront être prises en considération que si le candidat
apporte la preuve qu'il en disposera pour l'exécution du marché (attestation
sur l'honneur fournie par la société qui met les moyens à disposition).
Une attestation d'assurance, en cours de validité,
couvrant la responsabilité civile professionnelle

Pour les personnes soumises à l'obligation d'assurance de responsabilité décennale prévue
à l'article L241-1 du code des assurances, l'attestation d'assurance obligatoire, prévue à l'article L243-2 du même code, couvrant les
activités correspondant à l'objet du marché."""


def test_une_phrase_trop_longue_ne_commence_pas_en_son_milieu():
    """« Lu dans le dossier : « à l'article L241-1 du code des assurances… » » : le début de la phrase manquait dès qu'elle était longue."""
    def lue(extrait: str) -> str:
        return LecteurRc(LONG).phrase(extrait, 250)[0]
    decennale = lue("à l'article L241-1 du code des assurances, l'attestation")
    assert decennale.startswith("Pour les personnes soumises à l'obligation") and "L241-1" in decennale and decennale.endswith("…") and len(decennale) <= 250
    assert lue("prévue à l'article L243-2 du même code").startswith("… prévue à l'article L243-2 du même code, couvrant les activités")
    assert lue("sur l'honneur fournie par la société qui met") == "attestation sur l'honneur fournie par la société qui met les moyens à disposition"
    listes = ("Article 2.3 - Contenu du dossier\nLa décomposition du prix global et\nforfaitaire (DPGF)\n\nArticle 3.1 - Pièces de l'offre\n"
              "La Décomposition du Prix Global et\nForfaitaire, datée")
    lecteur = LecteurRc(listes)
    assert lecteur.phrase("La Décomposition du Prix Global et", 180)[0] == "La Décomposition du Prix Global et Forfaitaire, datée"
    assert lecteur.article_avant("La Décomposition du Prix Global et") == "Article 3.1 — Pièces de l'offre"
    assert lecteur.article_avant("La décomposition du prix global et") == "Article 2.3 — Contenu du dossier"
    # le même passage, écrit deux fois : celui aux mêmes capitales
    assert lue("couvrant la responsabilité civile professionnelle") == ("Une attestation d'assurance, en cours de validité, couvrant la "
                                                                        "responsabilité civile professionnelle")


def test_un_tableau_lointain_ou_sans_colonne_signature_ne_dit_rien():
    lignes = "\n".join(f"Une pièce numéro {n}" for n in range(100))
    assert LecteurRc(f"Libellés Signature\n{lignes}\nLe planning Oui").phrase("Le planning", 300) == ("Le planning Oui", None)
    assert LecteurRc("Date et signature\nLe planning Oui").phrase("Le planning", 300)[1] is None
    # ni sous l'article suivant, ni d'un bloc à l'autre
    assert LecteurRc("Libellés Signature\nLe RIB Non\nArticle 7 - La remise\nLe planning Oui").phrase("Le planning", 300)[1] is None
    assert LecteurRc("Libellés Signature\nLe planning\n\nLe mémoire Oui").phrase("Le planning", 300) == ("Le planning", None)
    assert LecteurRc("Documents Signé\nLe planning Oui").phrase("Le planning", 300) == ("Le planning", "oui")


ENSEMBLE = ("Article 5 - Contenu des plis\nChaque candidat aura à produire un dossier complet comprenant les pièces énumérées aux articles\n"
            "5.1 et 5.2, datées et signées.\n5.1 - Pièces de la candidature\n- Imprimé DC1 : la lettre de candidature\n"
            "5.2 - Pièces de l'offre\n- L'acte d'engagement, modèle joint au dossier\n5.3 - Visite\nUne attestation de visite, facultative\n")
SUIVANTES = ("Article 4 - Dossier à remettre\nLes candidats remettent les pièces suivantes, complétées, datées et signées par eux :\n"
             "4.1 Candidature\n- La lettre de candidature DC1\n4.2 Offre\n- Le bordereau des prix unitaires\n"
             "Article 5 - Jugement\nLe mémoire technique sert à noter la valeur technique\n")


@pytest.mark.parametrize("texte, extrait, voulu", [
    (ENSEMBLE, "Imprimé DC1 : la lettre", True), (ENSEMBLE, "L'acte d'engagement, modèle joint", True),
    (ENSEMBLE, "Une attestation de visite, facultative", False),                        # l'article 5.3 n'est pas cité
    (SUIVANTES, "La lettre de candidature DC1", True), (SUIVANTES, "Le bordereau des prix unitaires", True),
    (SUIVANTES, "Le mémoire technique sert à noter", False),                            # après la liste
    (ENSEMBLE + "La signature électronique des documents n'est pas exigée au dépôt.\n", "Imprimé DC1 : la lettre", False),
    (SUIVANTES.replace("et signées par eux", "et signées par l'attributaire"), "La lettre de candidature DC1", False),
    ("Article 6 - Envoi\nLes documents signés doivent l'être au format PAdES.\n- La lettre de candidature DC1\n", "La lettre de candidature DC1", False),
    (ENSEMBLE, "Un passage que le règlement n'a pas", False),
])
def test_la_phrase_qui_veut_signees_toutes_les_pieces_d_une_liste(texte, extrait, voulu):
    demande = LecteurRc(texte).signature_d_ensemble(extrait)
    assert (demande is not None) is voulu and (not voulu or "datées et signées" in demande)


def test_la_reponse_de_la_colonne_se_lit_comme_une_demande():
    assert extrait_exige_signature("L'acte d'engagement (signature : oui)")
    assert not extrait_exige_signature("L'acte d'engagement (signature : non)")


@pytest.mark.parametrize("type_, extrait, voulu", [
    ("dpgf_template", "La DPGF - sous format xls et pdf (signature : oui)", True),
    ("dpgf_template", "La DPGF, datée et signée", True),
    ("dpgf_template", "La DPGF (signature : non)", False),
    ("dpgf_template", "La DPGF, l'acte d'engagement daté et signé", False),         # une autre pièce de la même phrase
    ("dpgf_template", "L'acte d'engagement signé, la DPGF", False),
    ("memoire_technique", "Un mémoire technique signé", True),
    ("pouvoir", "Le pouvoir du signataire", False),
    ("urssaf", "L'attestation (signature : oui)", False),                            # rien à signer pour l'entreprise
    ("dpgf_template", None, False),
])
def test_ce_qui_se_rend_signe_sans_case_a_cocher(type_, extrait, voulu):
    assert a_rendre_signee(type_, extrait) is voulu


def test_le_dc1_cite_la_declaration_qui_le_demande():
    """Le DC1 est un modèle au choix ; la déclaration sur l'honneur, elle, est demandée, et signée : c'est son passage qui se cite."""
    honneur = _demande("Déclaration sur l'honneur", _piece("declaration_honneur"))
    dc1 = _demande("Un DC1 peut servir", _piece("dc1", si="au_choix"))
    honneur.source_excerpt, dc1.source_excerpt = "Déclaration sur l'honneur pour justifier", "peuvent utiliser le formulaire DC1"
    [ligne] = plan_checklist([dc1, honneur]).lines
    assert (ligne.canonical_type, ligne.source_excerpt) == ("dc1", "Déclaration sur l'honneur pour justifier")
    dc1 = _demande("Le DC1", _piece("dc1"))
    dc1.source_excerpt = "Le formulaire DC1"
    assert plan_checklist([dc1, honneur]).lines[0].source_excerpt == "Le formulaire DC1"          # demandés tous les deux : le sien
    honneur.source_excerpt = "Déclaration sur l'honneur datée et signée"
    assert plan_checklist([dc1, honneur]).lines[0].source_excerpt == "Déclaration sur l'honneur datée et signée"


def _demander(db, org, *demandes):
    db.query(ComplianceItem).delete()
    db.add(ProjectDocument(project_id=AO, type="rc", file_name="RC.pdf", file_url="rc.pdf", extracted_text=RC))
    for piece, extrait in demandes:
        db.add(ComplianceItem(project_id=AO, exigence_text=f"Fournir : {piece['type']}", category="offre", priority="obligatoire", lot="_commun",
                              status="non_couvert", source_document="RC.pdf", source_excerpt=extrait, piece=piece))
    db.commit()
    _refaire(db, org)


def test_la_liste_des_pieces_le_dit(client, ao, test_org, tmp_path):  # noqa: F811
    for nom in ("CCAP.pdf", "CCTP.pdf"):
        (tmp_path / nom).write_bytes(b"%PDF-1.4")
    _trames(ao, ("CCAP.pdf", "ccap", ["all"]), ("CCTP.pdf", "cctp", ["all"]), ("DPGF.xlsx", "dpgf_template", ["all"]))
    _demander(ao, test_org, (_piece("acte_engagement"), "L'acte d'engagement (AE)"), (_piece("dpgf"), "La décomposition du prix global forfaitaire (DPGF)"),
              (_piece("autre", "CCAP"), "Le cahier des clauses administratives particulières (CCAP)"), (_piece("rib"), "Relevé d'Identité Bancaire Non"),
              (_piece("autre", "CCTP"), "Le cahier des clauses techniques particulières (CCTP)"),
              (_piece("autre", "Traduction"), "elles doivent être accompagnées d'une"),
              (_piece("memoire_technique"), "Le mémoire technique justifiant des dispositions que compte"))
    lues = {l["details"]: l for l in client.get(f"/api/projects/{AO}/checklist").json()}
    dit = {nom: (l["signature_required"], l["signature_demandee"], l["status"]) for nom, l in lues.items()}
    ae = _lignes(client, "acte_engagement_template")
    assert ae and all(l["signature_required"] and l["source_in_rc"] == "L'acte d'engagement (AE) et ses annexes (signature : oui)" for l in ae)
    assert ae[0]["source_article"] == "Article 6 — Les pièces de l'offre"
    assert dit["CCAP"] == (False, False, "present") and dit["CCTP"] == (True, False, "manquant")      # le CCTP se rend signé : il se dépose
    [dpgf] = _lignes(client, "dpgf_template")
    assert (dpgf["signature_required"], dpgf["signature_demandee"]) == (False, True) and "sous format xls et pdf" in dpgf["source_in_rc"]
    [memoire] = _lignes(client, "memoire_technique")
    assert memoire["signature_demandee"]
    assert lues["Traduction"]["source_in_rc"].startswith("Si les offres sont rédigées dans une autre langue")


def test_la_liste_a_signer_en_entier_le_dit_sur_chaque_piece_que_l_entreprise_remplit(client, ao, test_org):  # noqa: F811
    ao.query(ComplianceItem).delete()
    ao.add(ProjectDocument(project_id=AO, type="rc", file_name="RC3.pdf", file_url="rc3.pdf", extracted_text=ENSEMBLE + "5.2 - Suite\n- L'extrait Kbis\n"))
    for piece, extrait in ((_piece("dc1"), "Imprimé DC1 : la lettre"), (_piece("acte_engagement"), "L'acte d'engagement, modèle joint"),
                           (_piece("kbis"), "L'extrait Kbis")):
        ao.add(ComplianceItem(project_id=AO, exigence_text=f"Fournir : {piece['type']}", category="offre", priority="obligatoire", lot="_commun",
                              status="non_couvert", source_document="RC3.pdf", source_excerpt=extrait, piece=piece))
    ao.commit()
    _refaire(ao, test_org)
    signees = {l["document_type_required"]: (l["signature_required"], l["source_in_rc"]) for l in client.get(f"/api/projects/{AO}/checklist").json()}
    demande = ("(« Chaque candidat aura à produire un dossier complet comprenant les pièces énumérées aux articles 5.1 et 5.2, datées et signées », "
               "signature : oui)")
    assert signees["dc1_template"] == (True, f"Imprimé DC1 : la lettre de candidature {demande}")
    assert signees["acte_engagement_template"] == (True, f"L'acte d'engagement, modèle joint au dossier {demande}")
    assert signees["kbis"] == (False, "L'extrait Kbis")


def test_la_phrase_ne_change_pas_ce_que_l_extrait_demande(client, ao, test_org):  # noqa: F811
    """« L'acte d'engagement, puis le pouvoir signé » : la phrase entière ferait signer l'acte d'engagement, dont elle ne le dit pas."""
    ao.query(ComplianceItem).delete()
    ao.add(ProjectDocument(project_id=AO, type="rc", file_name="RC2.pdf", file_url="rc2.pdf",
                           extracted_text="Article 1 - L'offre\nElle comprend l'acte d'engagement du candidat puis\nle pouvoir signé du mandataire."))
    ao.add(ComplianceItem(project_id=AO, exigence_text="Fournir l'acte", category="offre", priority="obligatoire", lot="_commun", status="non_couvert",
                          source_document="RC2.pdf", source_excerpt="l'acte d'engagement du candidat puis", piece=_piece("acte_engagement")))
    ao.commit()
    _refaire(ao, test_org)
    ae = ao.query(ChecklistItem).filter_by(project_id=AO, document_type_required="acte_engagement_template").all()
    assert ae and {l.source_in_rc for l in ae} == {"l'acte d'engagement du candidat puis"}


@pytest.mark.parametrize("extrait, suite, voulu", [
    ("L’acte d’engagement (AE), conforme au modèle", " auquel est annexé le bordereau\nde prix, dûment complétés, datés et signés par le candidat", True),
    ("L'acte d'engagement", ", dûment complété, daté et signé", True), ("La déclaration", " complétée, datée et\nsignée", True),
    ("- L'acte d'engagement", " et ses annexes signés", True),
    ("L'acte d'engagement", " puis le pouvoir signé du mandataire", False), ("L'acte d'engagement", " et les DC4 des sous-traitants signés", False),
    ("L'acte d'engagement", ". Les annexes sont signées", False), ("L'acte d'engagement", " complété", False), ("", " signé", False),
])
def test_l_extrait_coupe_avant_signe(extrait, suite, voulu):
    assert suite_signee(extrait, f"{extrait}{suite}") is voulu
    assert not suite_signee(extrait, f"Selon le cas, {extrait}{suite}")         # la phrase parle d'abord d'autre chose


def test_l_extrait_coupe_avant_signes_se_lit_en_entier(client, ao, test_org):  # noqa: F811
    """Vu sur un vrai règlement : l'IA s'arrête à la fin d'une ligne, la suivante veut l'acte d'engagement et son bordereau signés."""
    ao.query(ComplianceItem).delete()
    phrase = "L'acte d'engagement, conforme au modèle joint, auquel est annexé le bordereau des prix, complétés, datés et signés par le candidat"
    ao.add(ProjectDocument(project_id=AO, type="rc", file_name="RC2.pdf", file_url="rc2.pdf",
                           extracted_text=f"Article 5 - L'offre\nElle comprend :\n- {phrase} ;\n- Le mémoire technique."))
    ao.add(ComplianceItem(project_id=AO, exigence_text="Remettre l'acte d'engagement", category="offre", priority="obligatoire", lot="_commun",
                          status="non_couvert", source_document="RC2.pdf", source_excerpt="L'acte d'engagement, conforme au modèle joint",
                          piece=_piece("acte_engagement")))
    ao.commit()
    _refaire(ao, test_org)
    lignes = _lignes(client, "acte_engagement_template")
    assert [(l["signature_required"], l["source_in_rc"]) for l in lignes] == [(True, phrase)]


def test_la_suite_signee_ne_rend_pas_la_piece_facultative(client, ao, test_org):  # noqa: F811
    extrait, suite = "L'acte d'engagement", " daté et signé, le cas échéant par le mandataire du groupement"
    ao.query(ComplianceItem).delete()
    ao.add(ProjectDocument(project_id=AO, type="rc", file_name="RC2.pdf", file_url="rc2.pdf",
                           extracted_text=f"Article 5 - L'offre\nElle comprend :\n- {extrait}{suite} ;\n- Le mémoire technique."))
    ao.add(ComplianceItem(project_id=AO, exigence_text=f"Remettre {extrait}", category="offre", priority="obligatoire", lot="_commun",
                          status="non_couvert", source_document="RC2.pdf", source_excerpt=extrait, piece=_piece("acte_engagement")))
    ao.commit()
    _refaire(ao, test_org)
    [ligne] = _lignes(client, "acte_engagement_template")
    assert (ligne["signature_required"], ligne["obligation"]) == (True, "obligatoire")


@pytest.mark.parametrize("phrase", [
    "La déclaration sur l'honneur attestant que l'attributaire ne se trouve pas dans un cas d'exclusion des articles L. 2141-1 et R. 2143-6 du code.",
    "L'attestation de fourniture des déclarations sociales prévue à l'article L.\n243-15 du code de la sécurité sociale (articles D. 8222-5 à 8).",
])
def test_un_article_de_loi_ne_coupe_pas_la_phrase(phrase):
    """« … mentionné aux articles L. » : le passage s'arrêtait au point de « L. 2141-1 »."""
    lue, _ = LecteurRc(f"5-5. Attribution\n{phrase} Autre phrase.").phrase(phrase.split(" L.")[0], 400)
    assert lue == " ".join(phrase.split())


def test_un_lot_nomme_par_une_lettre_finit_sa_phrase():
    lue, _ = LecteurRc("Le candidat répond au lot L. 12 jours suffisent.").phrase("Le candidat répond au lot", 400)
    assert lue == "Le candidat répond au lot L."


@pytest.mark.parametrize("case", ["❑", "☐", "□", "▢", "❒", "❏", "\uf06f"])
def test_une_liste_a_cases_finit_chaque_piece_a_la_suivante(case):
    """Une liste de contrôle, une case devant chaque pièce : sous « Fiches techniques », l'écran citait les cinq pièces d'après."""
    pieces = ("Les fiches techniques des produits", "CVs, diplômes, attestations de formation", "Cas groupement et/ou sous-traitance le cas échéant")
    lecteur = LecteurRc("Article 6 – Contenu de l'offre\n" + "".join(f"{case} {p}\n" for p in pieces))
    assert [lecteur.phrase(p, 300)[0] for p in pieces] == list(pieces)
