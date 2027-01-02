"""Les formulaires de l'acheteur, l'identité de l'entreprise écrite d'avance (`services/formulaire_prerempli.py`). Textes inventés, aux formes
relevées sur 41 vrais formulaires (actes d'engagement, DC1, DC2, DC4, fiche contacts, attestations de visite)."""
import io
import time

import pytest
from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, RGBColor

from services import cases_word
from services import formulaire_prerempli as fp
from services.cadre_rempli import CadreIllisible

SOCIETE = dict(nom="SARL Menuiserie Dupont", siret="12345678200012", adresse="12 rue des Tilleuls\n56100 Lorient", forme="SARL", capital=50000,
               greffe="Lorient", ape="4332A", courriel="contact@dupont.example", telephone="02 97 00 00 00", dirigeant="Camille Martin",
               fonction="Gérante")
ARTISAN = {**SOCIETE, "nom": "Camille Martin", "forme": "Entrepreneur individuel", "capital": None, "greffe": ""}
POINTS = "……………………………………"


def _word(*blocs) -> bytes:
    """Un texte : un paragraphe ; une liste : un tableau, une rangée par ligne."""
    doc = Document()
    for bloc in blocs:
        if isinstance(bloc, str):
            doc.add_paragraph(bloc)
            continue
        tableau = doc.add_table(len(bloc), max(map(len, bloc)))
        for rangee, textes in zip(tableau.rows, bloc):
            for cellule, texte in zip(rangee.cells, textes):
                cellule.text = texte
    return _octets(doc)


def _octets(doc) -> bytes:
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


def _lire(octets: bytes) -> list[str]:
    """Un paragraphe par ligne ; une rangée, ses cases séparées par « | »."""
    lignes = []
    doc = Document(io.BytesIO(octets))
    for el in doc.element.body:
        if el.tag == qn("w:p"):
            lignes.append(fp._vue(el)[0])
        elif el.tag == qn("w:tbl"):
            lignes += [" | ".join(fp._ecrit(tc) for tc in tr.iter(qn("w:tc"))) for tr in el.iter(qn("w:tr"))]
    return [ligne for ligne in lignes if ligne.strip()]


def _remplir(*blocs, qui=SOCIETE, **options):
    return fp.preremplir(_word(*blocs), fp.identite_de(**qui), **options)


def _lignes(*blocs, qui=SOCIETE, **options) -> list[str]:
    return _lire(_remplir(*blocs, qui=qui, **options).octets)


# ── Les formes d'un formulaire ────────────────────────────────────────────────

def test_le_document_de_candidature_ecrit_par_l_acheteur():
    """Vu sur un vrai dossier : la forme et l'adresse étaient remplies, la raison sociale et le signataire non."""
    demande = "Nom et prénom du représentant légal – fonction - habilité à engager le candidat et signataire de l'acte d'engagement."
    assert _lignes("PRESENTATION DU CANDIDAT INDIVIDUEL", [
        ("Raison ou dénomination sociale\xa0", ""), ("Forme juridique (SA, EI, EURL…)", ""), (demande, ""), ("Désignation du sous-traitant (si concerné)", "")],
        "PRESENTATION DU GROUPEMENT", [("Désignation du Mandataire :", ""), ("Raison ou dénomination sociale", ""), (demande, "")])[1:] == [
        "Raison ou dénomination sociale\xa0 | SARL Menuiserie Dupont", "Forme juridique (SA, EI, EURL…) | SARL", f"{demande} | Camille Martin, Gérante",
        "Désignation du sous-traitant (si concerné) | ", "PRESENTATION DU GROUPEMENT", "Désignation du Mandataire : | ", "Raison ou dénomination sociale | ",
        f"{demande} | "]


def test_un_tableau_a_deux_colonnes():
    """La fiche contacts : un libellé, une case à remplir."""
    r = _remplir("FICHE CONTACTS", [
        ("Identification de la société", "Identification de la société"), ("Nom, civilité / Raison sociale :", "[…]"),
        ("Nom / prénom et qualité de la personne habilitée à signer le marché :", "[…]"), ("Adresse :", "[…]"), ("Code postal :", "[…]"),
        ("Ville :", "[…]"), ("Téléphone :", "……"), ("Courriel :", ""), ("Numéro SIRET :", "________"), ("Numéro TVA Intracommunautaire :", "[…]"),
        ("Code NAF/APE :", "[…]"), ("Service et nom de la personne à contacter pour l’exécution technique du marché :", ""), ("Service :", "[…]"),
        ("Nom /prénom :", "[…]"), ("Adresse :", "[…]"), ("Téléphone :", "[…]")])
    assert _lire(r.octets)[2:] == [
        "Nom, civilité / Raison sociale : | SARL Menuiserie Dupont",
        "Nom / prénom et qualité de la personne habilitée à signer le marché : | Camille Martin, Gérante", "Adresse : | 12 rue des Tilleuls",
        "Code postal : | 56100", "Ville : | Lorient", "Téléphone : | 02 97 00 00 00", "Courriel : | contact@dupont.example",
        "Numéro SIRET : | 123 456 782 00012", "Numéro TVA Intracommunautaire : | FR11 123 456 782", "Code NAF/APE : | 4332A",
        "Service et nom de la personne à contacter pour l’exécution technique du marché : | ", "Service : | […]", "Nom /prénom : | […]",
        "Adresse : | […]", "Téléphone : | […]"]
    assert r.remplis == ["raison sociale", "adresse", "téléphone", "courriel", "SIRET", "code APE", "numéro de TVA", "nom du signataire",
                         "qualité du signataire"]
    assert r.a_renseigner == []


def test_des_phrases_a_trous_et_leurs_renvois():
    assert _lignes(f"Je soussigné (e) {POINTS}\t(2)", f"Agissant au nom et pour le compte de la société {POINTS}\t(3)", f"au capital de {POINTS}",
                   f"Ayant son Siège Social à {POINTS}\t(4)", f"Numéro d’Identité d’Etablissement (SIRET) : {POINTS}",
                   f"Code Activité Economique Principale (APE) : {POINTS}", f"au Registre du Commerce et des Sociétés : {POINTS}",
                   f"au Répertoire des Métiers : {POINTS}") == [
        "Je soussigné (e) Camille Martin\t(2)", "Agissant au nom et pour le compte de la société SARL Menuiserie Dupont\t(3)",
        "au capital de 50 000 €", "Ayant son Siège Social à 12 rue des Tilleuls 56100 Lorient\t(4)",
        "Numéro d’Identité d’Etablissement (SIRET) : 123 456 782 00012", "Code Activité Economique Principale (APE) : 4332A",
        "au Registre du Commerce et des Sociétés : RCS Lorient 123 456 782", f"au Répertoire des Métiers : {POINTS}"]


def test_la_societe_pour_le_nom_et_le_compte_de_laquelle_il_agit():
    """L'acte d'engagement des services de l'État : la société, puis une ligne pointillée au-dessous."""
    assert _lignes("Je soussigné(e),", "Prénom NOM :\t", "Agissant en mon nom personnel ou sous le nom de :", "\t",
                   "Agissant pour le nom et le compte de la Société (intitulé complet et forme juridique de la société) :", "\t", "Au capital de :\t")[1:] == [
        "Prénom NOM :\tCamille Martin", "Agissant en mon nom personnel ou sous le nom de :",
        "Agissant pour le nom et le compte de la Société (intitulé complet et forme juridique de la société) : SARL Menuiserie Dupont",
        "Au capital de :\t50 000 €"]


def test_plusieurs_places_sur_une_ligne():
    assert _lignes("Identification du titulaire", f"Raison sociale : {POINTS}", f"Code postal : {POINTS} Ville : {POINTS}",
                   f"SARL au capital de {POINTS} €, immatriculée au RCS de {POINTS} sous le n° {POINTS}")[1:] == [
        "Raison sociale : SARL Menuiserie Dupont", "Code postal : 56100 Ville : Lorient",
        f"SARL au capital de {POINTS} €, immatriculée au RCS de Lorient sous le n° 123 456 782"]


def test_un_libelle_sans_rien_derriere():
    """Le DC1 et le DC2 du ministère : la valeur suit les deux-points."""
    assert _lignes(
        "D - Présentation du candidat", "Le candidat se présente seul :",
        "[Indiquer le nom commercial et la dénomination sociale du candidat individuel, les adresses de son établissement et de son siège social.]",
        "Nom commercial et dénomination sociale de l’unité ou de l’établissement qui exécutera la prestation :",
        "Adresses postale et du siège social (si elle est différente de l’adresse postale) :", "Adresse électronique :",
        "Numéros de téléphone et de télécopie :",
        "Numéro SIRET, à défaut, un numéro d’identification européen ou international ou propre au pays d’origine :",
        "Le candidat est un groupement d’entreprises :", "Adresse internet :")[3:] == [
        "Nom commercial et dénomination sociale de l’unité ou de l’établissement qui exécutera la prestation : SARL Menuiserie Dupont",
        "Adresses postale et du siège social (si elle est différente de l’adresse postale) : 12 rue des Tilleuls 56100 Lorient",
        "Adresse électronique : contact@dupont.example", "Numéros de téléphone et de télécopie : 02 97 00 00 00",
        "Numéro SIRET, à défaut, un numéro d’identification européen ou international ou propre au pays d’origine : 123 456 782 00012",
        "Le candidat est un groupement d’entreprises :", "Adresse internet :"]


ATTRI1 = (
    "B1 - Identification et engagement du titulaire ou du groupement titulaire", "☐ Le signataire",
    "☐ s’engage, sur la base de son offre et pour son propre compte ;",
    "[Indiquer le nom commercial et la dénomination sociale du soumissionnaire, les adresses de son établissement et de son siège social]",
    "☐ engage la société ……………………… sur la base de son offre ;",
    "[Indiquer le nom commercial et la dénomination sociale du soumissionnaire, son adresse électronique et son numéro SIRET]",
    "☐ l’ensemble des membres du groupement s’engagent, sur la base de l’offre du groupement ;",
    "[Indiquer le nom commercial et la dénomination sociale de chaque membre du groupement]", "B3 - Compte (s) à créditer :",
    "Nom de l’établissement bancaire :", "Numéro de compte :", "C1 – Signature du marché par le titulaire individuel :",
    [("Nom, prénom et qualité du signataire (*)", "Lieu et date de signature", "Signature"), ("", "", "")],
    "C2 - Les membres du groupement désignent le mandataire suivant :",
    [("Nom, prénom et qualité du signataire (*)", "Lieu et date de signature", "Signature"), ("", "", "")])
def test_la_note_du_formulaire_demande_aussi_la_fonction():
    tableau = [["RAISON SOCIALE :", ""], ["SIRET* :", ""], ["REPRESENTÉ PAR** :", ""]]
    notes = ("* Ou n° de TVA intracommunautaire", "** Prénom, nom et fonction.")
    assert _lignes("IDENTIFICATION DU TITULAIRE", tableau, *notes)[3] == "REPRESENTÉ PAR** : | Camille Martin, Gérante"
    for autres in (("* Prénom, nom et fonction.", "** Ou son mandataire."), ("Prénom, nom et fonction.",), ("** Prénom et nom.",)):
        assert _lignes("IDENTIFICATION DU TITULAIRE", tableau, *autres)[3] == "REPRESENTÉ PAR** : | Camille Martin"


IDENTITE = ("12 rue des Tilleuls 56100 Lorient\nAdresse électronique : contact@dupont.example\nTéléphone : 02 97 00 00 00\n"
            "SIRET : 123 456 782 00012")


def test_l_acte_d_engagement_du_ministere():
    """La société s'écrit sous « engage la société », jamais sous « pour son propre compte », ni dans les lignes d'un groupement ; la signature
    est la première, le compte bancaire reste vide."""
    lignes = _lignes(*ATTRI1)
    assert lignes[4] == "☐ engage la société SARL Menuiserie Dupont sur la base de son offre ;"
    assert lignes[6] == f"SARL Menuiserie Dupont\n{IDENTITE}"
    assert sum("Dupont" in ligne for ligne in lignes) == 2
    assert lignes[10:12] == ["Nom de l’établissement bancaire :", "Numéro de compte :"]
    assert [ligne for ligne in lignes if "Camille" in ligne] == ["Camille Martin, Gérante |  | "]
    assert lignes.index("Camille Martin, Gérante |  | ") < lignes.index("C2 - Les membres du groupement désignent le mandataire suivant :")


def test_un_entrepreneur_individuel_s_engage_pour_son_propre_compte():
    lignes = _lignes(*ATTRI1, qui=ARTISAN)
    assert lignes[4] == f"Camille Martin\n{IDENTITE}"
    assert "☐ engage la société ……………………… sur la base de son offre ;" in lignes


def test_sans_forme_juridique_on_ne_choisit_pas_a_sa_place():
    r = _remplir(*ATTRI1, qui={**SOCIETE, "forme": ""})
    assert (r.remplis, r.a_renseigner) == ([], ["forme juridique"])
    assert r.octets == _word(*ATTRI1) or _lire(r.octets) == _lire(_word(*ATTRI1))


@pytest.mark.parametrize("qui, ecrite, vide", [(SOCIETE, 1, 0), (ARTISAN, 0, 1)])
def test_deux_tableaux_un_par_statut(qui, ecrite, vide):
    tableau = [("Nom commercial et dénomination sociale", ""), ("Adresse", ""), ("Numéro de SIRET", "")]
    lignes = _lignes("2 - Identification du co-contractant", "Le signataire (Candidat individuel),", [("M / Mme", ""), ("Agissant en qualité de", "")],
                     "m'engage sur la base de mon offre et pour mon propre compte ;", tableau,
                     "engage la société ..................................... sur la base de son offre ;", tableau,
                     "Le mandataire (Candidat groupé),", [("M / Mme", ""), ("Agissant en qualité de", "")], tableau, qui=qui)
    assert lignes[2:4] == ["M / Mme | Camille Martin", "Agissant en qualité de | Gérante"]
    blocs = [lignes[5:8], lignes[9:12]]
    assert blocs[ecrite] == [f"Nom commercial et dénomination sociale | {qui['nom']}", "Adresse | 12 rue des Tilleuls 56100 Lorient",
                             "Numéro de SIRET | 123 456 782 00012"]
    assert blocs[vide] == ["Nom commercial et dénomination sociale | ", "Adresse | ", "Numéro de SIRET | "]
    assert lignes[13:] == ["M / Mme | ", "Agissant en qualité de | ", *blocs[vide]]


def test_les_deux_statuts_puis_les_memes_lignes_pour_tous():
    lignes = _lignes("Identification du titulaire", "☐ s’engage pour son propre compte ;", "☐ engage la société          sur la base de son offre ;",
                     "Nom commercial : ", "SIRET : ")
    assert lignes[2:] == ["☐ engage la société SARL Menuiserie Dupont sur la base de son offre ;", "Nom commercial : SARL Menuiserie Dupont",
                          "SIRET : 123 456 782 00012"]


VIDE = "\u2002" * 5                                # un champ de formulaire Word, encore vide
_LA_SIENNE = (f"Madame, Monsieur {VIDE}", f"agissant en qualité de {VIDE}",
              f"pour le compte de la Société {VIDE} (Intitulé complet et forme juridique de la Société)", "☐ Groupement de producteurs agricoles\t☐ Artisan",
              f"ayant son siège social à {VIDE}", f"N° S.I.R.E.T. (14 chiffres) {VIDE}")
TROIS_RUBRIQUES = (
    "Article 1er – CONTRACTANT", "Veuillez compléter la rubrique vous concernant :",
    "Vous êtes une entreprise individuelle", "Je soussigné,", f"Madame, Monsieur {VIDE}", "agissant en mon nom personnel,", f"domicilié à {VIDE}",
    f"N° S.I.R.E.T. (14 chiffres) {VIDE}",
    "Vous êtes une société (ou un groupement d’intérêt économique)", "Nous soussignés,", *_LA_SIENNE,
    "Vous êtes un groupement d’opérateurs économiques", "Remplir ici les informations relatives au mandataire.", *_LA_SIENNE,
    "Article 4 - PAIEMENTS", "Cotraitant 1 (Mandataire)", f"Au nom de : {VIDE}", "Cotraitant 2", f"Au nom de : {VIDE}",
    "Article 7 – SIGNATURE DU CANDIDAT", f"La société {VIDE}, représentée par {VIDE}",
    "ANNEXE N° 1 À L’ACTE D’ENGAGEMENT", "OPÉRATEURS ÉCONOMIQUES MEMBRES DU GROUPEMENT CANDIDAT", "Cotraitant n° 1",
    f"Nom commercial et dénomination sociale {VIDE}", f"Numéro de téléphone {VIDE}", f"Numéro de SIRET {VIDE}")


def _ecrites(*blocs, qui=SOCIETE) -> dict[int, str]:
    """Les lignes que Synorix a changées, par leur rang."""
    return {i: lue for i, (lue, vierge) in enumerate(zip(_lignes(*blocs, qui=qui), blocs)) if lue != vierge}


def test_trois_rubriques_la_societe_ne_remplit_que_la_sienne():
    """« Vous êtes une entreprise individuelle », « une société », « un groupement » (vu sur un vrai acte d'engagement) : seule l'adresse
    s'écrivait dans l'acte, et le SIRET partait dans l'annexe des cotraitants."""
    assert _ecrites(*TROIS_RUBRIQUES) == {
        10: "Madame, Monsieur Camille Martin", 11: "agissant en qualité de Gérante",
        12: "pour le compte de la Société SARL Menuiserie Dupont (Intitulé complet et forme juridique de la Société)",
        14: "ayant son siège social à 12 rue des Tilleuls 56100 Lorient", 15: "N° S.I.R.E.T. (14 chiffres) 123 456 782 00012",
        30: "La société SARL Menuiserie Dupont, représentée par Camille Martin"}


def test_trois_rubriques_l_entrepreneur_individuel_ne_remplit_que_la_sienne():
    assert list(_ecrites(*TROIS_RUBRIQUES, qui=ARTISAN)) == [4, 6, 7, 30]


def test_trois_rubriques_sans_la_forme_juridique_aucune():
    r = _remplir(*TROIS_RUBRIQUES, qui={**SOCIETE, "forme": ""})
    assert r.a_renseigner == ["forme juridique"]
    assert list(_ecrites(*TROIS_RUBRIQUES, qui={**SOCIETE, "forme": ""})) == [30]


def test_une_seule_rubrique_n_est_pas_un_choix():
    """« Vous êtes une société » sans autre rubrique : rien à choisir, le formulaire se lit comme les autres."""
    assert list(_ecrites("Vous êtes un groupement d’opérateurs économiques", "Identification du candidat", f"Raison sociale : {VIDE}")) == [2]


@pytest.mark.parametrize("titre, sous_titre, remplie", [
    ("ANNEXE N° 1", "Cette annexe est à renseigner par les entrepreneurs candidatant en groupement", False),
    ("ANNEXE N° 2", "À remplir en cas de groupement conjoint", False),
    ("ANNEXE N° 3 – Désignation des cotraitants", "Le candidat :", False),
    ("ANNEXE N° 4 – Fiche de contact", "Le candidat :", True)])
def test_l_annexe_des_groupements_reste_vide(titre, sous_titre, remplie):
    assert bool(_ecrites(titre, sous_titre, f"Raison sociale : {VIDE}", f"SIRET : {VIDE}")) is remplie


@pytest.mark.parametrize("sigle, ecrit", [("N° S.I.R.E.T.", "123 456 782 00012"), ("N° S.I.R.E.N.", "123 456 782"), ("Code A.P.E.", "4332A")])
def test_un_sigle_ecrit_lettre_par_lettre(sigle, ecrit):
    assert _ecrites("Identification du candidat", f"{sigle} : {VIDE}") == {1: f"{sigle} : {ecrit}"}


# ── À qui parle une ligne ─────────────────────────────────────────────────────

def test_ni_l_acheteur_ni_le_cotraitant_ni_le_sous_traitant():
    lignes = [("Raison sociale", "[…]"), ("Adresse", "[…]"), ("Téléphone", "[…]"), ("SIRET", "[…]")]
    lues = _lignes("Identification de l’acheteur", lignes[1:], "Identification du titulaire ou du groupement", lignes, "Cotraitant n°1", lignes,
                   "Sous-traitant", lignes)
    assert lues[1:4] == ["Adresse | […]", "Téléphone | […]", "SIRET | […]"]
    assert lues[5:9] == ["Raison sociale | SARL Menuiserie Dupont", "Adresse | 12 rue des Tilleuls 56100 Lorient", "Téléphone | 02 97 00 00 00",
                         "SIRET | 123 456 782 00012"]
    assert "Dupont" not in " ".join(lues[9:])


EN_TROIS_PARTIES = (
    "A) PARTIE RESERVEE A L’ADMINISTRATION", "A.2 - Signataire du marché :", f"Adresse du siège : {POINTS}", "B) PARTIE RESERVEE AU PRESTATAIRE",
    "Je soussigné,\t\t\t\tFonction : ", "Agissant pour mon propre compte ou pour le compte de ___________",
    "Mandataire du groupement solidaire / conjoint* :", "(* rayer la mention inutile)", "Dont le siège est :", "Numéro de téléphone :\t\tFax :\tEmail :",
    "Immatriculée :\t\t- au SIRET sous le n° \t\t:", "\t\t\t- code d’activité économique APE \t:", "C) PARTIE RESERVEE A L’ADMINISTRATION",
    "Est acceptée la présente offre de la société …………………… pour valoir acte d’engagement.")


def test_les_parties_de_l_administration_et_celle_du_prestataire():
    """Vu sur l'acte d'engagement d'un hôpital : le nom de l'entreprise à la place du signataire public, rien dans sa propre partie."""
    lues = _lignes(*EN_TROIS_PARTIES)
    assert [lues[i] for i in (1, 2, 6, 7, 13)] == [EN_TROIS_PARTIES[i] for i in (1, 2, 6, 7, 13)]
    assert lues[4:6] == ["Je soussigné,\tCamille Martin\tFonction : Gérante", "Agissant pour mon propre compte ou pour le compte de SARL Menuiserie Dupont"]
    assert lues[8:12] == ["Dont le siège est : 12 rue des Tilleuls 56100 Lorient", "Numéro de téléphone :\t02 97 00 00 00\tFax :\tEmail : contact@dupont.example",
                          "Immatriculée :\t\t- au SIRET sous le n° \t\t: 123 456 782 00012", "\t\t\t- code d’activité économique APE \t: 4332A"]


@pytest.mark.parametrize("forme, ecrit, champs", [("Entrepreneur individuel", "___________", []), ("", "___________", ["forme juridique"])])
def test_pour_le_compte_de_qui_on_ne_le_devine_pas(forme, ecrit, champs):
    lues = _remplir("Je soussigné,\t\tFonction : ", "Agissant pour mon propre compte ou pour le compte de ___________", qui={**SOCIETE, "forme": forme})
    assert _lire(lues.octets)[1] == f"Agissant pour mon propre compte ou pour le compte de {ecrit}"
    assert lues.a_renseigner == champs


@pytest.mark.parametrize("forme, ecrit", [("SARL", "SARL Menuiserie Dupont"), ("Entrepreneur individuel", POINTS), ("", POINTS)])
def test_les_deux_statuts_sur_deux_lignes_puis_ce_qui_suit(forme, ecrit):
    """« Agissant ☐ Pour mon compte ☐ Pour le compte de : » n'est pas un compte bancaire : l'adresse et le SIRET, dessous, sont les siens."""
    blocs = (f"Nom de l'entreprise : {POINTS}", f"Désignation du signataire du marché : {POINTS}", "CONTRACTANT UNIQUE", f"Je soussigné (nom, prénoms) : {POINTS}",
             "Agissant\t☐ Pour mon compte", f"☐ Pour le compte de : {POINTS}", f"Adresse du siège social et téléphone : {POINTS}", f"SIRET : {POINTS}",
             "CO-CONTRACTANTS GROUPÉS", "Nous, co-traitants soussignés :", f"☐ Agissant pour le compte de : {POINTS}", f"SIRET : {POINTS}")
    lues = _lignes(*blocs, qui={**SOCIETE, "forme": forme})
    assert lues[1] == "Désignation du signataire du marché : Camille Martin" and lues[3] == "Je soussigné (nom, prénoms) : Camille Martin"
    assert lues[5] == f"☐ Pour le compte de : {ecrit}"
    assert lues[6].startswith("Adresse du siège social et téléphone : 12 rue des Tilleuls 56100 Lorient") and POINTS not in lues[7]
    assert lues[10:] == [f"☐ Agissant pour le compte de : {POINTS}", f"SIRET : {POINTS}"]
    vides = fp.encore_vides(_word(*lues[:5], f"☐ Pour le compte de : {POINTS}", *lues[6:]), _word(*blocs))
    assert vides == []                                              # qui agit pour son propre compte laisse cette ligne


def test_l_attestation_de_visite_nomme_l_entreprise_pas_le_visiteur():
    phrase = f"Monsieur / Madame {POINTS} de l’entreprise %s a pris connaissance sur place des spécificités du site."
    assert _lignes(phrase % POINTS, f"Visite effectuée avec {POINTS}", attestation=True) == [
        phrase % "SARL Menuiserie Dupont", f"Visite effectuée avec {POINTS}"]


def test_une_seule_ligne_pour_les_deux_statuts_ne_ferme_pas_les_suivantes():
    assert _lignes("Je soussigné,\t\tFonction : ", "Agissant pour mon propre compte ou pour le compte de ___________", f"Adresse du siège : {POINTS}",
                   f"Engage la société {POINTS} sur la base de son offre")[1:] == [
        "Agissant pour mon propre compte ou pour le compte de SARL Menuiserie Dupont", "Adresse du siège : 12 rue des Tilleuls 56100 Lorient",
        "Engage la société SARL Menuiserie Dupont sur la base de son offre"]


def test_le_nom_entre_crochets_au_fil_d_une_phrase():
    phrase = "Nous, [Nom du candidat], souhaitons effectuer la visite du site conformément au règlement de la consultation."
    assert _lignes(phrase) == [phrase.replace("[Nom du candidat]", "SARL Menuiserie Dupont")]
    assert _lignes("Identification du titulaire", "[Nom de l’acheteur], représenté par sa direction,")[1].startswith("[Nom de l’acheteur]")


def test_la_table_des_matieres_ne_se_remplit_pas():
    """« Signataire : ………… 3 » dans le sommaire : la place est celle du titre, plus loin."""
    titre, ligne = "Identification du titulaire", "Adresse du siège :\t3"
    for marque in ("style", "lien"):
        doc = Document(io.BytesIO(_word(titre, ligne, "Adresse du siège :")))
        p = doc.paragraphs[1]._p
        if marque == "style":
            p.get_or_add_pPr().insert(0, parse_xml(f'<w:pStyle {nsdecls("w")} w:val="TM1"/>'))
        else:
            p.append(parse_xml(f'<w:hyperlink {nsdecls("w")} w:anchor="_Toc1234"/>'))
        assert _lire(fp.preremplir(_octets(doc), fp.identite_de(**SOCIETE)).octets) == [
            titre, ligne, "Adresse du siège : 12 rue des Tilleuls 56100 Lorient"], marque


def test_ce_qui_suit_une_place_reste_a_l_ecart_de_la_valeur():
    assert _lignes("Identification du titulaire", "Téléphone :\tEmail :")[1] == "Téléphone : 02 97 00 00 00\tEmail : contact@dupont.example"


def test_apres_le_candidat_le_formulaire_parle_d_un_autre():
    """« Contact dans l'entreprise », sous le cotraitant : cette entreprise-là n'est plus le candidat."""
    candidat = [f"Raison sociale : {POINTS}", f"Adresse : {POINTS}", f"SIRET : {POINTS}"]
    lignes = _lignes("Identification du candidat", *candidat, "Désignation du cotraitant", "Contact dans l’entreprise", f"Téléphone : {POINTS}")
    assert lignes[-1] == f"Téléphone : {POINTS}" and lignes[1] == "Raison sociale : SARL Menuiserie Dupont"
    assert _lignes("Identification du candidat", f"Dénomination sociale du groupement : {POINTS}")[-1] == f"Dénomination sociale du groupement : {POINTS}"


@pytest.mark.parametrize("ligne", [
    "Nom de l’établissement bancaire : ………………", "Numéro de compte : ………………", "Adresse internet : ………………", "Adresse du chantier : ………………",
    "Nom du chantier : ………………", "Numéro de télécopie : ………………", "Montant hors TVA : ……………… euros", "Taux de la TVA : ………………", "Lot n° ………………",
    "Fait à ………………, le ………………", "Date : ………………", "Nom du mandataire : ………………", "adresse du siège (si différente) : ………………",
    "Adresse : 3 place de la Mairie", "Pour la Société,\t\t\t\tPour la mairie,", "Nombre de salariés de l’entreprise : ………………"])
def test_ce_qui_reste_a_l_entreprise(ligne):
    r = _remplir("Identification du titulaire", ligne)
    assert (_lire(r.octets)[1], r.remplis) == (ligne, [])


def test_un_acheteur_qui_vous_parle():
    """Martigné : « Nom de votre entreprise », « Adresse professionnelle » restaient vides à côté d'un SIRET écrit."""
    lignes = _lignes("Identification de votre société", [("Nom de votre entreprise", ""), ("N° SIRET", ""), ("Adresse professionnelle", ""), ("Code postal", ""), ("Ville", ""),
                                                         ("Votre e-mail", ""), ("Votre offre", "")])
    valeurs = dict(ligne.split(" | ") for ligne in lignes[1:])
    assert all(valeurs[cle] for cle in list(valeurs)[:-1]) and valeurs["Votre offre"] == "" and valeurs["Nom de votre entreprise"].endswith("Menuiserie Dupont")
    assert valeurs["Code postal"] not in valeurs["Adresse professionnelle"]


def test_l_adresse_professionnelle_du_signataire_n_est_pas_celle_de_la_societe():
    lignes = _lignes("Identification du titulaire", f"Nom, prénom : {POINTS}", f"Adresse professionnelle : {POINTS}", f"Raison sociale : {POINTS}", f"Adresse : {POINTS}")
    assert lignes[2] == f"Adresse professionnelle : {POINTS}" and POINTS not in "".join(lignes[3:])


@pytest.mark.parametrize("libelle, avec", [
    ("Nom ou dénomination de l’entreprise (+ SIRET)", True), ("Raison sociale (et n° SIRET)", True), ("Nom et SIRET de l’entreprise", True),
    ("Nom de l’entreprise (SIRET à l’annexe 2)", False), ("Nom de l’entreprise (et cachet)", False),
])
def test_le_siret_demande_avec_le_nom(libelle, avec):
    _titre, ligne = _lignes("Identification du titulaire", f"{libelle} : {POINTS}")
    assert "Menuiserie Dupont" in ligne and ligne.endswith("123 456 782 00012") == avec


def test_une_case_pour_joindre_l_entreprise_porte_les_deux():
    assert _lignes("Identification du titulaire", [("Courriel / Tél / Fax", "   ")])[1] == "Courriel / Tél / Fax | contact@dupont.example, 02 97 00 00 00"


def test_une_attestation_en_phrases_nomme_l_entreprise_partout():
    """Vu sur un vrai marché : « La sociétéVoirie Exemple atteste », et la première phrase, celle du signataire, restait vide."""
    lues = _lignes("Je soussigné ….., représentant légal de la société …/dûment habilité à représenter la société …., attributaire du marché dont le pouvoir "
                   "adjudicateur est le CHU, atteste sur l’honneur que la société… :", "n’est pas détenue par une entité établie hors de l’Union ;",
                   "La société… atteste être informée que cet engagement est maintenu. Si la situation évoluait, la société… en informe le CHU.",
                   "La société…, cotraitante, atteste de même.")
    assert lues[0] == ("Je soussigné Camille Martin, représentant légal de la société SARL Menuiserie Dupont/dûment habilité à représenter la société …., "
                       "attributaire du marché dont le pouvoir adjudicateur est le CHU, atteste sur l’honneur que la société… :")
    assert lues[2] == ("La société SARL Menuiserie Dupont atteste être informée que cet engagement est maintenu. Si la situation évoluait, la société "
                       "SARL Menuiserie Dupont en informe le CHU.")
    assert lues[3] == "La société…, cotraitante, atteste de même."
    # l'agent de l'acheteur ou le maître d'œuvre qui certifie n'est pas l'entreprise
    agent = "Je soussigné ……, certifie que M. ou Mme …… représentant la société …… s’est présenté au pouvoir adjudicateur."
    assert "Camille" not in _lignes(agent)[0]


def test_une_valeur_ne_se_colle_pas_au_mot_qui_suit_les_points():
    """L'acte d'engagement type du ministère : « engage la société ………sur la base de son offre », sans espace après les points."""
    lues = _lignes("Engagement du titulaire", "☐ s'engage, sur la base de son offre et pour son propre compte ;",
                   "☐ engage la société  ……………………………….sur la base de son offre ;")
    assert lues[2] == "☐ engage la société  SARL Menuiserie Dupont sur la base de son offre ;"


def test_un_en_tete_de_colonnes_n_est_pas_une_ligne_a_remplir():
    tableau = [("Raison sociale", "Adresse", ""), ("", "", "")]
    assert _lignes("Présentation du candidat", tableau) == _lire(_word("Présentation du candidat", tableau))


def test_le_candidat_individuel_ou_membre_d_un_groupement_est_l_entreprise():
    """« Un exemplaire par membre du groupement » : la ligne qui demande le nom de celui-ci attend le nôtre. Sa forme juridique se coche dessous."""
    lignes = _lignes("Formulaire de candidature", [("Nom du candidat individuel ou membre du groupement", "")],
                     "Forme juridique du candidat individuel ou du membre du groupement :", "☐ Société anonyme", "☐ Association",
                     "Désignation du mandataire (en cas de groupement)", [("Nom du mandataire", "")])
    assert lignes[1] == "Nom du candidat individuel ou membre du groupement | SARL Menuiserie Dupont"
    assert lignes[2].endswith("groupement :") and lignes[-1] == "Nom du mandataire | "
    assert _lignes("Identification du candidat", "Forme juridique :", "Adresse :")[1] == "Forme juridique : SARL"


def test_la_colonne_du_signataire_a_cote_de_celle_d_un_interlocuteur():
    lignes = _lignes("Identification de la société", [("Nom de la société", "")],
                     [("", "Signataire", "Interlocuteur auprès du maître d’ouvrage"), ("Prénom", "", ""), ("Nom", "", ""), ("Fonction", "", ""), ("E-mail", "", "")],
                     [("Adresse professionnelle", "Adresse : ………………\nCode postal : ………… Ville : …………")])
    assert lignes[3:7] == ["Prénom | Camille | ", "Nom | Martin | ", "Fonction | Gérante | ", "E-mail | contact@dupont.example | "], lignes
    assert "Ville : " in lignes[7] and "…" not in lignes[7]
    assert _lignes("Identification de la société", [("Forme juridique (SA, EI…)", "SARL")])[1:] == ["Forme juridique (SA, EI…) | SARL"]
    autre = _lignes("Identification de la société", [("Nom de la société", "")],
                    [("", "Interlocuteur du maître d’ouvrage", "Signataire"), ("Prénom", "", ""), ("Nom", "", "")])
    assert autre[3:] == ["Prénom |  | ", "Nom |  | "]


_LOTS = ("☐ Lot n° 5 : Cloisons", "☐ Lot n° 6 : Menuiseries", "☐ Lot n° 7 : Plafonds")


def _liste_des_lots(*blocs, lot="6", case=None) -> list[str]:
    octets = _word(*blocs)
    if case:
        doc = Document(io.BytesIO(octets))
        for p in doc.paragraphs:
            if "☐" in p.text:
                p.runs[0].text = p.text.replace("☐", "")
                p._p.insert(0, parse_xml(case))
        octets = _octets(doc)
    return fp.preremplir(octets, fp.identite_de(**SOCIETE), marche={"lot": lot, "nom_du_lot": "Menuiseries"})


def test_la_case_du_lot_se_coche_dans_la_liste_des_lots():
    rempli = _liste_des_lots("Liste des lots auxquels l’entreprise candidate", *_LOTS)
    assert rempli.remplis == ["numéro du lot"] and [ligne[0] for ligne in _lire(rempli.octets)[1:]] == ["☐", "☒", "☐"]
    ancienne = f'<w:r {nsdecls("w")}><w:fldChar w:fldCharType="begin"><w:ffData><w:checkBox><w:sizeAuto/><w:default w:val="0"/></w:checkBox></w:ffData></w:fldChar></w:r>'
    w14 = "http://schemas.microsoft.com/office/word/2010/wordml"
    nouvelle = (f'<w:sdt {nsdecls("w")} xmlns:w14="{w14}"><w:sdtPr><w14:checkbox><w14:checked w14:val="0"/></w14:checkbox></w:sdtPr>'
                "<w:sdtContent><w:r><w:t>☐</w:t></w:r></w:sdtContent></w:sdt>")
    for case in (ancienne, nouvelle):
        corps = Document(io.BytesIO(_liste_des_lots("Lots", *_LOTS, case=case).octets)).element.body
        assert [cases_word.cochee(c) for c in corps.iter(qn("w:checkBox"), cases_word.CASE_2010)] == [False, True, False]


@pytest.mark.parametrize("blocs, lot", [
    (("Lots", "☒ Lot n° 5 : Cloisons", *_LOTS[1:]), "6"),                                    # l'acheteur, ou l'entreprise, l'a déjà cochée
    (("L’acheteur accepte l’offre pour :", *_LOTS), "6"), (("Partie réservée au maître d’ouvrage", *_LOTS), "6"),
    (("Lots", *_LOTS), "9"), (("Lots", *_LOTS), "06a"), (("Lots", _LOTS[1]), "6"), (("Lots", *_LOTS, "Lots de la variante", *_LOTS), "6"),
])
def test_une_case_dont_on_doute_reste_vide(blocs, lot):
    assert _liste_des_lots(*blocs, lot=lot).remplis == []


def test_une_case_a_cocher_ou_un_dessin_n_est_pas_une_case_vide():
    doc = Document()
    doc.add_paragraph("Identification du titulaire")
    tableau = doc.add_table(1, 2)
    tableau.cell(0, 0).text = "Entreprise"
    tableau.cell(0, 1).paragraphs[0]._p.append(parse_xml(f'<w:r {nsdecls("w")}><w:sym w:font="Wingdings" w:char="F0A8"/></w:r>'))
    assert fp.preremplir(_octets(doc), fp.identite_de(**SOCIETE)).remplis == []


def test_nom_seul_est_celui_de_la_personne_ou_de_la_societe():
    assert _lignes("Contractant", [("Nom", "[…]"), ("Prénom", "[…]"), ("Qualité", "[…]")])[1:] == ["Nom | Martin", "Prénom | Camille", "Qualité | Gérante"]
    assert _lignes("Je soussigné(e),", "Nom du signataire : ……", "Prénom : ……", "Qualité : ……")[1:] == [
        "Nom du signataire : Martin", "Prénom : Camille", "Qualité : Gérante"]
    assert _lignes("Titulaire du marché", "Nom : ………", "Adresse : ………")[1:] == ["Nom : SARL Menuiserie Dupont", "Adresse : 12 rue des Tilleuls 56100 Lorient"]
    assert _lignes("Titulaire du marché", "Nom : ………", "Date : ………")[1] == "Nom : ………"


@pytest.mark.parametrize("dirigeant, prenom, nom", [
    ("Camille MARTIN", "Camille", "MARTIN"), ("MARTIN Camille", "Camille", "MARTIN"), ("Camille Martin", "Camille", "Martin"),
    ("Marie Camille DE LA TOUR", "Marie Camille", "DE LA TOUR"), ("Marie Camille Martin", "", ""), ("CAMILLE MARTIN", "", ""), ("", "", "")])
def test_le_prenom_et_le_nom_ne_se_devinent_pas(dirigeant, prenom, nom):
    assert fp._separer(dirigeant) == (prenom, nom)


# ── L'attestation de visite ───────────────────────────────────────────────────

@pytest.mark.parametrize("blocs, attendues", [
    ((f"Je soussigné {POINTS}", f"Certifie que M. ou Mme : {POINTS}", f"représentant la société : {POINTS}"), {2: "représentant la société : SARL Menuiserie Dupont"}),
    (("Je soussigné :", "Atteste que la société :", "Fait à Lorient le :"), {1: "Atteste que la société : SARL Menuiserie Dupont"}),
    (("ENTREPRISE : ", "REPRESENTEE PAR :", "DATE : "), {0: "ENTREPRISE : SARL Menuiserie Dupont"}),
    (("NOM ET ADRESSE DE L’ENTREPRISE : ", POINTS), {1: "SARL Menuiserie Dupont, 12 rue des Tilleuls 56100 Lorient"}),
    (("Je soussigné : ", "Fonction :", "Atteste que l’entreprise :", "Nom de l’entreprise :", "Adresse :", "CP-Ville :", "Nom – Prénom :"),
     {3: "Nom de l’entreprise : SARL Menuiserie Dupont", 4: "Adresse : 12 rue des Tilleuls", 5: "CP-Ville : 56100 Lorient"}),
])
def test_seule_la_societe_est_nommee(blocs, attendues):
    """« Je soussigné » y est l'agent de l'acheteur, et la personne venue sur place n'est pas forcément le dirigeant."""
    avant, lignes = _lire(_word(*blocs)), _lignes(*blocs, attestation=True)
    assert {i: ligne for i, ligne in enumerate(lignes) if ligne != avant[i]} == attendues


# ── L'écriture ────────────────────────────────────────────────────────────────

def test_ce_que_mon_entreprise_ne_dit_pas_est_annonce():
    r = _remplir("Identification du titulaire", f"Raison sociale : {POINTS}", f"Téléphone : {POINTS}", f"Code APE : {POINTS}", f"Je soussigné {POINTS}",
                 qui={**SOCIETE, "telephone": "", "ape": "", "dirigeant": ""})
    assert (r.remplis, r.a_renseigner) == (["raison sociale"], ["nom du dirigeant", "téléphone"])
    assert _lire(r.octets)[2] == f"Téléphone : {POINTS}"


@pytest.mark.parametrize("change, attendus", [
    ({"siret": ""}, ["SIRET"]),                                              # il donne aussi le registre, le code APE et la TVA
    ({"greffe": "", "capital": None}, ["ville du greffe", "capital social"]), ({"ape": ""}, []), ({"dirigeant": "Marie de la Tour"}, []),
    ({"forme": "Entrepreneur individuel", "capital": None}, [])])
def test_l_ecran_ne_demande_que_ce_qui_a_un_champ_dans_mon_entreprise(change, attendus):
    r = _remplir("Identification du titulaire", *(f"{libelle} : {POINTS}" for libelle in (
        "Raison sociale", "Capital", "SIRET", "RCS", "Code APE", "Numéro de TVA", "Nom", "Prénom", "Qualité")), qui={**SOCIETE, **change})
    assert r.a_renseigner == attendus


def test_sans_place_l_original_part_tel_quel():
    original = _word("Règlement intérieur du chantier", "Les entreprises respectent les horaires.")
    r = fp.preremplir(original, fp.identite_de(**SOCIETE))
    assert r.octets is original and r.remplis == r.a_renseigner == []


def test_la_valeur_garde_la_police_sans_le_gris_ni_le_gras_du_libelle():
    doc = Document()
    p = doc.add_paragraph()
    libelle = p.add_run("Raison sociale : ")
    libelle.bold, libelle.font.name = True, "Arial"
    points = p.add_run("[…]")
    points.italic, points.font.name, points.font.color.rgb = True, "Arial", RGBColor(0x99, 0x99, 0x99)
    q = doc.add_paragraph()
    seul = q.add_run("SIRET :")
    seul.bold, seul.font.name = True, "Arial"
    rendu = Document(io.BytesIO(fp.preremplir(_octets(doc), fp.identite_de(**SOCIETE)).octets))
    valeur, siret = rendu.paragraphs[0].runs[1], rendu.paragraphs[1].runs[1]
    assert (valeur.text, valeur.font.name, valeur.italic, valeur.font.color.rgb) == ("SARL Menuiserie Dupont", "Arial", None, None)
    assert (siret.text, siret.font.name, siret.bold) == (" 123 456 782 00012", "Arial", None)


def test_des_points_dessines_par_un_taquet_suivent_la_valeur():
    doc = Document()
    dessines, simple = doc.add_paragraph("Entreprise :\t"), doc.add_paragraph("SIRET :\t\t\t")
    dessines.paragraph_format.tab_stops.add_tab_stop(Cm(15), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    assert _lire(fp.preremplir(_octets(doc), fp.identite_de(**SOCIETE)).octets) == ["Entreprise : SARL Menuiserie Dupont\t", "SIRET :\t123 456 782 00012"]
    assert simple.text == "SIRET :\t\t\t"


def test_un_champ_de_formulaire_et_une_invite_de_word():
    doc = Document()
    doc.add_paragraph("Identification du titulaire")
    tableau = doc.add_table(2, 2)
    tableau.cell(0, 0).text, tableau.cell(1, 0).text = "Raison sociale :", "SIRET :"
    for signe, texte in (("begin", ""), ("separate", "\u2002\u2002\u2002\u2002\u2002"), ("end", "")):
        run = tableau.cell(0, 1).paragraphs[0].add_run()
        champ = OxmlElement("w:fldChar")
        champ.set(qn("w:fldCharType"), signe)
        run._r.append(champ)
        if texte:
            tableau.cell(0, 1).paragraphs[0].add_run(texte)
    tableau.cell(1, 1).paragraphs[0]._p.append(parse_xml(
        f'<w:sdt {nsdecls("w")}><w:sdtPr><w:showingPlcHdr/></w:sdtPr><w:sdtContent><w:r><w:t>Cliquez ici pour entrer du texte.</w:t></w:r></w:sdtContent></w:sdt>'))
    rempli = fp.preremplir(_octets(doc), fp.identite_de(**SOCIETE)).octets
    assert _lire(rempli)[1:] == ["Raison sociale : | SARL Menuiserie Dupont", "SIRET : | 123 456 782 00012"]
    corps = Document(io.BytesIO(rempli)).element.body
    assert len(list(corps.iter(qn("w:fldChar")))) == 3 and not list(corps.iter(qn("w:showingPlcHdr")))


@pytest.mark.parametrize("adresse, voie, cp, ville", [
    ("12 rue des Tilleuls, 56100 Lorient", "12 rue des Tilleuls", "56100", "Lorient"), ("ZA du Port\n3 quai Est\n75015 PARIS 15", "ZA du Port 3 quai Est", "75015", "PARIS 15"),
    ("Le Bourg 31700 Saint-Jean-du-Falga, France", "Le Bourg", "31700", "Saint-Jean-du-Falga"), ("Lorient", None, None, None)])
def test_l_adresse_se_decoupe_sans_se_perdre(adresse, voie, cp, ville):
    identite = fp.identite_de(**{**SOCIETE, "adresse": adresse})
    assert (identite.get("voie"), identite.get("cp"), identite.get("ville")) == (voie, cp, ville)
    lignes = _lignes("Titulaire", "Raison sociale : ………", "Adresse : ………", "Code postal : ………", qui={**SOCIETE, "adresse": adresse})
    assert lignes[2:] == ([f"Adresse : {voie}", f"Code postal : {cp} {ville}"] if cp else [f"Adresse : {' '.join(adresse.split())}", "Code postal : ………"])


def test_le_numero_de_tva_se_calcule_pour_une_societe():
    """Deux entreprises publiques le publient ; celui d'un entrepreneur individuel n'est pas affirmé."""
    tva = {siret: fp.identite_de(nom="X", siret=siret, forme="SA")["tva"] for siret in ("55208131766522", "35600000000048")}
    assert tva == {"55208131766522": "FR03 552 081 317", "35600000000048": "FR39 356 000 000"}
    assert fp.identite_de(**ARTISAN)["tva"] == fp.identite_de(**{**SOCIETE, "siret": "123"})["tva"] == ""


VIERGE = ["Le candidat", f"Nom de la société : {POINTS}", f"SIRET : {POINTS}", "Courriel :", "Adresse :", f"Numéro de TVA : {POINTS}", "Fait à Lorient"]


@pytest.mark.parametrize("change, vides", [
    ({1: "Nom de la société : SARL Menuiserie Dupont"}, ["adresse", "courriel", "SIRET"]),      # la TVA, non : une micro-entreprise n'en a pas
    ({1: "Nom de la société : X", 2: "SIRET : 123 456 782 00012", 3: "Courriel : a@b.example", 4: "Adresse : 12 rue des Tilleuls"}, []),
    ({1: "Nom de la société : X", 3: "Courriel : a@b.example"}, ["adresse", "SIRET"]),
    ({1: "Nom de la société : X", 3: "Courriel :\na@b.example", 4: "Adresse : 12 rue des Tilleuls"}, ["SIRET"]),
    ({1: "Nom de la société : X", 2: "N° SIRET : à demander", 3: "Courriel : a@b.example", 4: "Adresse :\n12 rue des Tilleuls"}, []),      # ligne réécrite
])
def test_les_cases_d_identite_encore_vides_d_un_formulaire_depose(change, vides):
    assert fp.encore_vides(_word(*[change.get(i, ligne) for i, ligne in enumerate(VIERGE)]), _word(*VIERGE)) == vides


def test_une_case_remplie_d_un_tableau_n_est_plus_vide():
    vierge = ["Le candidat", [["Raison sociale", ""], ["SIRET", ""], ["Courriel", ""]]]
    rempli = ["Le candidat", [["Raison sociale", "SARL Dupont"], ["SIRET", "123 456 782 00012"], ["Courriel", ""]]]
    assert fp.encore_vides(_word(*rempli), _word(*vierge)) == ["courriel"]


def test_une_reponse_sous_la_consigne_ou_sur_les_points_du_dessous_compte():
    vierge = ["Le candidat", "Nom et adresse de l'entreprise :", POINTS, f"SIRET : {POINTS}"]
    assert fp.encore_vides(_word(*vierge), _word(*vierge)) == ["raison sociale", "adresse", "SIRET"]
    assert fp.encore_vides(_word(*vierge[:2], "SARL Dupont, 12 rue des Tilleuls", vierge[3]), _word(*vierge)) == ["SIRET"]
    consigne = "[Indiquer le nom commercial et la dénomination sociale du candidat, son adresse, son courriel et son numéro SIRET]"
    assert fp.encore_vides(_word("Le candidat", consigne, "SARL Dupont, 12 rue des Tilleuls"), _word("Le candidat", consigne)) == []


def test_un_groupement_remplit_la_partie_du_mandataire_pas_celle_du_candidat_seul():
    """La place du candidat seul reste vide, et c'est normal : le SIRET est donné plus bas. Le courriel, lui, n'est nulle part."""
    vierge = ["Le candidat se présente seul", f"SIRET : {POINTS}", f"Courriel : {POINTS}", "Le mandataire du groupement", f"SIRET : {POINTS}", f"Courriel : {POINTS}"]
    rempli = [*vierge[:4], "SIRET : 123 456 782 00012", vierge[5]]
    assert fp.encore_vides(_word(*rempli), _word(*vierge)) == ["courriel"]


def test_la_case_d_un_sous_traitant_ou_de_l_acheteur_reste_vide_sans_un_mot():
    vierge = ["L'acheteur", f"Courriel : {POINTS}", "Le sous-traitant", f"SIRET : {POINTS}"]
    assert fp.encore_vides(_word(*vierge), _word(*vierge)) == []


def test_un_fichier_hors_norme_ne_fige_rien():
    with pytest.raises(CadreIllisible):
        fp.preremplir(b"PK\x03\x04 pas un Word", {})
    lourd = _word("Titulaire", "." * 200_000 + "x", " " * 200_000 + ":", "[" * 50_000, "Raison sociale : " + "… . " * 50_000, *["Adresse :"] * 3000)
    debut = time.monotonic()
    fp.preremplir(lourd, fp.identite_de(**SOCIETE))
    assert time.monotonic() - debut < 10
