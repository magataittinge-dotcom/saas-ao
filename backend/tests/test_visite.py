"""La visite du site se lit dans le règlement sans l'IA : obligatoire, facultative ou aucune, et son jour.

Avant la première analyse, ou quand l'IA n'en disait rien, toute mention d'une visite s'affichait « Facultative », même dans les deux vrais
règlements essayés, sur cinq, qui l'imposent. La manquer fait écarter l'offre. Phrases inventées."""
import time
from datetime import date
from types import SimpleNamespace

import pytest

from models.project import TEXTE_PROVISOIRE, Project, ProjectDocument
from services import visite
from services.ai.prompts import MEMOIRE_GENERATION_SYSTEM
from services.critical_fields import build_critical_fields

REMISE = date(2027, 3, 15)                       # un lundi
NOMS = {visite.FERME: "ferme", 3: "obligatoire"}


def _lu(phrase: str) -> str:
    lue = visite.lire(phrase.replace(" / ", "\n"))
    return "rien" if lue is None else NOMS[lue.net] if lue.statut == "obligatoire" else lue.statut


def _toutes(attendu: str, phrases: str) -> None:
    assert {phrase: lu for phrase in phrases.strip().splitlines() if (lu := _lu(phrase)) != attendu} == {}


# ─── Ce que dit une phrase ────────────────────────────────────────────────────

def test_une_visite_obligatoire_comme_les_reglements_l_ecrivent():
    _toutes("ferme", """
6.2 - Visites sur site / Une visite sur site est obligatoire. L'offre d'un candidat qui n'a pas effectué cette visite sera déclarée irrégulière.
La visite est obligatoire pour l'ensemble des lots.
Les dates retenues pour les visites OBLIGATOIRES sont : / - Jeudi 11 février 10h30
VISITE OBLIGATOIRE DU SITE
Visite de site obligatoire sous peine d'irrégularité de l'offre
La visite du site, obligatoire, aura lieu le 12 février 2027 à 9h00.
La visite du groupe scolaire des Tilleuls est obligatoire.
La visite des lieux avant / la remise des offres est obligatoire.
Une visite du site préalable au dépôt de l'offre est obligatoire.
Les candidats doivent obligatoirement effectuer une visite du site avant de remettre leur offre.
Le candidat devra impérativement visiter le site.
Chaque candidat devra obligatoirement, avant la remise de son offre, visiter les lieux.
Les entreprises devront obligatoirement se rendre sur place pour une visite du chantier.
Les candidats devront obligatoirement se rendre sur les lieux d'exécution des travaux. La visite se fera sur rendez-vous.
Il est obligatoire de visiter le site avant le dépôt de l'offre.
Les concurrents ont l'obligation de procéder à une visite des lieux avant de remettre leur offre.
Obligation de visite : oui
Le caractère obligatoire de la visite s'impose à tous les candidats.
La visite des lieux revêt un caractère obligatoire.
Les candidats sont informés que la visite du site revêt un caractère impératif.
La visite sur site est une obligation.
La visite est exigée.
Une visite sur place est requise avant toute remise d'offre.
La visite du site est un préalable indispensable à l'établissement de l'offre.
Il est exigé des candidats une visite préalable des lieux.
1.8 Visite / Il est imposé une visite des lieux avant remise des offres.
Visite de site : obligatoire
Visite du site : OUI (obligatoire)
Visite obligatoire : oui
Visite du site / Obligatoire
Négociation Facultative / Visite sur site Visite obligatoire / SOMMAIRE
Réalisation d'une visite sur site : oui (conseillée) oui (obligatoire) non / La visite du site est obligatoire.
La visite, sur rendez-vous auprès de M. Martin, est obligatoire.
Les visites obligatoires se feront sur rendez-vous.
La visite obligatoire peut être effectuée du lundi au vendredi.
La présence à la visite est obligatoire.
La visite du site est obligatoire. Pour des raisons d'organisation, aucune visite n'aura lieu moins de trois jours avant la clôture.
3.4 Visite des lieux : La visite des lieux est obligatoire afin que les candidats se rendent compte des contraintes.
Les candidats doivent avoir obligatoirement visité le site.""")


def test_l_offre_ecartee_ou_l_attestation_exigee_disent_la_visite_obligatoire():
    _toutes("ferme", """
Toute offre remise sans visite préalable du site sera rejetée.
Les offres des candidats n'ayant pas effectué la visite seront déclarées irrégulières et éliminées.
Les candidats qui n'auront pas visité les lieux verront leur offre rejetée.
Tout candidat ne s'étant pas rendu à la visite sera éliminé.
L'absence de visite entraînera le rejet de l'offre.
A défaut de visite, l'offre du candidat sera écartée.
La non-participation à la visite entraîne l'irrégularité de l'offre.
En l'absence de l'attestation de visite, l'offre sera jugée irrégulière.
Sous peine d'irrecevabilité de leur offre, les candidats effectueront une visite du site.
Les offres ne seront pas examinées sans visite préalable du site.
L'attestation de visite, obligatoire, est à joindre à l'offre.
- Attestation de visite obligatoire
L'attestation de visite devra être jointe à l'offre sous peine de rejet.
Toutefois, la fourniture de l'attestation de visite reste obligatoire.
Cette visite fera l'objet d'une attestation de présence signée par le maître d'ouvrage, obligatoire à la remise de l'offre.""")


def test_obligatoire_pour_quelques_lots_elle_l_est():
    _toutes("ferme", """
Visite obligatoire pour les lots 1 (désamiantage), 2 (Gros œuvre) et 3 (charpente) et optionnelle pour les autres fixée comme suit : / Vendredi 12 février 2027
La visite n'est obligatoire que pour les lots 1 et 2.
La visite n'est pas obligatoire pour le lot 1 mais obligatoire pour les lots 2 et 3.
Visite facultative pour les lots 1 à 4, obligatoire pour les lots 5 et 6.
La visite est conseillée pour le lot 1. Elle est facultative pour le lot 2. La visite est obligatoire pour le lot 3.""")


def test_une_visite_demandee_sans_le_mot():
    _toutes("obligatoire", """
Les candidats sont tenus de visiter les lieux avant la remise de leur offre.
Les candidats devront effectuer une visite du site avant le 10/02/2027.
La visite du site devra être effectuée avant le 10/02/2027.
Il convient que chaque candidat effectue une visite des lieux avant de chiffrer.
Le candidat doit avoir visité le site avant de remettre son offre.
Les variantes sont facultatives. Les candidats devront visiter le site.
Le candidat joindra l'attestation de visite signée par le maître d'ouvrage.
Le justificatif de visite du site (modèle annexé au présent règlement) sera fourni par le candidat.
Fournir l'attestation de visite du site.""")


def test_une_visite_facultative():
    _toutes("facultative", """
Visite conseillée
La visite sur site est préconisée. Le candidat fera attester sa visite. L'attestation de visite sera jointe à l'offre.
Une visite du site est vivement conseillée avant la remise de l'offre.
La visite sur site, bien que non obligatoire, est recommandée.
La visite n'est pas obligatoire.
La visite des lieux n'est ni obligatoire ni éliminatoire.
Aucune visite n'est obligatoire.
Il n'est pas obligatoire de visiter le site.
Il n'est pas exigé des candidats une visite des lieux.
Les candidats ne sont pas tenus d'effectuer une visite.
La visite des lieux n'est pas imposée.
La visite n'est pas une condition de recevabilité de l'offre.
Visite du site : non obligatoire
Obligation de visite : non
Visite obligatoire : non
Les candidats qui le souhaitent peuvent effectuer une visite sur site.
Les candidats sont invités à réaliser une visite du site, la visite aura lieu le : / Vendredi 12 février 2027 à 09h00.
Les candidats devront impérativement s'inscrire en ligne avant le 2 février 2027 à 12h00 pour effectuer une visite.
Les candidats désirant visiter les lieux devront obligatoirement prendre rendez-vous.
La visite se fait sur rendez-vous obligatoire.
Si le candidat souhaite visiter le site, il devra obligatoirement prendre rendez-vous.
Le port du casque est obligatoire pendant la visite.
Lors de la visite, le port du casque est obligatoire.
En cas de visite le port du casque est obligatoire.
Un registre des visites sera tenu ; le port des équipements de protection est obligatoire.
Visite des lieux : possible sur rendez-vous, la signature électronique des offres est obligatoire.
Il est vivement recommandé d'effectuer une visite avant la remise des offres, laquelle est obligatoirement dématérialisée.
L'absence de visite n'entraînera pas le rejet de l'offre.
L'absence de visite ne pourra pas être invoquée par le titulaire pour justifier une plus-value.
Les visites auront lieu les 10 et 12 février 2027 de 9h00 à 12h00.
Aucune visite ne sera organisée en dehors des 10 et 12 février 2027. Les visites auront lieu à 9h00.
Une visite sera organisée le 12 février 2027 à 9h00. Aucune autre date ne sera proposée.
Aucune réponse aux questions des candidats ne sera apportée lors de la visite.
Sous-critère n° 5 : Visite sur site (4 points)
6.2 - Visites sur site ...................................... 7""")


def test_aucune_visite():
    _toutes("aucune", """
6.2 - Visites sur site / Aucune visite sur site n'est prévue.
Visites sur site .......... 7 / 6.2 - Visites sur site / Aucune visite sur site n'est prévue.
6.3 – Visites sur site / Sans objet / 7. Conditions d'envoi ou de remise des plis / La remise des offres par voie électronique est obligatoire
Visite du site / Sans objet / Conditions d'envoi / La transmission électronique est obligatoire
Visite de site : néant
Visite de site : non prévue
Visite(s) sur site : aucune
Négociation Avec / Visite sur site Sans / 1 - Objet de la consultation
VISITE SUR SITE | SANS | OBJET
Il n'est pas prévu de visite de site.
Il ne sera pas organisé de visite des lieux.
La visite du site n'est pas prévue pour cette consultation.
La présente consultation ne prévoit pas de visite du site.
Pas de visite de site.""")


def test_ce_qui_n_est_pas_la_visite_du_site():
    _toutes("rien", """
Fourniture et pose de regards de visite obligatoirement en fonte.
Les trappes de visite sont obligatoires.
La présence aux réunions et visites de chantier est obligatoire.
L'entrepreneur est réputé avoir visité les lieux et pris connaissance des contraintes.
L'entreprise reconnaît avoir pris connaissance du site et l'avoir visité.
Une visite médicale obligatoire est à la charge de l'entreprise.
Visites périodiques obligatoires des installations par un organisme agréé.
Les visites de maintenance sont obligatoires.
Les visites de sécurité obligatoires sont organisées par le coordonnateur.
La visite de la commission de sécurité est obligatoire avant l'ouverture au public.
Les visites d'opération préalables à la réception sont obligatoires.
Le mémoire décrira l'organisation des visites domiciliaires auprès des riverains.
Le titulaire devra se rendre sur place dans les deux heures.
Le candidat remet une carte de visite. Les visiteurs se présentent à l'accueil.
Objet du marché : travaux de couverture.""")


# ─── Son jour ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texte,attendu", [
    ("La visite du site est obligatoire. Elle aura lieu le 12/02/2027 à 10h00.", "2027-02-12"),
    ("Visite obligatoire pour les lots 1 et 2 et optionnelle pour les autres fixée comme suit : / Vendredi 12 février 2027 et mercredi 17 février 2027", "2027-02-12"),
    ("5.3 Visite de site /  / Une visite est obligatoire pour l'ensemble des candidats. /  / Elle est programmée le 12 février 2027.", "2027-02-12"),
    ("Visite du site\t12/02/2027 à 9h00 / Remise des offres\t15/03/2027 à 12h00", "2027-02-12"),
    ("Visite obligatoire. Rendez-vous le 12 février 2027 à 9h devant la mairie.", "2027-02-12"),
    ("Une visite est organisée par M. Martin le 12.02.2027.", "2027-02-12"),
    ("La visite doit être faite avant le 12 février 2027.", "2027-02-12"),
    # sans son année : le dernier avant la remise, s'il tombe bien ce jour de la semaine
    ("Les dates retenues pour les visites OBLIGATOIRES sont : / - Vendredi 12 février 10h30 / - Mardi 16 février 14h00", "2027-02-12"),
    ("La visite aura lieu le vendredi 18 décembre à 9h.", "2026-12-18"), ("La visite aura lieu le 12 février à 9h.", "2027-02-12"),
    ("La visite aura lieu le mardi 12 février à 9h.", None), ("La visite aura lieu le 31 février à 9h.", None), ("La visite aura lieu le 15 mars.", None),
    # le jour d'autre chose
    ("La visite est obligatoire avant la remise des offres fixée au plus tard le 12/03/2027 à 12h00.", None),
    ("La visite du site est obligatoire. Les questions seront posées au plus tard le 10/02/2027.", None),
    ("5.3 Visite de site / Une visite est obligatoire. / 5.4 Réponses / Les dates sont fixées au 10/02/2027.", None),
    ("La visite est obligatoire (décret n° 2018-1075 du 3 décembre 2018).", None),
    ("Visite obligatoire / Règlement de la consultation – 12/01/2027 / Page 4 sur 12", None),
    ("Visite obligatoire du site, dont le démarrage est prévu le 12/02/2027.", None), ("Visite obligatoire. Document établi le 10/02/2027.", None),
    ("La visite est organisée le 15/03/2027.", None), ("Visite obligatoire, sur rendez-vous, du lundi au vendredi de 9h à 12h.", None),
    ("Les visites de maintenance auront lieu le 12/02/2027.", None),
])
def test_le_jour_de_la_visite(texte, attendu):
    texte = texte.replace(" / ", "\n")
    lu = next(visite.jours(texte, REMISE), None)
    assert (lu and lu[0].isoformat()) == attendu
    if lu:
        assert "12" in texte[lu[1]:lu[2]] or "18" in texte[lu[1]:lu[2]]


@pytest.mark.parametrize("texte, dates, periode", [
    ("Les dates retenues pour les visites OBLIGATOIRES sont : / - Vendredi 12 février 10h30 / - Mardi 16 février 14h00", "12/02 16/02", False),
    ("La visite est obligatoire. Elle a lieu sur rendez-vous, le mercredi 17 février ou le mercredi 24 février 2027 à 14 h.", "17/02 24/02", False),
    ("Visite obligatoire, fixée comme suit : Mercredi 10/02/2027 et Mercredi 17/02/2027 9h00 Lot 1, 9h45 Lot 2.", "10/02 17/02", False),
    ("Les visites auront lieu les 9, 11 et 18 février 2027 à 9h.", "09/02 11/02 18/02", False),
    ("Les visites auront lieu le mardi 9 ou le jeudi 11 février 2027.", "09/02 11/02", False),
    ("Les visites sont possibles du lundi 8 au vendredi 19 février 2027.", "08/02 19/02", True),
    ("Les visites auront lieu du lundi 25 janvier 2027 au vendredi 5 février 2027.", "25/01 05/02", True),
    ("Les visites auront lieu entre le 1er février et le 12 février.", "01/02 12/02", True),
    ("La visite aura lieu le 12 février 2027 à 9h.", "12/02", False),
    # une limite, un nombre, un jour qui n'existe pas
    ("Les visites auront lieu le mardi 9 février 2027. La visite devra être faite au plus tard le 12 février 2027.", "09/02", False),
    ("Les visites sont possibles jusqu'au vendredi 12 février 2027.", "", False),
    ("Visite obligatoire en 2 groupes de 10 et 12 personnes le 16 février 2027.", "16/02", False),
    ("Les visites auront lieu les 28 et 12 février 2027.", "12/02", False),
    ("Les visites auront lieu du 08/02/2027 (inclus) au dimanche 21/02/2027 (inclus).", "08/02 21/02", True),
    ("Les visites auront lieu le samedi 13 ou le dimanche 14 février 2027.", "13/02 14/02", False),
    # une liste, un jour par ligne, dont une ligne finit par un point
    ("Ces visites auront lieu les : / > Le mardi 9 février à 9h30, rue du Port, / > Le jeudi 11 février à 14h00, rue du Port. / > Le mardi 16 février à "
     "14h00, rue du Port. / > Le jeudi 18 février à 9h00. / Les candidats s'inscrivent.", "09/02 11/02 16/02 18/02", False),
    ("Les visites auront lieu : / - le mardi 9 février 2027. / - le vendredi 12 février 2027 : date limite des questions.", "09/02", False),
    ("Visite obligatoire le mardi 9 février 2027. Les travaux se préparent. / - le vendredi 12 février 2027.", "09/02", False),
    ("Visite obligatoire le mardi 9 février 2027. Le vendredi 12 février 2027, l'acheteur est fermé.", "09/02", False),
    ("Aucune visite n'aura lieu : / - le mardi 9 février 2027. / - le vendredi 12 février 2027.", "", False),
    # un jour sans visite n'en est pas un
    ("Il ne sera pas effectué de visites des lieux du mercredi 10/02/2027 inclus au dimanche / 14/02/2027 inclus. / La visite est obligatoire.", "", False),
    ("Aucune visite ne sera organisée en dehors des 9 et 11 février 2027.", "09/02 11/02", False),
    ("Une visite est organisée le 9 février 2027, aucune autre visite ne sera organisée.", "09/02", False),
])
def test_tous_les_jours_proposes(texte, dates, periode):
    lus = visite.proposes(texte.replace(" / ", "\n"), REMISE)
    assert (" ".join(f"{j:%d/%m}" for j in lus.dates), lus.periode) == (dates, periode)


@pytest.mark.parametrize("texte, attendu", [
    ("La visite aura lieu le vendredi 12 février 2027 à 9h00 (hall du bâtiment).", {"12/02": "à 9 h"}),
    ("Les visites sont organisées aux dates suivantes : / • Le 9 février 2027 à 14 heures / • Le 11 février 2027 à 10 heures 30", {"09/02": "à 14 h", "11/02": "à 10 h 30"}),
    ("Deux dates sont calées pour les visites qui auront lieu les jeudi 11 février à 11h et lundi 15 février à 14h.", {"11/02": "à 11 h", "15/02": "à 14 h"}),
    ("Les visites auront lieu les 9 et 11 février 2027 à 14h.", {"09/02": "à 14 h", "11/02": "à 14 h"}),
    ("La visite aura lieu le 12 février 2027 de 9h à 12h30.", {"12/02": "de 9 h à 12 h 30"}),
    ("La visite aura lieu le 12 février 2027, à partir de 9 h.", {"12/02": "à partir de 9 h"}),
    ("La visite aura lieu le 12 février 2027 à 9h, 11h et 14h.", {"12/02": "à 9 h, 11 h ou 14 h"}),
    ("La visite aura lieu le 12 février 2027 (14h00 - 16h00).", {"12/02": "de 14 h à 16 h"}),
    ("Les visites auront lieu du lundi 8 février 2027 au vendredi 12 février 2027 de 9h à 17h.", {"12/02": "de 9 h à 17 h"}),
    ("Les visites auront lieu sur 4 créneaux : / - Mardi 9/02/2027 à 9h30 / - Mardi 9/02/2027 à 11h / - Mardi 9/02/2027 à 14h / - Jeudi 11/02/2027 à 10h",
     {"09/02": "à 9 h 30, 11 h ou 14 h", "11/02": "à 10 h"}),
    ("Les visites auront lieu : / - le 9 février 2027 à 14h / - le 11 février 2027 à 10h", {"09/02": "à 14 h", "11/02": "à 10 h"}),
    ("Les visites auront lieu : / - le 9 février 2027 de 9h à 12h / - le 9 février 2027 à 14h", {}),
    # rien d'écrit, une heure d'autre chose, deux heures pour le même jour, un jour sans visite
    ("La visite aura lieu le 12 février 2027. Rendez-vous devant le lot 3.", {}),
    ("La visite aura lieu le 12 février 2027 pour les lots 3 à 9.", {}),
    ("La visite aura lieu le 12 février 2027 à 9h. La visite du 12 février 2027 à 10h reste possible.", {}),
    ("Aucune visite le 12 février 2027 à 9h.", {}),
    ("La visite aura lieu le 12 février 2027 de 9h à 12h et 14h.", {}),            # une plage et une heure : l'écran renvoie au passage
])
def test_l_heure_de_chaque_jour_de_visite(texte, attendu):
    lues = visite.heures(texte.replace(" / ", "\n"), REMISE)
    assert {f"{j:%d/%m}": dite.replace("\u00a0", " ") for j, dite in lues.items()} == attendu


@pytest.mark.parametrize("texte, oui", [
    ("La visite est obligatoire. Les candidats devront préalablement s'inscrire auprès du maître d'ouvrage.", True),
    ("La visite s'effectuera sur rendez-vous.", True), ("Pour la visite, prendre rendez-vous auprès de la direction du patrimoine.", True),
    ("Les visites ont lieu le 9 février 2027. Pour y participer, les candidats s'inscriront au préalable.", True),
    ("La visite aura lieu le 12 février 2027 à 9h (lieu de rendez-vous : le hall).", False),
    ("La visite est obligatoire. Les candidats sont invités à s'inscrire sur la plateforme de l'acheteur.", False),
    ("La visite est obligatoire.\n5.2 Réunions\nPrendre rendez-vous avec le maître d'œuvre.", False), ("Une offre sur rendez-vous.", False),
])
def test_une_visite_sur_inscription(texte, oui):
    assert visite.sur_inscription([_piece("RC.pdf", "rc", texte)]) is oui
    assert not visite.sur_inscription([_piece("CCTP.pdf", "cctp", texte)]), "le règlement seul le fixe"


def test_une_periode_a_cheval_sur_deux_annees():
    for dite in ("du 28 décembre au 8 janvier 2027", "du 28/12/2026 au 08/01/2027"):
        assert visite.proposes(f"Les visites sont possibles {dite}.", REMISE) == ((date(2026, 12, 28), date(2027, 1, 8)), True)


@pytest.mark.parametrize("texte, attendu", [
    ("ATTENTION : / Les candidats sont informés qu'il ne sera pas effectué de visites des lieux du mercredi 10/02/2027 inclus au dimanche / 14/02/2027 inclus.",
     "10/02-14/02"),
    ("Les visites sont suspendues du 28 décembre 2026 au 3 janvier 2027.", "28/12-03/01"),
    # le site ferme le soir et rouvre le matin
    ("Visites sur rendez-vous. / NOTA : le site est fermé du 18/12/2026 au soir jusqu’au 04/01/2027", "19/12-04/01"),
    ("Visites sur rendez-vous. / NOTA : le site est fermé du 18/12/2026 au soir jusqu’au 04/01/2027 / 7 - Questions / Les services sont fermés du 18/12/2026 "
     "au soir jusqu’au 04/01/2027 au / matin.", "19/12-03/01"),
    ("Aucune visite ne pourra être effectuée après le 12 février 2027.", ""),
    ("Aucune visite du 9 février 2027 au soir au 10 février 2027 au matin.", ""),
    ("Il n'y aura pas de visite le dimanche 14 février 2027.", "14/02-14/02"),
    ("Les visites n'auront pas lieu les 9 et 11 février 2027.", "09/02-09/02 11/02-11/02"),
    ("Visites possibles tous les jours, sauf le vendredi 12 février 2027.", "12/02-12/02"),
    ("Aucune visite ne sera organisée en dehors des 9 et 11 février 2027.", ""), ("Les visites auront lieu le 9 février 2027.", ""),
])
def test_les_jours_sans_visite(texte, attendu):
    assert " ".join(f"{a:%d/%m}-{b:%d/%m}" for a, b in visite.sans_visite(texte.replace(" / ", "\n"), REMISE)) == attendu


def test_sans_la_remise_un_jour_sans_annee_n_est_pas_devine():
    assert [j for j, *_ in visite.jours("La visite aura lieu le vendredi 12 février.")] == []


# ─── Dans un dossier ──────────────────────────────────────────────────────────

def _piece(nom: str, type_: str, texte: str) -> SimpleNamespace:
    return SimpleNamespace(file_name=nom, type=type_, extracted_text=texte)


RC = _piece("RC.pdf", "rc", "SOMMAIRE\n5.3 Visite du site .......... 7\n\n5.1 Date limite de remise des offres : le 15/03/2027 à 12h00.\n"
                            "5.3 Visite du site\nLa visite du site est obligatoire. Elle aura lieu le vendredi 12 février à 9h00.\n5.4 Questions")
LE_12 = {"statut": "obligatoire", "date": "2027-02-12", "heures": {"2027-02-12": "à 9\u00a0h"}}      # ce que ce règlement en dit
MUET = _piece("RC.pdf", "rc", "Article 1 : travaux de couverture.")
CCAP = _piece("CCAP.pdf", "ccap", "Article 8 : visites de chantier. La visite est obligatoire. Les candidats ont pu visiter les lieux avant de remettre leur offre.")
CCTP = _piece("CCTP.pdf", "cctp", "Article 3 : avant la remise de son offre, l'entrepreneur devra obligatoirement visiter les lieux.")


def test_le_reglement_parle_avant_les_autres_pieces():
    lue, jour, source, _ = visite.du_dossier([CCAP, CCTP, RC], REMISE)
    assert (lue.statut, lue.net, jour) == ("obligatoire", visite.FERME, date(2027, 2, 12))
    assert source["document"] == "RC.pdf" and "aura lieu le vendredi 12 février" in source["excerpt"] and "......" not in source["excerpt"]


def test_un_cahier_ne_compte_que_s_il_l_exige_pour_l_offre():
    """« La visite est obligatoire » du CCAP est celle du chantier."""
    assert visite.du_dossier([MUET, CCAP]) == (None, None, None, None)
    lue, _, source, reglement = visite.du_dossier([MUET, CCAP, CCTP])
    assert lue.statut == "obligatoire" and source["document"] == "CCTP.pdf" and reglement is None


@pytest.mark.parametrize("rc,dit", [
    ("1.4 Visite du site\nVisite conseillée\nContact : la mairie", "conseillée"), ("Il est recommandé aux candidats de visiter le site.", "conseillée"),
    ("La visite du site est préconisée.", "conseillée"), ("La visite du site est facultative.", "facultative"), ("La visite n'est pas obligatoire.", "facultative"),
    ("6.2 - Visites sur site\nAucune visite sur site n'est prévue.", "aucune"),
    # il en parle sans rien en demander : aucun désaccord à dire
    ("SOMMAIRE\n5.3 Visite du site .......... 7", None), ("Sous-critère n° 5 : Visite du site (4 points)", None),
])
def test_un_cahier_qui_l_exige_l_emporte_sur_un_reglement_qui_ne_la_demande_pas(rc, dit):
    """Un vrai dossier : « Visite conseillée » au règlement, « l'obligation de visiter les lieux avant de remettre leur offre » dans les clauses communes."""
    lue, _, source, reglement = visite.du_dossier([CCAP, CCTP, _piece("RC.pdf", "rc", rc)])
    assert (lue.statut, source["document"]) == ("obligatoire", "CCTP.pdf") and "devra obligatoirement visiter les lieux" in source["excerpt"]
    assert (reglement and reglement.dit) == dit
    if dit:
        assert reglement.source["document"] == "RC.pdf" and "isit" in reglement.source["excerpt"]


def test_un_reglement_qui_l_exige_parle_seul():
    for rc in (RC, _piece("RC.pdf", "rc", "Le candidat joindra l'attestation de visite signée.")):
        _, _, source, reglement = visite.du_dossier([CCTP, rc])
        assert source["document"] == "RC.pdf" and reglement is None


def test_le_jour_du_reglement_reste_celui_de_la_visite_qu_un_cahier_exige():
    rc = _piece("RC.pdf", "rc", "La visite du site est conseillée. Elle aura lieu le vendredi 12 février à 9h00.")
    lue, jour, source, reglement = visite.du_dossier([CCTP, rc], REMISE)
    assert (lue.statut, jour, source["document"], reglement.dit) == ("obligatoire", date(2027, 2, 12), "CCTP.pdf", "conseillée")


def test_la_source_est_le_jour_que_l_ecran_montre():
    """L'IA, ou un additif, en a dit un autre que le premier du règlement."""
    rc = _piece("RC.pdf", "rc", "Visites obligatoires le 10/02/2027 à 9h." + " Prescriptions sans rapport." * 12 + " Une autre visite aura lieu le 17/02/2027.")
    assert "10/02/2027" in visite.du_dossier([rc], REMISE)[2]["excerpt"]
    assert "17/02/2027" in visite.du_dossier([rc], REMISE, date(2027, 2, 17))[2]["excerpt"]
    _, jour, source, _ = visite.du_dossier([rc], REMISE, date(2027, 2, 24))
    assert jour is None and source["excerpt"].startswith("Visites obligatoires")


def test_le_jour_de_l_analyse_prend_l_annee_du_reglement():
    """« Vendredi 12 février » : l'IA en devine l'année."""
    assert visite.du_dossier([RC], REMISE, date(2025, 2, 12))[1] == date(2027, 2, 12)
    lu = build_critical_fields({"date_limite_reponse": "2027-03-15", "visite_site": {"date": "2025-02-12"}}, [], [RC])["visite_site"]
    assert lu["value"] == LE_12


def test_un_texte_pas_encore_lu_ne_dit_rien():
    assert visite.du_dossier([_piece("RC.pdf", "rc", TEXTE_PROVISOIRE + " : visite obligatoire]"), _piece("CCAP.pdf", "ccap", None)]) == (None, None, None, None)


@pytest.mark.parametrize("motif", ["visite ", "visite obligatoire pas ", "aucune a a visite", "visite" + " " * 200, "obligat de d du des a la l ", "\n\n visite", "1.1.1.1 visite\n",
                                   "visite le 12 ", "visite lundi 1, 2 et 3 ", "visite du site .......... "])
def test_un_texte_hostile_ne_fige_pas_le_serveur(motif):
    texte = motif * (300_000 // len(motif))
    debut = time.process_time()
    visite.du_dossier([_piece("RC.pdf", "rc", texte)], REMISE)
    visite.proposes_au_reglement([_piece("RC.pdf", "rc", texte + " 12 février 2027")], REMISE)
    assert time.process_time() - debut < 5


# ─── À l'écran ────────────────────────────────────────────────────────────────

AUCUNE = _piece("RC.pdf", "rc", "6.2 - Visites sur site\nAucune visite sur site n'est prévue.")
CONSEILLEE = _piece("RC.pdf", "rc", "Une visite du site est conseillée.")
A_JOINDRE = _piece("RC.pdf", "rc", "Le candidat joindra l'attestation de visite signée.")
A_FAIRE = _piece("RC.pdf", "rc", "Les candidats devront effectuer une visite du site le 12/02/2027.")


@pytest.mark.parametrize("dite,rc,statut", [
    # avant toute analyse, ou quand l'IA n'en dit rien (« false » seul)
    (None, RC, "obligatoire"), (None, AUCUNE, "aucune"), (None, CONSEILLEE, "facultative"), (None, A_JOINDRE, "obligatoire"), (None, MUET, "non_mentionnee"),
    ({"obligatoire": False, "details": None, "date": None}, RC, "obligatoire"), ({"obligatoire": False}, MUET, "non_mentionnee"),
    ({"obligatoire": False}, A_JOINDRE, "obligatoire"), ({"obligatoire": False}, A_FAIRE, "obligatoire"),
    # l'IA l'a lue : elle l'emporte, sauf si le règlement écrit « obligatoire »
    ({"obligatoire": True}, CONSEILLEE, "obligatoire"), ({"obligatoire": True}, MUET, "obligatoire"), ({"obligatoire": True}, AUCUNE, "obligatoire"),
    ({"obligatoire": False, "details": "Sur rendez-vous"}, RC, "obligatoire"),
    ({"obligatoire": False, "details": "Attestation à joindre si la visite est faite"}, A_JOINDRE, "facultative"),
    ({"obligatoire": False, "details": "Sur rendez-vous"}, MUET, "facultative"), ({"obligatoire": None, "details": "Visite obligatoire"}, MUET, "obligatoire"),
    ({"obligatoire": False, "details": "Aucune visite prévue"}, MUET, "aucune"), ({"obligatoire": False, "details": "Pas de visite"}, AUCUNE, "aucune"),
    # celle d'un marché à venir n'est pas celle de cette remise ; dite obligatoire par le règlement, elle reste
    ({"obligatoire": False, "details": "Visites précisées dans chaque marché subséquent"}, MUET, "non_mentionnee"),
    (None, _piece("RC.pdf", "rc", "Lorsque la consultation d'un marché subséquent prévoit une visite, elle en précise les modalités."), "non_mentionnee"),
    (None, _piece("RC.pdf", "rc", "Une visite du site est organisée avant chaque bon de commande."), "non_mentionnee"),
    (None, _piece("RC.pdf", "rc", "La visite est obligatoire pour l'accord-cadre et pour chaque marché subséquent."), "obligatoire"),
    # un additif en annonce une
    ({"obligatoire": False, "date": "2027-02-17"}, AUCUNE, "facultative"),
])
def test_le_statut_montre(dite, rc, statut):
    assert build_critical_fields({"visite_site": dite}, None, [CCAP, rc])["visite_site"]["value"]["statut"] == statut


def test_une_visite_seulement_evoquee_montre_la_phrase_qui_l_evoque():
    ccap = _piece("CCAP.odt", "ccap", "7.4 Visites de chantier\nElles ont lieu chaque semaine.\n14.1 Accès\nCe point sera traité lors de la visite du site.")
    champ = build_critical_fields({"visite_site": {"obligatoire": False, "details": "Évoquée au CCAP", "date": None}}, None, [MUET, ccap])["visite_site"]
    assert champ["value"]["statut"] == "facultative"
    assert champ["source"]["document"] == "CCAP.odt" and "lors de la visite du site" in champ["source"]["excerpt"]
    assert build_critical_fields({"visite_site": None}, None, [MUET, ccap])["visite_site"] == {"value": {"statut": "non_mentionnee", "date": None}, "source": None}


@pytest.mark.parametrize("dite,jour", [
    (None, "2027-02-12"), ({"obligatoire": True, "date": "mercredi 17 février 2027"}, "2027-02-17"), ({"obligatoire": True, "details": "Le 17/02/2027 à 9h"}, "2027-02-17"),
    ({"obligatoire": True, "date": "sur rendez-vous"}, "2027-02-12"),
])
def test_le_jour_montre(dite, jour):
    assert build_critical_fields({"visite_site": dite}, None, [RC])["visite_site"]["value"] == (LE_12 if jour == LE_12["date"] else {"statut": "obligatoire", "date": jour})


DEUX_JOURS = "Date limite de remise des offres : le 15/03/2027 à 12h00.\nLa visite est obligatoire. Elle aura lieu le vendredi 12 février ou le vendredi 19 février."


@pytest.mark.parametrize("dite, jours", [
    ({"date": "2027-02-12"}, ["2027-02-12", "2027-02-19"]), ({"date": "2027-02-19"}, ["2027-02-12", "2027-02-19"]), ({}, ["2027-02-12", "2027-02-19"]),
    ({"date": "2027-02-24"}, None),                               # le règlement ne donne pas ce jour-là : le sien ne s'y ajoute pas
])
def test_tous_les_jours_du_reglement_se_montrent(dite, jours):
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, **dite}}
    valeur = build_critical_fields(infos, [], [_piece("RC.pdf", "rc", DEUX_JOURS)])["visite_site"]["value"]
    assert (valeur["date"], valeur.get("jours")) == (jours[0] if jours else dite["date"], jours)


FERMETURE = _piece("RC.pdf", "rc", "Il ne sera pas effectué de visites des lieux du mercredi 10/02/2027 inclus au dimanche\n14/02/2027 inclus.\n"
                                  "La visite sur site est obligatoire. L'attestation de visite signée est à joindre à l'offre.")
SANS = [["2027-02-10", "2027-02-14"]]


@pytest.mark.parametrize("dite, jour", [
    (None, None), ({"details": "Visite obligatoire ; aucune visite du 10/02/2027 au 14/02/2027 inclus."}, None), ({"date": "2027-02-10"}, None),
    ({"details": "Le 14/02/2027"}, None),
    ({"date": "2027-02-10", "details": "Aucune visite du 10/02/2027 au 14/02/2027. Visite le 17/02/2027."}, "2027-02-17"), ({"date": "2027-02-17"}, "2027-02-17"),
])
def test_un_jour_sans_visite_n_est_jamais_montre_comme_le_sien(dite, jour):
    """Vu sur un vrai règlement : la période de fermeture de l'université sortait comme « jours proposés », et la visite obligatoire tombait dedans."""
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": dite and {"obligatoire": True, **dite}}
    assert build_critical_fields(infos, [], [FERMETURE])["visite_site"]["value"] == {"statut": "obligatoire", "date": jour, "sans": SANS}


@pytest.mark.parametrize("dite, jour", [
    ({"details": "Sur rendez-vous. Site fermé du 09/02/2027 au soir jusqu'au 15/02/2027."}, None), ({"date": "2027-02-09"}, None),
    ({"date": "2027-02-15"}, None), ({"date": "2027-02-16"}, "2027-02-16")])
def test_le_soir_de_la_fermeture_n_est_pas_un_rendez_vous(dite, jour):
    """Sinon l'écran dit la visite passée, quand elle reste à prendre."""
    texte = "Une visite sur site est obligatoire, sur rendez-vous\nNOTA : le site est fermé du 09/02/2027 au soir jusqu’au 15/02/2027 au matin"
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, **dite}}
    valeur = build_critical_fields(infos, [], [_piece("RC.pdf", "rc", texte)])["visite_site"]["value"]
    assert (valeur["date"], valeur["sans"]) == (jour, [["2027-02-10", "2027-02-14"]])
    propose = _piece("RC.pdf", "rc", "Visite obligatoire le 9 février 2027 à 10 h. Site fermé du 09/02/2027 au soir jusqu’au 15/02/2027.")
    assert build_critical_fields(infos, [], [propose])["visite_site"]["value"]["date"] == ("2027-02-09" if dite.get("date") != "2027-02-16" else "2027-02-16")


def test_ce_que_l_ia_dit_des_jours_sans_visite_se_comprend_aussi_sans_le_reglement():
    dite = {"obligatoire": True, "details": "Visite obligatoire ; aucune visite du 10/02/2027 au 14/02/2027 inclus."}
    assert build_critical_fields({"visite_site": dite}, [], [])["visite_site"]["value"] == {"statut": "obligatoire", "date": None}


def test_un_additif_qui_ouvre_la_visite_un_jour_ferme_a_raison():
    source = {"document": "Additif.pdf", "page": 1, "excerpt": "Une visite aura lieu le 12 février."}
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, "date": "2027-02-12"}, "additifs": {"visite_site.date": {"avant": None, "source": source}}}
    assert build_critical_fields(infos, [], [FERMETURE])["visite_site"] == {"value": {"statut": "obligatoire", "date": "2027-02-12"}, "source": source}


def test_un_additif_qui_deplace_la_visite_n_en_laisse_qu_un_jour():
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, "date": "2027-02-19"},
             "additifs": {"visite_site.date": {"avant": "2027-02-12", "source": {"document": "Additif.pdf", "page": 1, "excerpt": "La visite est reportée au 19 février."}}}}
    assert build_critical_fields(infos, [], [_piece("RC.pdf", "rc", DEUX_JOURS)])["visite_site"]["value"] == {"statut": "obligatoire", "date": "2027-02-19"}


SANS_ANNEE = "4.3. Visite du site est obligatoire pour certains lots\nLes dates de visites ont été déterminées comme suit :\n• Le jeudi 04/02 et le mardi 09/02\nARTICLE 5 DÉPÔT\n"


def test_deux_jours_ecrits_en_chiffres_sans_leur_annee():
    """Salle de sports, janvier 2027 : « Le jeudi 03/12 et le mardi 08/12 » ne se lisait pas, et la visite obligatoire n'avait aucune date."""
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, "date": None}}
    valeur = build_critical_fields(infos, [], [_piece("RC.pdf", "rc", SANS_ANNEE)])["visite_site"]["value"]
    assert valeur == {"statut": "obligatoire", "date": "2027-02-04", "jours": ["2027-02-04", "2027-02-09"], "periode": False}


@pytest.mark.parametrize("ecrit", ["le mercredi 04/02", "l'article 04/02", "jeudi 04/13", "les mardis 04/02"])
def test_deux_nombres_ne_font_pas_toujours_un_jour(ecrit):
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, "date": None}}
    lus = build_critical_fields(infos, [], [_piece("RC.pdf", "rc", f"Visite obligatoire : elle est organisée {ecrit}.")])["visite_site"]["value"]
    assert lus["date"] is None and "jours" not in lus


@pytest.mark.parametrize("passage, jours", [
    ("Une visite complémentaire est possible sur site le vendredi 19 février matin.", ["2027-02-04", "2027-02-09", "2027-02-19"]),
    ("Un créneau supplémentaire est ouvert : vendredi 19 février.", ["2027-02-04", "2027-02-09", "2027-02-19"]),
    ("La visite aura lieu le vendredi 19 février, et non plus le 4.", None),                    # déplacée : un seul jour
])
def test_une_visite_complementaire_s_ajoute_a_celles_du_reglement(passage, jours):
    source = {"document": "Réponses.pdf", "page": None, "excerpt": passage}
    infos = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, "date": "2027-02-19"}, "additifs": {"visite_site.date": {"avant": None, "source": source}}}
    valeur = build_critical_fields(infos, [], [_piece("RC.pdf", "rc", SANS_ANNEE)])["visite_site"]["value"]
    assert valeur.get("jours") == jours and valeur["date"] == (jours or ["2027-02-19"])[0] and valeur.get("ajoute") == (jours and jours[-1])


def test_l_exigence_d_un_cahier_se_montre_avec_ce_que_dit_le_reglement():
    """Même quand l'IA n'a retenu que « Visite conseillée » ; sans désaccord, le conseil du règlement seul."""
    for dite in (None, {"obligatoire": False, "details": "Visite conseillée ; contact : la mairie"}, {"obligatoire": True}):
        champ = build_critical_fields({"visite_site": dite}, None, [CONSEILLEE, CCTP])["visite_site"]
        assert champ["value"] == {"statut": "obligatoire", "date": None, "reglement": "conseillée"} and champ["source"]["document"] == "CCTP.pdf"
    assert build_critical_fields({}, None, [CONSEILLEE, CCAP])["visite_site"]["value"] == {"statut": "facultative", "date": None, "conseillee": True}


@pytest.mark.parametrize("suite,conseillee", [
    ("Toutefois, elle est recommandée pour les lots 01 – terrassements – VRD et lot 02 – gros œuvre : contactez l'accueil.", {"1", "2"}),
    ("Cependant, elle est fortement conseillée.", {"1", "2", "14"}),
    ("Toutefois, une visite est possible sur rendez-vous.", set()),
    ("Une réunion est conseillée pour le lot 14.", set())])
def test_une_visite_libre_puis_recommandee_a_certains_lots(suite, conseillee):
    """« Il n'est pas imposé de visite. Toutefois, elle est recommandée pour les lots 01 et 02 » : ces lots-là le voient, avec la phrase."""
    rc = _piece("RC.pdf", "rc", f"9) Visite sur site : il n'est pas imposé de visite sur site. {suite}")
    for numero in ("1", "2", "14"):
        champ = build_critical_fields({"visite_site": {"obligatoire": False}}, None, [rc], lot=f"lot{numero}")["visite_site"]
        assert (champ["value"]["statut"], champ["value"].get("conseillee", False)) == ("facultative", numero in conseillee), numero
        assert numero not in conseillee or "elle est" in champ["source"]["excerpt"]


@pytest.mark.parametrize("fait,montre", [("visite_site.obligatoire", False), ("visite_site.date", True)])
def test_un_additif_qui_la_rend_obligatoire_leve_le_desaccord(fait, montre):
    """Celui qui n'en change que le jour ne dit pas laquelle des deux pièces croire."""
    source = {"document": "Additif n°1.pdf", "page": None, "excerpt": "La visite du site du 17/02/2027 est obligatoire."}
    infos = {"visite_site": {"obligatoire": True, "date": "2027-02-17"}, "additifs": {fait: {"source": source, "avant": None}}}
    champ = build_critical_fields(infos, None, [CONSEILLEE, CCTP])["visite_site"]
    assert ("reglement" in champ["value"], champ["source"]["document"]) == ((True, "CCTP.pdf") if montre else (False, "Additif n°1.pdf"))
    assert champ["value"]["date"] == "2027-02-17"


def test_l_additif_qui_la_change_en_est_la_source():
    source = {"document": "Additif n°1.pdf", "page": None, "excerpt": "La visite est reportée au 17/02/2027."}
    infos = {"visite_site": {"obligatoire": True, "date": "2027-02-17"}, "additifs": {"visite_site.date": {"source": source, "avant": "2027-02-12"}}}
    assert build_critical_fields(infos, None, [RC])["visite_site"] == {"value": {"statut": "obligatoire", "date": "2027-02-17"}, "source": source}


def test_le_memoire_ne_met_pas_la_visite_apres_la_remise():
    """Dans les onze mémoires d'essai, la visite du site ouvrait la période de préparation, après la notification."""
    [consigne] = [ligne for ligne in MEMOIRE_GENERATION_SYSTEM.splitlines() if "visite" in ligne.lower()]
    assert "AVANT la remise de l'offre" in consigne and "jamais une étape de la préparation ni du calendrier" in consigne
    assert "n'écris jamais qu'elle a eu lieu" in consigne and "[À COMPLÉTER : date de la visite du site, si elle a été faite]" in consigne


def test_le_memoire_ne_dit_la_visite_que_si_l_entreprise_l_a_faite(client, db_session, test_org):
    """« Visite du site effectuée le [À COMPLÉTER] » affirmait une visite que personne n'avait confirmée."""
    from schemas.memoire import MemoireGenerateRequest
    from services.ai.memoire_entreprise import chantier_dit
    variables = MemoireGenerateRequest(nb_ouvriers=4, delai="10 semaines", visite_le="2027-03-01").model_dump(exclude_none=True)
    assert variables["visite_le"] == "2027-03-01" and chantier_dit(variables)["visite du site, avant l'offre"] == "faite le 1er mars 2027"
    assert MemoireGenerateRequest(visite_le="").visite_le == "" and not any("visite" in nom for nom in chantier_dit({"nb_ouvriers": 4, "visite_le": ""}))
    for faux in ("01/03/2027", "2027-02-30", "2027-03-01T08:00:00"):
        assert client.post("/api/projects/x/memoire/generate", json={"visite_le": faux}).status_code == 422


def test_avant_toute_analyse_la_carte_et_le_retro_planning_la_disent(client, db_session, test_org):
    db_session.add(Project(id="ao-visite", organization_id=test_org.id, name="Groupe scolaire"))
    db_session.flush()
    db_session.add_all(ProjectDocument(project_id="ao-visite", type=p.type, file_name=p.file_name, file_url=f"/uploads/{p.file_name}", related_lots=["all"],
                                       extracted_text=p.extracted_text) for p in (CCAP, RC))
    db_session.commit()
    champ = client.get("/api/projects/ao-visite/critical-fields").json()["fields"]["visite_site"]
    assert champ["value"] == LE_12 and champ["source"]["document"] == "RC.pdf"
    etapes = client.get("/api/projects/ao-visite/retroplanning").json()["steps"]
    assert [(e["id"], e["date"]) for e in etapes if e["id"] == "visite"] == [("visite", "2027-02-12")]


def test_la_visite_dit_son_heure_et_quand_prevenir():
    infos = {"date_limite_reponse": "2027-01-27", "visite_site": {"obligatoire": True, "date": "2027-01-12", "details": None}}

    def lue(texte, **plus):
        return build_critical_fields({**infos, **plus}, [], [_piece("RC.pdf", "rc", texte)])["visite_site"]["value"]
    dates = "Les visites obligatoires sont organisées :\n• Le 12 janvier 2027 à 14 heures\n• Le 14 janvier 2027 à 10 heures\n"
    prevenue = lue(dates + "Transmettre au plus tard trois (3) jours avant la date de la visite une demande d'accès.")
    assert prevenue["heures"] == {"2027-01-12": "à 14\u00a0h", "2027-01-14": "à 10\u00a0h"} and prevenue["jours"] == ["2027-01-12", "2027-01-14"]
    assert prevenue["limites"] == [{"quoi": "annonce", "delai": "3 jours", "jours": 3}]
    assert lue(dates + "Les candidats s'inscrivent au préalable auprès de l'acheteur.")["limites"] == [{"quoi": "annonce"}]
    demandee = lue(dates + "S'inscrire à la visite. Toute demande de visite reçue moins de 8 jours avant la date limite de remise des offres est refusée.")
    assert [limite["quoi"] for limite in demandee["limites"]] == ["demande"], "un délai dit mieux qu'une inscription sans date"
    seule = lue("La visite obligatoire aura lieu le 12 janvier 2027 à 14h.")
    assert seule["heures"] == {"2027-01-12": "à 14\u00a0h"} and "limites" not in seule and "jours" not in seule


def test_la_visite_dit_jusqu_a_quand_la_demander():
    texte = "Une visite du site est conseillée. Toute demande de visite reçue moins de 8 jours avant la date limite de remise des offres est refusée."
    infos = {"date_limite_reponse": "2027-01-20"}
    lue = build_critical_fields(infos, [], [_piece("RC.pdf", "rc", texte)])["visite_site"]["value"]
    assert (lue["statut"], lue["limites"]) == ("facultative", [{"quoi": "demande", "delai": "8 jours", "jours": 8}])
    assert "limites" not in build_critical_fields(infos, [], [_piece("CCTP.pdf", "cctp", texte)])["visite_site"]["value"], "le règlement seul le fixe"


# ─── Ce que l'acheteur a répondu ─────────────────────────────────────────────

REPONSE = """Mairie de Valfleury
OBJET : Réponse 1 à une demande de renseignements.
Question 1 : « La visite est-elle obligatoire ? Pour tous les lots ? Inscription préalable sur l'un des 2 créneaux ? »
Réponse :
 La visite est très fortement recommandée pour les lots suivants et impactera fortement la note finale :
• Lot 00 – Désamiantage.
• Lot 03 – Couverture/étanchéité
La visite est facultative mais pourra être prise en compte dans l’analyse des offres pour les autres lots.
Il est préférable de s’inscrire aux visites.
"""
CERTIFICAT = _piece("RC.pdf", "rc", "Un certificat de visite des lieux à signer par le maître d'ouvrage.\nLes visites sont prévues le lundi 1er février 2027 à 14h00.")
LUE = {"date_limite_reponse": "2027-03-15", "visite_site": {"obligatoire": True, "date": "2027-02-01"}}


def _visite_dite(additif, lot=None, rc=CERTIFICAT, infos=LUE):
    champ = build_critical_fields(infos, None, [rc, _piece("Réponse 1.pdf", "additif", additif)], lot)["visite_site"]
    valeur = champ["value"]
    return valeur["statut"], [cle for cle in ("conseillee", "compte") if valeur.get(cle)], champ["source"]["document"]


def test_la_reponse_de_l_acheteur_dit_ce_que_vaut_la_visite_pour_chaque_lot():
    """Mairie : le règlement demande un certificat de visite, l'IA la disait obligatoire ; l'acheteur a répondu à un candidat."""
    assert _visite_dite(REPONSE, "lot0") == _visite_dite(REPONSE, "lot3") == ("facultative", ["conseillee", "compte"], "Réponse 1.pdf")
    assert _visite_dite(REPONSE, "lot6") == ("facultative", ["compte"], "Réponse 1.pdf")
    assert _visite_dite(REPONSE) == ("facultative", ["conseillee", "compte"], "Réponse 1.pdf")                    # tout le dossier : le plus exigeant
    assert _visite_dite("La visite est facultative pour le lot 2, sans incidence sur la note.", "lot2") == ("facultative", [], "Réponse 1.pdf")
    deux = ("La visite est facultative pour le lot 3, sans incidence sur la note.\n"
            "La visite est facultative mais sera prise en compte dans l'analyse des offres pour les autres lots.")
    assert [_visite_dite(deux, lot)[1] for lot in ("lot3", "lot6")] == [[], ["compte"]]                              # « les autres » ne le comprennent pas
    assert _visite_dite("La visite reste obligatoire pour tous les lots.", "lot2", infos={}) == ("obligatoire", [], "Réponse 1.pdf")


AU_TELEPHONE = ("1.7 Visite du site\nIl est conseillé de faire une visite des lieux. Pour cela, prendre contact avec les services techniques "
              "(06.11.14.18.78, 06-11-14-18-79 ou 02.98.14.02.27).\n1.8 Questions")


def test_la_visite_que_le_reglement_conseille_se_dit_recommandee_et_un_telephone_n_est_pas_un_jour():
    dossier = visite.du_dossier([_piece("RC.pdf", "rc", AU_TELEPHONE)], REMISE)
    assert (dossier.lue.statut, dossier.jour, visite.conseillee(dossier.lue)) == ("facultative", None, True)
    champ = build_critical_fields({"visite_site": {"obligatoire": False, "details": "Visite conseillée, contacter le 06.11.14.18.78."}}, None,
                                  [_piece("RC.pdf", "rc", AU_TELEPHONE)], "lot6")["visite_site"]
    assert champ["value"] == {"statut": "facultative", "date": None, "conseillee": True} and "conseillé de faire une visite" in champ["source"]["excerpt"]
    for texte in ("Les candidats sont fortement incités à effectuer une visite des lieux.", "Les entreprises sont vivement invitées à faire une visite du site.",
                  "La visite des lieux est préconisée, sans être obligatoire.", "La visite des lieux est fortement souhaitée.",
                  "2.8 Visite des lieux d'exécution\nLes candidats sont fortement incités à effectuer une visite des lieux.\n2.9 Questions"):    # le titre ne dit rien
        assert build_critical_fields({}, None, [_piece("RC.pdf", "rc", texte)], "lot6")["visite_site"]["value"]["conseillee"], texte
    for texte in ("La visite est facultative.", "La visite du site est obligatoire.", "Visite du site\nLes candidats qui souhaitent faire une visite du site écrivent à la mairie."):
        assert "conseillee" not in build_critical_fields({}, None, [_piece("RC.pdf", "rc", texte)], "lot6")["visite_site"]["value"]


def test_une_reponse_ne_leve_pas_ce_qu_une_piece_ecrit_obligatoire():
    ecrite = _piece("RC.pdf", "rc", "La visite du site est obligatoire.")
    assert _visite_dite(REPONSE, "lot6", rc=ecrite) == ("obligatoire", [], "RC.pdf")
    for muette in ("Le casque est obligatoire lors de la visite.", "La visite est-elle recommandée ?", "Question 2 : la visite est-elle facultative ?",
                   "Une nouvelle visite pourra être organisée si des candidats le souhaitent.", "La visite est facultative pour le lot 3."):
        assert _visite_dite(muette, "lot6")[0] == "obligatoire", muette


POUR_CERTAINS_LOTS = """5.2 Visite des lieux

Il est obligatoire de faire une visite des lieux avant de remettre l'offre, pour les lots :
LOT 01 : Gros-œuvre
LOT 02 : Charpente

Commune d'Exemple - Règlement de la consultation
Page 9 / 20

- LOT 04 : Couverture
Les visites auront lieu le 12/02/2027 à 10 h.

6. Pièces de la candidature
L'attestation de visite, obligatoire pour les lots 1, 2 et 4.
"""


@pytest.mark.parametrize("lot,attendu", [("lot1", None), ("lot2", None), ("lot4", None), ("lot4b", None), ("lot3", ["1", "2", "4"]), ("lot15", ["1", "2", "4"]), (None, None)])
def test_la_visite_exigee_pour_d_autres_lots_ne_l_est_pas_pour_celui_ci(lot, attendu):
    """Le règlement d'un marché de quinze lots ne l'exigeait que pour neuf : l'écran la disait « Obligatoire » à l'électricien."""
    dits = visite.pour_d_autres_lots([_piece("RC.pdf", "rc", POUR_CERTAINS_LOTS)], lot)
    assert (dits and dits.lots) == attendu
    champ = build_critical_fields({"visite_site": {"obligatoire": True, "details": "Visite obligatoire", "date": "2027-02-12"}}, None,
                                  [_piece("RC.pdf", "rc", POUR_CERTAINS_LOTS)], lot)["visite_site"]
    assert champ["value"]["statut"] == ("facultative" if attendu else "obligatoire")
    assert champ["value"].get("exigee_pour") == ("lots 1, 2 et 4" if attendu else None)
    assert champ["value"]["date"] == "2027-02-12" and "pour les lots" in champ["source"]["excerpt"] + "pour les lots" * (not attendu)


def test_la_liste_coupee_par_un_bas_de_page_se_lit_jusqu_au_bout():
    rc = [_piece("RC.pdf", "rc", POUR_CERTAINS_LOTS.partition("6. Pièces")[0])]
    assert visite.pour_d_autres_lots(rc, "lot4") is None and visite.pour_d_autres_lots(rc, "lot3").lots == ["1", "2", "4"]


POUR_TROIS_LOTS = """2.4 Visite des sites et questions
Compte tenu des enjeux, une visite du site est obligatoire pour les lots :
-
Lot 2 GROS OEUVRE
Lot 3 CHARPENTE
et fortement recommandée mais non obligatoire pour les autres lots.
Les visites du site sont fixées :
- Au Jeudi 07 Janvier 2027 à 09h00, au cinéma.
- Au Jeudi 14 Janvier 2027 à 10h00, au cinéma.
La commune ne pourra pas être tenue pour responsable.
"""
COMMUN = "0.5 VISITE DU SITE\nL'entreprise procédera à une visite obligatoire sous peine de se voir écarter sans examen de son offre.\n"


def _visite_du(lot, *pieces):
    return build_critical_fields({"visite_site": {"obligatoire": True, "details": "Visite", "date": "2027-01-07"}, "date_limite_remise": "2027-01-21"}, None, list(pieces), lot)["visite_site"]


def test_une_puce_seule_ouvre_la_liste_et_deux_jours_se_disent_au():
    """« obligatoire pour les lots : / - / Lot 2… », puis « - Au jeudi 7… - Au jeudi 14… » : le second rendez-vous ne se lisait pas."""
    rc = _piece("RC.pdf", "rc", POUR_TROIS_LOTS)
    sien, autre = _visite_du("lot2", rc), _visite_du("lot12", rc)
    assert sien["value"]["statut"] == "obligatoire" and sien["value"]["jours"] == ["2027-01-07", "2027-01-14"]
    assert sien["value"]["heures"] == {"2027-01-07": "à 9\u00a0h", "2027-01-14": "à 10\u00a0h"}
    assert (autre["value"]["statut"], autre["value"]["conseillee"], autre["value"]["exigee_pour"]) == ("facultative", True, "lots 2 et 3")
    sans_conseil = _visite_du("lot12", _piece("RC.pdf", "rc", POUR_TROIS_LOTS.replace("fortement recommandée mais non obligatoire", "libre")))
    assert "conseillee" not in sans_conseil["value"] and sans_conseil["value"]["exigee_pour"] == "lots 2 et 3"


def test_le_cahier_commun_l_exige_de_tous_le_reglement_de_deux_lots():
    """Le peintre voyait « Obligatoire » sans savoir que le règlement ne l'exige pas de lui : les deux se disent, et la question est prête."""
    from services.points_eclaircir import _de_la_visite
    pieces = _piece("RC.pdf", "rc", POUR_TROIS_LOTS), _piece("CCTP.pdf", "cctp", COMMUN)
    pour_12, pour_2 = _visite_du("lot12", *pieces), _visite_du("lot2", *pieces)
    assert (pour_12["value"]["statut"], pour_12["value"]["reglement"], pour_12["source"]["document"]) == ("obligatoire", "conseillée", "CCTP.pdf")
    assert pour_12["value"]["jours"] == ["2027-01-07", "2027-01-14"]
    assert "reglement" not in pour_2["value"] and pour_2["source"]["document"] == "RC.pdf"
    [question] = _de_la_visite(pieces, ["lot2", "lot12"])
    assert question["question"].startswith("Le règlement n'exige la visite du site que pour les lots 2 et 3, alors que la pièce « CCTP » l'exige")
    assert "obligatoire pour les autres lots" in question["question"]
    assert _de_la_visite(pieces, ["lot2"]) == [] == _de_la_visite(pieces[:1], ["lot12"])


def test_un_additif_qui_l_exige_l_emporte_sur_les_lots_du_reglement():
    source = {"document": "Additif.pdf", "page": 1, "excerpt": "La visite du site est obligatoire."}
    infos = {"visite_site": {"obligatoire": True, "date": "2027-02-12"}, "additifs": {"visite_site.obligatoire": {"avant": False, "source": source}}}
    assert build_critical_fields(infos, None, [_piece("RC.pdf", "rc", POUR_CERTAINS_LOTS)], "lot12")["visite_site"]["value"]["statut"] == "obligatoire"


@pytest.mark.parametrize("pieces", [
    [POUR_CERTAINS_LOTS + "\nLa visite du site est obligatoire.\n"],                                  # une autre phrase l'exige de tous
    ["Une visite du site est obligatoire pour tous les lots.\n"],
    ["La visite du site est obligatoire pour les autres lots.\n"],                                     # lesquels ?
    ["La visite du site est obligatoire pour les lots suivants :\ngros-œuvre, charpente\n"],           # nommés sans numéro
    ["La visite du site est facultative.\n"],
    ["Une visite du site est obligatoire pour les lots 1 à 15.\n"],
])
def test_dans_le_doute_la_visite_reste_obligatoire(pieces):
    assert visite.pour_d_autres_lots([_piece(f"RC {i}.pdf", "rc", texte) for i, texte in enumerate(pieces)], "lot12") is None


def test_une_autre_piece_qui_l_exige_la_garde_obligatoire():
    rc, ccap = _piece("RC.pdf", "rc", POUR_CERTAINS_LOTS), _piece("CCAP.pdf", "ccap", "Le candidat devra obligatoirement effectuer une visite du site avant la remise de son offre.\n")
    assert visite.pour_d_autres_lots([rc], "lot12") and visite.pour_d_autres_lots([rc, ccap], "lot12") is None


CONTRAT_COMMUN = """7.3 Connaissance des lieux
Les entreprises des lots suivants :
- Lot n°01 : Gros-œuvre
- Lot n°02 : Terrassements
devront obligatoirement effectuer une visite du site avant la remise de leur offre.
"""
RC_CONSEILLE = "5.3 Visite du site\nLa visite du site est fortement conseillée avant la remise de l'offre.\n5.4 Questions\n"


def test_un_cahier_commun_qui_ne_l_exige_que_de_deux_lots_n_oblige_pas_les_autres():
    """Le contrat de douze lots ne l'exigeait que des deux premiers, le règlement la conseillait : l'électricien la lisait « Obligatoire »."""
    rc = _piece("RC.pdf", "rc", RC_CONSEILLE)
    ccap = SimpleNamespace(**{**vars(_piece("CCAP.pdf", "ccap", CONTRAT_COMMUN)), "related_lots": ["all"]})
    infos = {"visite_site": {"obligatoire": False, "details": None, "date": None}}
    assert visite.pour_d_autres_lots([rc, ccap], "lot10").lots == ["1", "2"]
    assert visite.pour_d_autres_lots([rc, ccap], "lot1") is None and visite.pour_d_autres_lots([rc, ccap], "lot2") is None
    champ = build_critical_fields(infos, None, [rc, ccap], "lot10")["visite_site"]
    assert (champ["value"]["statut"], champ["value"]["conseillee"], champ["value"]["exigee_pour"]) == ("facultative", True, "lots 1 et 2")
    assert "conseillée" in champ["source"]["excerpt"]
    for lot in ("lot1", "lot2"):
        assert build_critical_fields(infos, None, [rc, ccap], lot)["visite_site"]["value"]["statut"] == "obligatoire"
    muet = build_critical_fields(infos, None, [MUET, ccap], "lot10")["visite_site"]
    assert muet["value"]["exigee_pour"] == "lots 1 et 2" and muet["source"]["document"] == "CCAP.pdf"


def test_le_cahier_d_un_seul_lot_ne_dispense_personne():
    """Ce qu'un cahier propre à un lot écrit ne vaut que pour lui, et s'il exige la visite, c'est de lui."""
    ccap = SimpleNamespace(**{**vars(_piece("CCAP lot 10.pdf", "ccap", CONTRAT_COMMUN)), "related_lots": ["lot10"]})
    assert visite.pour_d_autres_lots([ccap], "lot10") is None


def test_une_reponse_de_l_acheteur_ou_un_additif_l_emporte_sur_les_lots_du_reglement():
    rc = _piece("RC.pdf", "rc", POUR_CERTAINS_LOTS)
    reponse = _piece("Réponse 1.pdf", "additif", "La visite du site est désormais obligatoire pour le lot 12.\n")
    infos = {"visite_site": {"obligatoire": True, "details": "Visite obligatoire", "date": None}}
    valeur = build_critical_fields(infos, None, [rc, reponse], "lot12")["visite_site"]["value"]
    assert valeur["statut"] == "obligatoire" and "exigee_pour" not in valeur
    assert build_critical_fields(infos, None, [rc, reponse], "lot13")["visite_site"]["value"]["exigee_pour"] == "lots 1, 2 et 4"
