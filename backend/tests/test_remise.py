"""La remise des offres se lit dans les textes : l'IA n'en rend que le jour.

Une heure écrite autrement que juste après « remise des offres : le … » manquait à l'écran et aux alertes : deux des cinq vrais règlements
essayés. Un additif qui n'avançait que l'heure, le même jour, était ignoré : le client aurait déposé après la clôture. Phrases inventées."""
import time
from datetime import date
from types import SimpleNamespace

import pytest

from services import remise
from services.critical_fields import _strip_accents, build_critical_fields

JOUR = date(2027, 1, 15)


@pytest.fixture(autouse=True)
def le_24_decembre(monkeypatch):
    monkeypatch.setattr(remise, "aujourdhui", lambda: date(2026, 12, 24))


def _plie(texte: str) -> str:
    return _strip_accents(texte.lower())


def _heures(lignes: str) -> dict[str, tuple]:
    """« 12h00 | la phrase » : ce qui est attendu, et ce qui est lu. « / » : un retour à la ligne."""
    paires = [ligne.split(" | ") for ligne in lignes.strip().splitlines()]
    return {texte: (attendu, (lue.heure if (lue := remise.lire(_plie(texte.replace(" / ", "\n")), JOUR)) else None) or "-") for attendu, texte in paires}


def _toutes_justes(lignes: str) -> None:
    assert {texte: lue for texte, (attendue, lue) in _heures(lignes).items() if lue != attendue} == {}


# ─── Dans un règlement ────────────────────────────────────────────────────────

def test_l_heure_de_la_remise_comme_les_reglements_l_ecrivent():
    _toutes_justes("""
12h00 | Date limite de remise des offres : 15/01/2027 à 12h00
17h00 | DATE ET HEURE LIMITES DE RECEPTION DES OFFRES : vendredi 15 janvier 2027 à 17h Commune
12h00 | DATE ET HEURE LIMITES DE RECEPTION DES OFFRES : VENDREDI 15 JANVIER 12H00 Sommaire 1 - Objet
12h00 | Les plis doivent être remis au plus tard vendredi 15 janvier 2027 à 12h00. Les plis déposés postérieurement à la date
16h00 | REMISE DES OFFRES : LE VENDREDI 15 JANVIER 2027 AVANT 16H00 DELAI DE RIGUEUR
17h00 | Remise des offres : Date limite de réception : Vendredi 15 janvier 2027 / Heure limite de réception : 17 heures 00 / Tous les montants
16h00 | Date limite de réception des offres : le 15/01/2027, 16 h 00, heure de Paris
12h00 | Date et heure limites de réception des offres / Date : 15/01/2027 Heure : 12:00
12h00 | Réception des plis avant le 15/01/2027 – 12 h 00 dernier délai
12h00 | Dépôt des plis au plus tard le 15/01/27 à 12h
12h00 | La remise des plis est fixée au vendredi 15 janvier 2027 à midi.
16h00 | Les offres seront déposées avant 16h00 le vendredi 15 janvier 2027
12h00 | Date limite de remise des offres : 15/01/2027 (heure de Paris) à 12h00
12h30 | Date limite de remise des offres : 15.01.2027 à 12h30min
23h59 | Date limite de dépôt des candidatures : 2027-01-15 23:59:59
12h30 | Date limite de remise des offres : vendredi 15 janvier 2027 au plus tard, délai fixé à 12 h 30.
17h00 | Remise des offres pour les travaux de voirie du chantier de la mairie : 15/01/2027 à 17h00
12h00 | DLRO : 15/01/2027 12:00
12h00 | Date limite d'envoi des offres : 15/01/2027 à 12h00
12h00 | Renseignements : mairie, 02 99 00 00 00. Date limite : 15/01/2027 à 12h00
12h00 | Date limite de réception des offres : 15/01/2027 Heure limite de réception des offres : 12:00
12h00 | Date et heure limites de remise des offres / Vendredi 15 janvier 2027 / 12h00
12h00 | 12 h 00 / 15 janvier 2027 / DATE LIMITE DE REMISE DES OFFRES
12h00 | Le 15/01/2027 avant 12h00 : remise des offres
16h00 | Date limite de remise des offres : 15/01/2027 à 16 : 00
12h00 | Questions : 08/01/2027. Clôture : 15/01/2027 à 12h00
""")


def test_parmi_d_autres_heures_celle_de_la_remise():
    """De deux heures pour la même remise, la plus tôt : déposer trop tard coûte le marché, trop tôt ne coûte rien."""
    _toutes_justes("""
12h00 | Visite : 05/01/2027 à 9h00 / Questions : 08/01/2027 à 17h00 / Remise des offres : 15/01/2027 à 12h00 / Ouverture des plis : 15/01/2027 à 14h00
12h00 | Ouverture des plis : 15/01/2027 à 14h00 / Remise des offres : 15/01/2027 à 12h00
12h00 | Date limite de remise des offres : 15/01/2027 à 12h00. Ouverture des plis à 14h00.
12h00 | Les plis seront remis à l'accueil de la mairie (ouvert de 9h00 à 12h00 et de 14h00 à 18h00) avant le 15/01/2027 à 12h00
12h00 | Remise des offres papier : 15/01/2027 à 12h00. Remise des offres électroniques : 15/01/2027 à 16h00.
9h30 | Remise des offres papier : 15/01/2027 à 12h00. Remise des offres électroniques : 15/01/2027 à 9h30.
""")


def test_une_heure_qui_n_est_pas_celle_de_la_remise_ne_se_montre_pas():
    _toutes_justes("""
- | Date limite de remise des offres : 15/01/2027. Ouverture des plis à 14h00
- | Date limite de remise des offres : 15/01/2027 / Ouverture des plis : 15/01/2027 à 14h00
- | Séance d'ouverture des plis le 15/01/2027 à 14h00
- | Les offres seront ouvertes le 15/01/2027 à 14h00
- | La commission se réunira le 15/01/2027 à 9h00 pour examiner les offres
- | Une visite est organisée le 15/01/2027 à 10h00
- | Date limite de remise des offres : 15/01/2027 sur la plateforme de l'acheteur, qui ouvre à 8h00
- | Date limite de remise des offres : 15/01/2027. Article 5 : 15 jours
- | Date limite de remise des offres : 15/01/2027, 2 exemplaires
- | Les offres sont remises à la mairie : 09h00 – 12h00 / 14h00 – 16h00
- | Les questions sont posées avant le 08/01/2027 à 12h00. Remise des offres le 15/01/2027.
- | Portes coupe-feu 2 heures ; remise des offres
- | Délai de réponse : 48 heures après réception des offres
- | Le fuseau horaire de référence pour la remise des plis est celui de (GMT+01:00) Paris
- | Remise des échantillons à 10h00 en mairie. Les offres sont électroniques.
- | Après la remise des offres, une assistance téléphonique répond jusqu'à 18h00
- | Le dépôt des offres sera possible dès 8h00
- | Les offres sont remises contre récépissé à la mairie. Horaires d'ouverture : du lundi au jeudi 8h30 à 12h, le vendredi jusqu'à 16h30
- | Les offres doivent prévoir une intervention en moins de 12 heures.
- | Les offres indiquent un délai d'intervention maximum : 8 heures
- | Les candidats indiqueront dans leur offre le prix pour un gardiennage à 12 heures par jour
- | Une astreinte de 24h/24 et 7j/7 est à prévoir dans l'offre
- | La remise des clés aura lieu le 15/01/2027 à 10h00
- | Le retrait des dossiers est possible jusqu'au 15/01/2027 à 17h00
- | Les demandes doivent parvenir au plus tard 6 jours avant la date limite de remise des offres, soit le 09/01/2027 à 12h00
- | Échelle 1:50. Remise des offres : 15/01/2027
""")


# ─── Dans un additif ──────────────────────────────────────────────────────────

ANNONCES = ["L’heure limite de remise des offres", "La date et l’heure limites de réception des plis", "La remise des offres du vendredi 15 janvier 2027",
            "La date limite de remise des offres, le 15/01/2027,", "ADDITIF N°1\nObjet : modification du règlement\n\nLa limite de dépôt des plis"]
CHANGEMENTS = [
    " est avancée de {A} à {B}", " passe de {A} à {B}", " est fixée à {B} au lieu de {A}", " est fixée à {B} (et non {A})", ", initialement fixée à {A}, est portée à {B}",
    " était fixée à {A} ; elle est désormais fixée à {B}", " était fixée à {A}. Elle est désormais fixée à {B}", " : lire {B} au lieu de {A}", " : au lieu de {A}, lire {B}",
    " : au lieu de « {A} », lire « {B} »", " est reportée à {B}", " est modifiée : {B} (anciennement {A})", " est ramenée à {B}, en remplacement de {A}",
    " prévue à {A} est décalée à {B}", " fixée à {A} est remplacée par {B}", " est repoussée jusqu’à {B}", " devient {B}", " est changée : {B} à la place de {A}",
    " est reportée du 15/01/2027 à {A} au 15/01/2027 à {B}", " : {A} devient {B}", " n’est plus fixée à {A} mais à {B}", " est modifiée comme suit : 15/01/2027 à {B}"]


@pytest.mark.parametrize("ancienne,nouvelle,lue", [("16h00", "12h00", "12h00"), ("12 heures", "17 heures 30", "17h30"), ("midi", "9 h 30", "9h30")])
def test_un_additif_change_l_heure_la_nouvelle_se_lit_jamais_l_ancienne(ancienne, nouvelle, lue):
    textes = [annonce + changement.format(A=ancienne, B=nouvelle) + ".\nOuverture des plis à 18h00." for annonce in ANNONCES for changement in CHANGEMENTS]
    lues = {texte: remise.lire(_plie(texte), JOUR) for texte in textes}
    assert {texte: r and r.heure for texte, r in lues.items() if not r or r.heure != lue} == {}


def test_les_autres_facons_d_annoncer_une_heure():
    _toutes_justes("""
12h00 | Au lieu de : « Date et heure limites de réception des offres : vendredi 15 janvier 2027 à 16h00 » / Lire : « Date et heure limites de réception des offres : vendredi 15 janvier 2027 à 12h00 »
12h00 | Question 2 : L'heure limite de remise des offres est-elle maintenue à 16h00 ? Réponse : Non, elle est avancée à 12h00.
17h00 | Suite à un incident sur la plateforme, le dépôt des offres est possible jusqu'à 17h00.
11h00 | La date de remise des offres (15/01/2027) reste inchangée ; seule l'heure change : 11h00.
12h00 | 12h00 : nouvelle heure limite de remise des offres.
16h00 | La date limite de remise des offres reste fixée au 15/01/2027 à 16h00.
12h00 | Les plis sont attendus vendredi 15 janvier, 12 heures (et non 16 heures).
14h00 | La date limite de réception des offres est prorogée de 2 heures, soit jusqu'à 14h00.
17h00 | Report du 08/01/2027 12h00 au 15/01/2027 17h00 de la remise des offres
17h00 | Question 6 : peut-on déposer son offre l'après-midi du 15 janvier ? Réponse : Oui, jusqu'à 17h00.
17h00 | DLRO reportée à 17h00
- | Question 3 : peut-on remettre l'offre à 18h00 ? Réponse : non.
- | Les candidats peuvent poser leurs questions jusqu'au 10/01/2027 à 12h00.
- | La visite obligatoire est avancée à 9h00.
- | La séance d'ouverture des plis est reportée à 15h00.
- | Le dépôt des offres papier se fait à l'accueil, ouvert jusqu'à 17h00.
- | Publié le 10/01/2027 à 15h32. La remise des offres est maintenue.
- | Pose des portes coupe-feu 1 heure au lieu de 2 heures.
- | La visite aura lieu le 15/01/2027 à 10h00 avant la remise des offres.
- | La remise des offres est reportée au 22/01/2027 à 12h00.
- | La date limite de remise des offres est inchangée. La date limite des questions est reportée à 18h00.
- | Les offres sont inchangées. Le bâtiment A est livré à 14h00.
""")


# ─── Le jour, quand l'IA ne l'a pas rendu ─────────────────────────────────────

@pytest.mark.parametrize("texte,jour,heure", [
    ("Date limite de remise des offres : 15/01/2027 à 12h00", JOUR, "12h00"),
    ("Date limite de réception des plis\nVendredi 15 janvier 2027", JOUR, None),
    ("Les offres sont remises sur le profil d'acheteur, au plus tard le 15 janvier 2027 avant 16 h.", JOUR, "16h00"),
    ("Visite le 05/01/2027. Questions jusqu'au 08/01/2027. Remise des offres le 15/01/2027 à 12h00. Ouverture des plis le 18/01/2027.", JOUR, "12h00"),
    ("La remise des offres prévue le 08/01/2027 est reportée au 15/01/2027.", JOUR, None),
    # Sans son année : celle où il tombe ce jour-là de la semaine, à un an près ; sans ce jour, rien ne la dit
    ("Date et heure limites de réception des offres : Vendredi 15 janvier 12h00", JOUR, "12h00"),
    ("Remise des offres le mercredi, 15 janvier à 12h00", date(2025, 1, 15), "12h00"), ("Remise des offres le lundi 15 janvier à 12h00", None, None),
    ("Remise des offres le jeudi 29 février à 12h00", None, None), ("Date limite de remise des offres : 15 janvier à 12h00", None, None),
    # Pas une limite : un arrêté, une loi, la date du règlement au bas de sa page
    ("Les offres sont signées selon l'arrêté du 22 mars 2019. Elles sont remises avant le 15/01/2027 à 12h00.", JOUR, "12h00"),
    ("Les offres respectent la loi n°2005-781 du 13 juillet 2005.", None, None),
    ("Les plis sont remis dans les conditions prévues par la plateforme, qui en accuse réception\n12 décembre 2026", None, None),
    ("Remise des offres le 31/02/2027 à 12h00", None, None),
    # Une période où l'acheteur ne reçoit rien : ni son premier jour, ni son dernier
    ("Aucun pli ne pourra être réceptionné entre le 24/12/2026 et le 03/01/2027 inclus, en raison de la fermeture du site.", None, None),
    ("Le service qui reçoit les offres est fermé du jeudi 24 décembre 2026 au soir jusqu'au lundi 4 janvier 2027 au matin.", None, None),
    ("Aucune offre ne sera reçue le 24/12/2026.", None, None),
    ("Aucun pli n'est reçu entre le 24/12/2026 et le 03/01/2027. Date limite de réception des plis : 15/01/2027 à 12h00.", JOUR, "12h00"),
    # Une période de dépôt : son dernier jour est la limite ; et l'on refuse ce qui vient après elle
    ("Les plis sont déposés entre le 14/12/2026 et le 15/01/2027 à 12h00.", JOUR, "12h00"),
    ("Aucun pli ne sera accepté après le 15/01/2027 à 12h00.", JOUR, "12h00"), ("Aucune offre ne peut être remise au-delà du 15/01/2027.", JOUR, None),
])
def test_le_jour_de_la_remise_se_lit_au_reglement(texte, jour, heure):
    lue = remise.lire(_plie(texte))
    assert (lue and lue.jour, lue and lue.heure) == (jour, heure)


# ─── L'année, quand le règlement ne l'écrit pas ───────────────────────────────

@pytest.mark.parametrize("de_l_ia,texte,connu,attendu", [
    ("2026-01-15", "Remise des offres : vendredi 15 janvier 12h00", None, "2027-01-15"),             # l'année qu'elle a devinée est la mauvaise
    ("2027-01-15", "Remise des offres : vendredi 15 janvier 12h00", None, "2027-01-15"),
    ("2026-01-15", "Page de garde : 15 janvier. Remise des offres : le vendredi 15 janvier, 12h00", None, "2027-01-15"),
    # Près de la date qu'un additif change, même sans le jour de la semaine
    ("2023-07-26", "Remise des offres reportée au vendredi 26 juillet 12h00", "2024-07-23", "2024-07-26"),
    ("2026-01-15", "Remise des offres reportée au 15 janvier", "2024-12-20", "2025-01-15"),
    ("2026-12-28", "Remise des offres avancée au 28 décembre", "2025-01-06", "2024-12-28"),
    ("2026-01-15", "Remise des offres reportée au lundi 15 janvier", "2024-12-20", "2024-01-15"),
    # Rien n'y dit une autre année : la sienne reste
    ("2026-01-15", "Remise des offres : 15 janvier 12h00", None, "2026-01-15"),
    ("2026-01-15", "Remise des offres : lundi 15 janvier 12h00", None, "2026-01-15"),
    ("2026-01-15", "Remise des offres : vendredi 15 janvier 12h00. Avis envoyé le 15/01/2026.", None, "2026-01-15"),
    ("2026-01-15", "Arrêté du vendredi 15 janvier 1999. Remise des offres : 15/01 à 12h00", None, "2026-01-15"),
    ("2026-01-15", "Arrêté du 15 janvier 1999. Remise des offres reportée au 15/01", "2024-12-20", "2026-01-15"),
    ("2026-01-15", "Remise des offres : vendredi 22 janvier 12h00", None, "2026-01-15"), ("2026-01-15", "", None, "2026-01-15")])
def test_le_jour_que_rend_l_ia_prend_l_annee_que_dit_le_texte(de_l_ia, texte, connu, attendu):
    """L'IA ne sait pas quand elle lit : une remise un an trop tôt passe pour close, un an trop tard ne prévient personne."""
    connu = connu and date.fromisoformat(connu)
    assert remise.dans_son_annee(date.fromisoformat(de_l_ia), _plie(texte), connu) == date.fromisoformat(attendu)


@pytest.mark.parametrize("infos,type_,attendu", [
    ({"date_limite_reponse": "2026-02-26", "objet": "École"}, "rc", {"date_limite_reponse": "2027-02-26", "objet": "École"}),
    ({"date_limite_reponse": "26/02/2026"}, "pieces_reunies", {"date_limite_reponse": "2027-02-26"}),
    ({"date_limite_reponse": "26/02/2027"}, "rc", {"date_limite_reponse": "26/02/2027"}),            # rien à changer : écrite comme elle l'était
    ({"date_limite_reponse": "2026-02-26"}, "ccap", {"date_limite_reponse": "2026-02-26"}),          # le règlement seul fixe la remise
    ({"date_limite_reponse": "courant février"}, "rc", {"date_limite_reponse": "courant février"}), ({"objet": "École"}, "rc", {"objet": "École"}), (None, "rc", {})])
def test_les_faits_de_l_analyse_prennent_l_annee_du_reglement(infos, type_, attendu):
    donnes = infos and dict(infos)
    pieces = [_piece("Notice.pdf", "rc", None), _piece("RC.pdf", type_, "Date limite de remise des offres : Vendredi 26 Février, 12h00")]
    assert remise.dater(infos, pieces) == attendu and infos == donnes


# ─── Dans les pièces du dossier ───────────────────────────────────────────────

def _piece(nom, type_, texte):
    return SimpleNamespace(file_name=nom, type=type_, extracted_text=texte)


RC = _piece("RC.pdf", "rc", "Article 4. Date limite de remise des offres : vendredi 15 janvier 2027 à 12h00. Article 5.")
MUET = _piece("RC.pdf", "rc", "Date limite de remise des offres : 15/01/2027.")
CCAP = _piece("CCAP.pdf", "ccap", "Remise des offres : 15/01/2027 à 16h00.")


@pytest.mark.parametrize("pieces,jour,heure,document", [
    ([CCAP, RC], JOUR, "12h00", "RC.pdf"),
    ([MUET, CCAP], JOUR, "16h00", "CCAP.pdf"),
    ([MUET], JOUR, None, "RC.pdf"),
    ([_piece("RC v2.pdf", "rc", RC.extracted_text.replace("12h00", "9h30")), RC], JOUR, "9h30", "RC v2.pdf"),
    ([_piece("Dossier.pdf", "pieces_reunies", RC.extracted_text)], JOUR, "12h00", "Dossier.pdf"),
    ([RC], None, "12h00", "RC.pdf"),
    ([CCAP], None, None, None),                                                                    # sans le jour, le règlement seul le dit
    ([_piece("RC.pdf", "rc", None), _piece("RC.pdf", "rc", "[document volumineux - remise des offres le 15/01/2027]")], JOUR, None, None),
    ([_piece("CCTP.pdf", "cctp", RC.extracted_text), _piece("Avis.pdf", "autre", RC.extracted_text)], JOUR, None, None),
    ([], JOUR, None, None)])
def test_le_reglement_d_abord_puis_le_ccap(pieces, jour, heure, document):
    lue, source = remise.du_dossier(pieces, jour)
    assert (lue and lue.heure, source and source["document"]) == (heure, document)
    if document:
        assert lue.jour == JOUR and source["page"] is None


def test_son_passage_est_celui_du_document():
    """La recherche se fait sans accents : une ligature ou un point de suspension décale les positions."""
    texte = "Préambule… oﬃciel, eﬀet, ﬁn. " * 40 + "Date limite de remise des offres : 15/01/2027, avant 12 h 00. " + "Suite. " * 40
    _, source = remise.du_dossier([_piece("RC.pdf", "rc", texte)], JOUR)
    assert "remise des offres : 15/01/2027, avant 12 h 00. " in source["excerpt"] and len(source["excerpt"]) < 250


@pytest.mark.parametrize("infos,champ", [
    ({"date_limite_reponse": "15/01/2027"}, {"date": "2027-01-15", "heure": "12h00"}),
    ({}, {"date": "2027-01-15", "heure": "12h00"}),                                                 # l'IA n'a pas rendu la date
    ({"date_limite_reponse": "2027-01-22"}, {"date": "2027-01-22", "heure": None}),                 # un autre jour : pas l'heure de celui-là
    ({"date_limite_reponse": "Vendredi 15 janvier"}, {"date": "2027-01-15", "heure": "12h00"})])    # pas un vrai jour : celui du règlement
def test_le_champ_critique_porte_le_jour_de_l_analyse_et_l_heure_du_reglement(infos, champ):
    lu = build_critical_fields(infos, [], [RC])["date_limite_remise"]
    assert lu["value"] == champ
    assert (lu["source"] or {}).get("document") == ("RC.pdf" if champ["heure"] else None)


def test_sans_vrai_jour_nulle_part_les_mots_de_l_analyse_restent():
    lu = build_critical_fields({"date_limite_reponse": "courant mars"}, [], [_piece("RC.pdf", "rc", "Remise des offres : courant mars.")])["date_limite_remise"]
    assert lu["value"] == {"date": "courant mars", "heure": None}


@pytest.mark.parametrize("motif", ["remise des offres 15/01/2027 ", "12h00 ", "de ", "report du ", "15/01/2027 a ", "au lieu de ", "questions ", "\n ", "limite "])
def test_un_texte_hostile_ne_fige_pas_l_application(motif):
    """Cent mille signes répétés : une lecture au temps quadratique durerait des minutes, et l'API n'a qu'un processus."""
    debut = time.perf_counter()
    remise.lire((motif * 100_000)[:100_000], JOUR)
    assert time.perf_counter() - debut < 10


# ── « lundi 16 février 2027 », un mardi ───────────────────────────────────────

LUNDI = "Date et heure limites de réception des offres : Lundi 16 février 2027 à 12h00"


def _contredit(*textes, additif=None):
    pieces = [_piece(f"RC{n}.pdf", "rc", texte) for n, texte in enumerate(textes)] + ([_piece("Additif.pdf", "additif", additif)] if additif else [])
    return remise.jour_contredit(pieces)


def test_un_jour_de_la_semaine_qui_n_est_pas_celui_de_la_date_se_dit():
    dit, jour, source = _contredit(LUNDI)
    assert (dit, jour) == ("lundi", date(2027, 2, 16)) and "Lundi 16 février 2027" in source["excerpt"]
    champ = build_critical_fields({"date_limite_reponse": "2027-02-16"}, None, [_piece("RC.pdf", "rc", LUNDI)])["date_limite_remise"]["value"]
    assert champ == {"date": "2027-02-16", "heure": "12h00", "jour_ecrit": "lundi"}
    reportee = build_critical_fields({"date_limite_reponse": "2027-02-23"}, None, [_piece("RC.pdf", "rc", LUNDI)])["date_limite_remise"]["value"]
    assert reportee["date"] == "2027-02-23" and "jour_ecrit" not in reportee                             # le « lundi » d'une autre date que celle montrée
    juste = build_critical_fields({"date_limite_reponse": "2027-02-16"}, None, [_piece("RC.pdf", "rc", LUNDI.replace("Lundi", "Mardi"))])
    assert juste["date_limite_remise"]["value"] == {"date": "2027-02-16", "heure": "12h00"}


@pytest.mark.parametrize("textes, additif", [
    ([LUNDI.replace("Lundi", "Mardi")], None), ([LUNDI.replace("Lundi ", "")], None), (["Visite le lundi 16 février 2027."], None),
    ([LUNDI + ".\nLes plis sont remis avant le mardi 16 février 2027 à 12h00."], None),                  # écrit deux fois, une fois juste
    ([LUNDI], "La date limite de remise des offres est fixée au mardi 16 février 2027 à 12h00."),
])
def test_rien_a_dire_du_jour_de_la_semaine(textes, additif):
    assert _contredit(*textes, additif=additif) is None


# ── « 15 janvier 2026 », et la visite le 2 décembre 2026 ──────────────────────

AN_D_AVANT = ("Le pli doit être déposé avant le 15 janvier 2026, 12h00.\nIl est obligatoire de faire une visite des lieux. La date de visite prévue est la suivante :\n"
              "Mercredi 2 décembre 2026 à 10h00\nLe contrat est passé selon l'arrêté du 8 septembre 2009.")


def test_une_remise_ecrite_avec_l_annee_d_avant():
    """L'AO se montrait clos depuis un an : la visite prouve l'année, et l'écran le dit. L'heure et la source restent celles du règlement."""
    pieces = [_piece("RC.pdf", "rc", AN_D_AVANT)]
    assert remise.dater({"date_limite_reponse": "2026-01-15"}, pieces)["date_limite_reponse"] == "2027-01-15"
    for lue in ("2027-01-15", None):
        champ = build_critical_fields(remise.dater({"date_limite_reponse": lue or "2026-01-15"}, pieces), None, pieces)["date_limite_remise"]
        assert champ["value"] == {"date": "2027-01-15", "heure": "12h00", "annee_ecrite": {"annee": 2026, "preuve": "la visite y est prévue le 2 décembre 2026"}}
        assert "15 janvier 2026" in champ["source"]["excerpt"]


def test_la_bonne_annee_ecrite_ailleurs_suffit():
    texte = "Le pli doit être déposé avant le 15 janvier 2026, 12h00.\n" + "Article.\n" * 40 + "Les offres sont remises au plus tard le 15 janvier 2027 à 12h00."
    assert remise.annee_contredite([_piece("RC.pdf", "rc", texte)])[:3] == (date(2026, 1, 15), date(2027, 1, 15), "il écrit aussi le 15 janvier 2027")
    questions = "Le pli doit être déposé avant le 15 janvier 2026, 12h00.\nLes questions sont posées au plus tard le 5 janvier 2027."
    assert remise.annee_contredite([_piece("RC.pdf", "rc", questions)]).preuve == "les questions s'y posent jusqu'au 5 janvier 2027"


@pytest.mark.parametrize("texte", [
    AN_D_AVANT.replace("15 janvier 2026", "15 janvier 2027"), AN_D_AVANT.replace("2 décembre 2026", "2 décembre 2025"),
    AN_D_AVANT.replace("2 décembre 2026", "2 juin 2026"),                                                 # une visite trop loin : un second tour
    AN_D_AVANT + "\nUne première visite a lieu le 5 janvier 2026.",                                      # une autre précède la remise écrite
    AN_D_AVANT.replace("visite", "réunion"), "Le pli doit être déposé avant le 15 janvier 2026, 12h00. Les travaux commencent le 2 décembre 2026.",
    AN_D_AVANT.replace("15 janvier 2026", "29 février 2028"), ""])
def test_sans_preuve_la_date_ecrite_reste(texte):
    pieces = [_piece("RC.pdf", "rc", texte)]
    assert remise.annee_contredite(pieces) is None and remise.dater({"date_limite_reponse": "2026-01-15"}, pieces)["date_limite_reponse"] == "2026-01-15"


def test_l_acheteur_confirme_l_annee():
    from services import points_eclaircir as pe
    [question] = pe.normaliser(pe.du_texte([_piece("RC.pdf", "rc", AN_D_AVANT)]))
    assert question["question"].startswith("Le règlement fixe la remise des offres au 15 janvier 2026") and question["question"].endswith("est le 15 janvier 2027 ?")
    assert "2 décembre 2026" in question["question"] and question["source_document"] == "RC.pdf"


@pytest.mark.parametrize("dit, sur", [("lundi", 15), ("samedi", 13), ("mercredi", 16), ("vendredi", 16)])
def test_des_deux_jours_le_plus_tot(dit, sur):
    assert remise.le_plus_sur(date(2027, 2, 16), dit) == date(2027, 2, sur)


def test_la_question_a_l_acheteur_est_prete():
    from services import points_eclaircir as pe
    [question] = pe.normaliser(pe.du_texte([_piece("RC.pdf", "rc", LUNDI)]))
    assert question["question"] == ("Le règlement fixe la remise des offres au « lundi 16 février 2027 », alors que le 16 février 2027 est un mardi : "
                                    "pourriez-vous confirmer la date limite de remise des offres ?")
    assert question["pourquoi"].endswith("visez le lundi 15 février 2027.")
    du_modele = [{"question": "Pourriez-vous confirmer le jour de la remise des offres, un mardi ou un lundi ?", "pourquoi": "", "extrait": "x"},
                 {"question": "Quel est le délai de livraison ?", "pourquoi": "", "extrait": "y"}]
    assert [p["question"] for p in pe.precedes(du_modele, [question])] == [question["question"], "Quel est le délai de livraison ?"]


@pytest.mark.parametrize("numero", ["06.11.14.18.78", "06-11-14-18-79", "02.98.14.02.27", "02.98.06.11.27"])
def test_un_numero_de_telephone_n_est_pas_une_date(numero):
    assert [m[0] for m in remise._JOUR.finditer(f"renseignements au {numero}, offres avant le 14.02.27")] == ["14.02.27"]


@pytest.mark.parametrize("texte, mal", [
    ("Date limite de remise des offres : 15/01/2026 à 12h00", True),            # l'année d'avant, recopiée
    ("Date limite de remise des offres : 15/01/2027 à 12h00", False),
    ("Date limite de remise des offres : 18/01/2026 à 12h00", False),           # un autre jour : à lire, pas à corriger
    ("Date limite de remise des offres reportée du 15/01/2026 au 22/01/2026", False),
    ("Visite du site le 15/01/2026", False),
])
def test_une_date_de_remise_ecrite_avec_l_annee_d_avant(texte, mal):
    assert remise.mal_datee(texte, JOUR) is mal
    assert remise.mal_datee(texte, None) is False
