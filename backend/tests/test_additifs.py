"""Les additifs et les réponses de l'acheteur, publiés pendant la consultation.

Ils tombaient dans « Autre pièce », que l'analyse ne lit pas : une remise reportée, un critère changé, une prescription corrigée par un
additif n'existaient pas pour Synorix. Ils ont leur type, sont lus après les autres pièces, et ce qu'ils changent l'emporte : la preuve est
le passage de l'additif qui le dit. Quand un additif s'ajoute à un dossier déjà analysé, lui seul est lu."""
import importlib.util
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from models.audit_log import AuditLog
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.notification import Notification
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from routers import analysis
from routers.projects import _detect_doc_type
from services import additifs, points_eclaircir
from services.additifs import corriger, dans_l_ordre, entete, lire_entete
from services.ai import dce_analyzer
from services.ai.dce_analyzer import DCEAnalyzer
from services.ai.dtu_autorises import _pieces_sources
from services.ai.memoire_dossier import texte_du_dossier
from services.ancres_projet import trouver_piece
from services.critical_fields import build_critical_fields
from services.exigences import deja_dites
from services.document_tagger import assign_document_lots
from services.dpgf_ouvrages import porte_des_prix
from services.pages_memoire import Pages
from services.pieces_lues import envoyable
from services.tresorerie import build_tresorerie
from tests import test_couts_ia_c03_client_simule as client_du_sdk
from tests.test_b2_passes_dpgf import _xlsx
from tests.test_dossier_modifie import (  # noqa: F401 — l'appel d'offres à deux lots et l'analyse sans IA de sa première partie
    _IA, AO, CAHIER, REGLEMENT, REGLEMENT_CORRIGE, _analyser, _changements, _exigences, _lire, _piece, _remplacer, _tout_confirmer, ao, ia,
)
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — une vraie base, clés étrangères contrôlées

SERVEUR = Path(__file__).resolve().parents[1]
JOUR = datetime(2027, 2, 1, 9)


# ─── Reconnus à leur nom ──────────────────────────────────────────────────────

NOMS = """Additif n°1.pdf|Additif_1.pdf|ADDITIF RC.pdf|Additif au règlement de la consultation.pdf|Additif au CCTP lot 3.pdf|RC - additif 1.pdf
Addendum 1.pdf|Erratum.pdf|Errata CCTP lot 03.pdf|Rectificatif n°1.pdf|Avis rectificatif.pdf|25-138373 Avis rectificatif BOAMP.pdf
Rectificatif au RC.pdf|Modificatif n°2.pdf|Note modificative n°1.pdf|Avis modificatif.docx|DCE rectificatif.pdf|2829 - Additif 2.docx
Questions-réponses.pdf|Questions–réponses n°2.pdf|Questions_reponses_candidats.xlsx|Q-R.pdf|Q&R lot 5.pdf|QR n°3.pdf|QR2.pdf|FAQ.pdf
Réponses aux questions.pdf|Réponse aux questions des candidats.pdf|Réponse à la question n°3.pdf|Réponses aux candidats.pdf
Questions des candidats et réponses.pdf|Questions des candidats.pdf|Registre des questions réponses.pdf
Information aux candidats.pdf|Message aux candidats n°2.pdf|Note aux entreprises.pdf|Courrier aux candidats.pdf
Lettre à l’attention des candidats.pdf|Avis à tous les candidats.pdf|Note d'information aux soumissionnaires.pdf
Informations complémentaires.pdf|Renseignements complémentaires 1.pdf|Précisions complémentaires.pdf|Complément d'information.pdf
Complément au DCE.pdf|Report de la date limite.pdf|Report DLRO.pdf|Prolongation du délai de remise.pdf|Avis de report.pdf
Nouvelle date de remise des offres.pdf|Modification de la date limite.pdf|Modifications du DCE.pdf|Modif DCE 1.pdf|Mise à jour dates.pdf
Additif n°1 - visite de site.pdf|Réponses questions - visite obligatoire.pdf|Report de la visite sur site.pdf
Additif n°2 - plan de masse.pdf|Modification du règlement.pdf|Courrier de report.pdf|Lettre de prolongation.docx|Précisions suite aux questions.pdf
Precisions DCE.pdf|Message PLACE.pdf|Message de l'acheteur n°2.pdf""".replace("\n", "|").split("|")
AUTRES = {
    # Une pièce refaite est cette pièce, pas un additif
    "RC rectificatif.pdf": "rc", "RC modifié.pdf": "rc", "CCTP lot 3 rectificatif.pdf": "cctp", "CCAP modificatif.pdf": "ccap",
    "CCTP MAJ 12-12.pdf": "cctp", "MAJ CCTP lot 3.pdf": "cctp", "Plan modificatif niveau 1.pdf": "plan", "Planning modificatif.pdf": "planning",
    "Modification façade lot 3.pdf": "plan", "Additif plan façade.dwg": "plan", "Notice de sécurité additif.pdf": "notice",
    "Additif DAT amiante.pdf": "diagnostic", "Rapport complémentaire G2 PRO.pdf": "diagnostic",
    # Un formulaire ou un tableau de prix corrigé reste à remplir
    "Additif 1 - DPGF lot 2.xlsx": "dpgf_template", "DPGF rectificatif.xlsx": "dpgf_template", "AE rectificatif.pdf": "acte_engagement_template",
    "Acte d'engagement - additif.docx": "acte_engagement_template", "Attestation de visite.pdf": "attestation_visite_template",
    "Cadre de réponse.docx": "cadre_reponse", "Lettre de candidature.docx": "dc1_template", "Additif n°1.xlsx": "autre",
    # Des mots voisins
    "Permis de construire modificatif.pdf": "information", "PC modificatif.pdf": "autre", "Arrêté de permis modificatif.pdf": "autre",
    "Mémoire en réponse.docx": "autre", "Réponse technique.docx": "autre", "Réponse entreprise.pdf": "autre", "QR code accès.pdf": "autre",
    "Report de charges fondations.pdf": "autre", "Avis d'appel public à la concurrence.pdf": "avis", "Avis.pdf": "avis",
    "Note de calcul.pdf": "information", "Fiche de renseignements.pdf": "autre", "Délai global.pdf": "autre", "Liste des entreprises.pdf": "autre",
    "CCTP lot 12 - Informations.pdf": "cctp", "Règlement de la consultation.pdf": "rc", "Précisions techniques.pdf": "autre",
    "Plan de la place.pdf": "plan", "Courrier entreprise.pdf": "autre",
}


def test_un_additif_se_reconnait_a_son_nom():
    assert {nom: _detect_doc_type(nom, "autre") for nom in NOMS} == dict.fromkeys(NOMS, "additif")


def test_une_piece_corrigee_garde_son_type():
    assert {nom: _detect_doc_type(nom, "autre") for nom in AUTRES} == AUTRES


@pytest.mark.parametrize("nom,lots", [
    ("Additif n°1.pdf", ["all"]), ("Additif au CCTP lot 3.pdf", ["3"]), ("Additif n°2 - plan de masse.pdf", ["all"])])
def test_ses_lots_se_lisent_dans_son_nom(nom, lots):
    assert assign_document_lots(nom, "additif") == lots, "commun sans lot cité, jamais « pour information » : elle n'est pas lue"


# ─── Du plus ancien au plus récent, sous un en-tête qui dit ce qu'ils sont ────

def _doc(nom, jours=0, type_="additif", texte="…", **plus):
    return SimpleNamespace(**{"id": nom, "file_name": nom, "type": type_, "uploaded_at": JOUR + timedelta(days=jours), "extracted_text": texte,
                              "related_lots": ["all"], "is_user_completed": False} | plus)


@pytest.mark.parametrize("deposees,ordre", [
    ([("Additif n°2.pdf", 0), ("Additif n°10.pdf", 0), ("Additif n°1.pdf", 0)], ["Additif n°1.pdf", "Additif n°2.pdf", "Additif n°10.pdf"]),
    ([("Additif n°2.pdf", 0), ("Additif n°1.pdf", 1)], ["Additif n°2.pdf", "Additif n°1.pdf"]),
    ([("Additif 1 du 12-12-2026.pdf", 0), ("Additif 2 du 03-12-2026.pdf", 0)], ["Additif 1 du 12-12-2026.pdf", "Additif 2 du 03-12-2026.pdf"]),
    ([("Additif lot 12.pdf", 0), ("Additif 1 lot 3.pdf", 0)], ["Additif lot 12.pdf", "Additif 1 lot 3.pdf"]),
    ([("Avis du 14-01-2027.pdf", 0), ("Avis du 05-02-2027.pdf", 0)], ["Avis du 14-01-2027.pdf", "Avis du 05-02-2027.pdf"]),
])
def test_le_dernier_publie_passe_apres(deposees, ordre):
    """Déposés ensemble, leur numéro les range, puis leur date ; sinon le jour du dépôt. Le reste du dossier n'en est pas."""
    pieces = [_doc(nom, jours) for nom, jours in deposees] + [_doc("RC.pdf", 3, "rc")]
    assert [p.file_name for p in dans_l_ordre(pieces)] == ordre


@pytest.mark.parametrize("pieces,plus_recentes", [
    ([], set()), ([("RC.pdf", 0, "rc"), ("CCAP.pdf", -5, "ccap")], set()), ([("RC.pdf", 1, "rc")], {"rc"}),
    ([("RC.pdf", 1, "rc"), ("CCAP.pdf", 2, "ccap"), ("CCTP.pdf", 2, "cctp")], {"rc", "ccap"})])
def test_l_en_tete_dit_ce_qui_est_plus_recent_que_l_additif(pieces, plus_recentes):
    ligne = entete(_doc("Additif — n°1 (RC).pdf"), [_doc(*p) for p in pieces])
    assert ligne.count("\n") == 1 and lire_entete(ligne + "Le texte.") == ("Additif — n°1 (RC).pdf", frozenset(plus_recentes))


def test_un_autre_texte_n_est_pas_un_additif():
    assert [lire_entete(t) for t in ("", "=== RC — RC.pdf ===\n…", "Additif de l'acheteur")] == [None] * 3


# ─── Ce qu'un additif change l'emporte, s'il est écrit ────────────────────────

DOSSIER = {
    "objet": "Groupe scolaire", "date_limite_reponse": "12/03/2027", "date_limite_questions": "01/03/2027", "duree_marche": "14 mois dont 1 de préparation",
    "visite_site": {"obligatoire": False, "date": "2027-02-12", "details": "Visite possible le 12/02/2027"}, "validite_offres_jours": 120,
    "variantes_autorisees": False, "penalites_retard": "1/1 000 du montant HT par jour, plafonnées à 10 %", "retenue_garantie_pct": 5,
    "conditions_paiement": {"delai_jours": 30, "avance_pct": 5, "acomptes": "mensuel"}, "lieu_execution": {"adresse": "Reims"}}
GRILLE = [{"nom": "Prix", "poids": 60}, {"nom": "Valeur technique", "poids": 40}]
MOITIE = [{"nom": "Prix", "poids": 50}, {"nom": "Valeur technique", "poids": 50}]
REMISE, HEURE = "date_limite_reponse", "heure_limite_reponse"


def _lecture(texte, grille=None, pieces=(), nom="Additif n°1.pdf", jours=0, **faits):
    additif = _doc(nom, jours)
    return {"texte": entete(additif, [additif, *pieces]) + texte, "infos_marche": faits, "criteres_jugement": grille}


def _change(*lectures, infos=None, grille=GRILLE):
    """Ce qui a changé des faits et de la grille, sans les traces."""
    avant = DOSSIER if infos is None else infos
    apres, criteres = corriger(avant, grille, lectures, DOCS)
    traces = apres.pop("additifs", {})
    return {k: v for k, v in apres.items() if avant.get(k) != v} | ({"criteres": criteres} if criteres != grille else {}), traces


@pytest.mark.parametrize("texte,propose,attendu", [
    # La remise : la nouvelle date, jamais celle qu'elle remplace, ni celle d'une visite ou d'une question
    ("Remise des offres : Au lieu du 12/03/2027 à 10h00. Lire 19/03/2027 à 11h30 au plus tard.", {REMISE: "2027-03-19"},
     {REMISE: "2027-03-19", HEURE: "11h30"}),
    ("La date limite de remise des offres, fixée au 12 mars 2027 à 12h00, est reportée au vendredi 19 mars 2027.", {REMISE: "19/03/2027"},
     {REMISE: "2027-03-19"}),
    ("Nouvelle échéance : 19.03.27 à 12h00\n\nQuestion n°1 : la visite est-elle obligatoire ?", {REMISE: "2027-03-19"}, {REMISE: "2027-03-19"}),
    ("Au 19/03/2027 à 11h30 : nouvelle limite de remise des offres.", {REMISE: "2027-03-19"}, {REMISE: "2027-03-19", HEURE: "11h30"}),
    ("La date limite de remise des offres reste fixée au 12 mars 2027.", {REMISE: "2027-03-12"}, {}),
    ("La remise des offres est reportée.", {REMISE: "2027-03-19"}, {}),
    # Écrite sans son année, que l'IA devine
    ("La remise des offres est reportée au vendredi 19 mars à 11h30.", {REMISE: "2025-03-19"}, {REMISE: "2027-03-19", HEURE: "11h30"}),
    ("La remise des offres est reportée au 19 mars.", {REMISE: "2025-03-19"}, {REMISE: "2027-03-19"}),
    ("La remise des offres est maintenue au 12 mars.", {REMISE: "2025-03-12"}, {}),
    ("La remise des offres prévue le 05/03/2027 à 12h00 est reportée au 12/03/2027.", {REMISE: "2027-03-05"}, {}),
    ("Remise des offres : lire 12/03/2027 au lieu du 05/03/2027.", {REMISE: "2027-03-05"}, {}),
    ("La visite obligatoire est reportée au 22/02/2027.", {REMISE: "2027-02-22"}, {}),
    ("L'ouverture des plis est reportée au 19/03/2027 à 14h00.", {REMISE: "2027-03-19"}, {}),
    ("Question 1 : la remise des offres peut-elle être reportée au 19/03/2027 ?\nRéponse : non.", {REMISE: "2027-03-19"}, {}),
    ("Les demandes de renseignements sont reçues jusqu'au 08/03/2027.", {"date_limite_questions": "2027-03-08"}, {"date_limite_questions": "2027-03-08"}),
    # Son heure seule, le même jour, que l'IA ne rend pas
    ("L'heure limite de remise des offres du 12/03/2027 est avancée de 12h00 à 9h30.", {REMISE: "2027-03-12"}, {HEURE: "9h30"}),
    ("L'heure limite de dépôt des plis est reportée à 17h00.", {}, {HEURE: "17h00"}),
    ("La remise des offres reste fixée au 12/03/2027 à 12h00. Visite possible à 9h00.", {REMISE: "2027-03-12"}, {}),
    ("La séance d'ouverture des plis est avancée à 9h00.", {}, {}),
    # La visite
    ("La visite du site est reportée au 22/02/2027 à 9h.", {"visite_site": {"obligatoire": False, "date": "2027-02-22", "details": "Le 22/02/2027 à 9h"}},
     {"visite_site": {"obligatoire": False, "date": "2027-02-22", "details": "Le 22/02/2027 à 9h"}}),
    ("La visite du site est reportée au lundi 22 février.", {"visite_site": {"date": "2025-02-22", "details": "Le lundi 22 février"}},
     {"visite_site": {"obligatoire": False, "date": "2027-02-22", "details": "Le lundi 22 février"}}),
    ("Question 4 : La visite est-elle obligatoire ?\nRéponse : Oui.", {"visite_site": {"obligatoire": True, "date": None, "details": None}},
     {"visite_site": DOSSIER["visite_site"] | {"obligatoire": True}}),
    ("La visite du site n'est pas obligatoire.", {"visite_site": {"obligatoire": False}}, {}),
    # Les délais, les pénalités, l'avance
    ("Le délai d'exécution est porté de 14 à 16 mois, période de préparation comprise.", {"duree_marche": "16 mois (au lieu de 14 mois)"},
     {"duree_marche": "16 mois (au lieu de 14 mois)"}),
    ("La période de préparation est portée à 2 mois.", {"duree_marche": "2 mois de préparation"}, {}),
    ("Les pénalités de retard passent à 1/3 000 par jour calendaire.", {"penalites_retard": "1/3000 par jour calendaire"},
     {"penalites_retard": "1/3000 par jour calendaire"}),
    ("Pénalité : 150 euros par jour de retard.", {"penalites_retard": "150 € par jour"}, {"penalites_retard": "150 € par jour"}),
    ("Les pénalités de retard sont plafonnées à 15 % du marché.", {"penalites_retard": "plafonnées à 15 %"}, {}),
    ("Les pénalités de retard passent à 1/3 000 par jour.", {"penalites_retard": "1/3000 par jour, 200 € au moins"}, {}),
    ("La retenue de garantie reste de 5 %.", {"retenue_garantie_pct": 5}, {}),
    ("L'avance est portée à 10 %. La retenue de garantie est ramenée à 3 %.", {"conditions_paiement": {"avance_pct": 10, "delai_jours": 60},
                                                                              "retenue_garantie_pct": 3},
     {"conditions_paiement": {"delai_jours": 30, "avance_pct": 10, "acomptes": "mensuel"}, "retenue_garantie_pct": 3}),
    ("Durée de validité des offres : 6 mois.", {"validite_offres_jours": 180}, {"validite_offres_jours": 180}),
    ("Durée de validité des offres : 4 mois.", {"validite_offres_jours": 120}, {}),
    # Les variantes
    ("Les variantes sont finalement autorisées.", {"variantes_autorisees": True}, {"variantes_autorisees": True}),
    ("Les variantes ne sont toujours pas autorisées.", {"variantes_autorisees": True}, {}),
    ("Les variantes sont-elles autorisées ? Voir le règlement.", {"variantes_autorisees": True}, {}),
    # Ce que le dossier disait déjà ne se remplace pas ; ce qu'il taisait se complète ; le lieu se contrôle sur le RC et le CCAP
    ("Maîtrise d'œuvre : Atelier Nord.", {"objet": "Autre objet", "maitre_oeuvre": "Atelier Nord", "lieu_execution": {"adresse": "Lille"}, "lots": []},
     {"maitre_oeuvre": "Atelier Nord"}),
])
def test_un_fait_change_quand_l_additif_l_ecrit(texte, propose, attendu):
    change, traces = _change(_lecture(texte, **propose))
    assert change == attendu and {fait.partition(".")[0] for fait in traces} <= change.keys(), "rien n'est dit changé qui ne l'est pas"
    sources = [t["source"] for t in traces.values()]
    assert {s["document"] for s in sources} <= {"Additif n°1.pdf"} and all(s["excerpt"] in " ".join(texte.split()) for s in sources)


@pytest.mark.parametrize("texte,grille,nouvelle", [
    ("Critères de jugement des offres : prix 50 %, valeur technique 50 %.", MOITIE, True),
    ("Critères de jugement : le prix passe à 50 %.", MOITIE[:1], False),
    ("Critères de jugement : prix 50 %, valeur technique 50 %, délai 10 %.", [*MOITIE, {"nom": "Délai", "poids": 10}], False),
    ("Critères de jugement : la pondération est modifiée.", MOITIE, False),
    ("Rappel des critères : prix 60 %, valeur technique 40 %.", [{"nom": "Prix des prestations", "poids": 60}, {"nom": "Valeur technique de l'offre", "poids": 40}], False),
])
def test_une_grille_change_entiere_ou_pas_du_tout(texte, grille, nouvelle):
    change, traces = _change(_lecture(texte, grille))
    assert change == ({"criteres": grille} if nouvelle else {})
    assert (traces.get("criteres_jugement") or {}).get("avant") == (GRILLE if nouvelle else None)


def test_le_dernier_additif_l_emporte_et_garde_la_trace_de_ce_qu_il_change():
    deux = [_lecture("Remise des offres reportée au 19/03/2027.", nom="Additif n°1.pdf", date_limite_reponse="2027-03-19"),
            _lecture("Remise des offres reportée au 26/03/2027.", nom="Additif n°2.pdf", date_limite_reponse="2027-03-26")]
    change, traces = _change(*deux)
    assert change == {REMISE: "2027-03-26"}
    assert traces == {REMISE: {"source": {"document": "Additif n°2.pdf", "page": None, "excerpt": "Remise des offres reportée au 26/03/2027."},
                               "avant": "12/03/2027"}}
    # Le second additif lu seul, plus tard : les faits rangés portent déjà la trace du premier
    premiers, grille = corriger(DOSSIER, GRILLE, deux[:1])
    assert corriger(premiers, grille, deux[1:]) == corriger(DOSSIER, GRILLE, deux)


def test_un_additif_qui_revient_au_dossier_ne_laisse_rien_de_change():
    """Reportée au 19, puis ramenée au 12 : c'est la date du règlement, et l'écran n'a plus rien à dire."""
    faits = {REMISE: "2027-03-19", "penalites_retard": "1/500 par jour", "variantes_autorisees": True}
    premier = _lecture("Remise des offres reportée au 19/03/2027. Pénalités : 1/500 par jour. Les variantes sont autorisées. "
                       "Critères de jugement : prix 50 %, valeur technique 50 %.", MOITIE, **faits)
    assert set(_change(premier)[1]) == {*faits, "criteres_jugement"}
    retour = _lecture("Remise des offres ramenée au 12/03/2027. Pénalités : 1/1 000 par jour. Les variantes ne sont plus autorisées. "
                      "Critères de jugement : prix 60 %, valeur technique 40 %.", GRILLE, nom="Additif n°2.pdf",
                      **{REMISE: "2027-03-12", "penalites_retard": "1/1000 par jour", "variantes_autorisees": False})
    assert _change(premier, retour) == ({}, {})


DATE, AVANCE = "La remise des offres est reportée au 19/03/2027.", "L'heure limite de remise des offres est avancée à 9h30."
RETOUR = "L'heure limite de remise des offres est ramenée à 12h00."


@pytest.mark.parametrize("textes,change,sources", [
    ((DATE, AVANCE), {REMISE: "2027-03-19", HEURE: "9h30"}, {REMISE: "1.pdf", HEURE: "2.pdf"}),
    ((AVANCE, DATE), {REMISE: "2027-03-19", HEURE: "9h30"}, {REMISE: "2.pdf", HEURE: "1.pdf"}),
    ((AVANCE, "La remise des offres est reportée au 19/03/2027 à 9h30."), {REMISE: "2027-03-19", HEURE: "9h30"}, {REMISE: "2.pdf", HEURE: "2.pdf"}),
    ((AVANCE, "La remise des offres est reportée au 19/03/2027 à 12h00."), {REMISE: "2027-03-19"}, {REMISE: "2.pdf"}),
    ((AVANCE, RETOUR), {}, {})])
def test_le_jour_et_l_heure_se_suivent_d_un_additif_a_l_autre(textes, change, sources):
    """Un report qui ne dit pas d'heure garde la dernière ; un additif qui la redit en devient la source."""
    lectures = [_lecture(t, nom=f"{n}.pdf", **{REMISE: "2027-03-19"} if "19/03" in t else {}) for n, t in enumerate(textes, start=1)]
    apres, traces = _change(*lectures)
    assert (apres, {fait: t["source"]["document"] for fait, t in traces.items()}) == (change, sources)
    assert {fait: t["avant"] for fait, t in traces.items()} == {f: {REMISE: "12/03/2027", HEURE: "12h00"}[f] for f in sources}


def test_un_reglement_plus_recent_que_l_additif_garde_ses_faits():
    """L'acheteur a publié ensuite un règlement à jour : l'additif d'avant ne le corrige plus. Son CCAP, lui, n'a pas bougé."""
    texte = "Remise des offres : le 19/03/2027. Le délai d'exécution est porté à 16 mois. Critères : prix 50 %, valeur technique 50 %."
    faits = {REMISE: "2027-03-19", "duree_marche": "16 mois"}
    assert _change(_lecture(texte, MOITIE, [_doc("RC.pdf", 1, "rc")], **faits))[0] == {"duree_marche": "16 mois"}
    assert _change(_lecture(texte, MOITIE, [_doc("CCAP.pdf", 1, "ccap")], **faits))[0] == {REMISE: "2027-03-19", "criteres": MOITIE}
    # Ce que ce règlement ne dit pas, l'additif le dit encore
    assert _change(_lecture(texte, MOITIE, [_doc("RC.pdf", 1, "rc")], **faits), infos={}, grille=[])[0] == faits | {"criteres": MOITIE}
    assert _change(_lecture(AVANCE, None, [_doc("RC.pdf", 1, "rc")])) == ({}, {})


@pytest.mark.parametrize("infos,propose", [(None, None), ({}, []), ({"visite_site": "non"}, {"visite_site": ["?"], "conditions_paiement": 3, REMISE: 20270319})])
def test_une_reponse_de_l_ia_mal_formee_ne_casse_rien(infos, propose):
    lecture = {"texte": entete(_doc("Additif.pdf"), []) + "Remise le 19/03/2027", "infos_marche": propose, "criteres_jugement": "prix"}
    assert corriger(infos, None, [lecture]) == ({} if not infos else infos, [])


# ─── L'analyse lit les additifs, et eux seuls quand rien d'autre n'a changé ──

ADDITIF = """ADDITIF n°1 au dossier de consultation
La date limite de remise des offres est reportée. Elle est fixée au plus tard le 19/03/2027 à 11h30.
Critères de jugement des offres : prix 50 %, valeur technique 50 %.
Article 9 : Joindre un planning détaillé.
Article 12 : Poser les ouvrages en béton bas carbone."""
SECOND = "ADDITIF n°2\nRemise des offres au plus tard le 26/03/2027 à 11h30.\nArticle 14 : Joindre une note sur les déchets."
LUE, DU_LOT = "passe1-admin-tranche1/1", "passe2-lot1-commun-tranche1/1"


class _Lecteur(DCEAnalyzer):
    """Le vrai découpage et la vraie fusion des tranches ; seule la réponse du modèle est simulée."""
    def __init__(self):
        pass

    def _sync_call(self, texte, systeme, passe="", *_a, **_k):
        lu = _IA._run_pass_chunked(self, texte, systeme, passe)
        return lu | {"criteres_jugement": [{"nom": n.capitalize(), "poids": int(p)} for n, p in re.findall(r"(prix|valeur technique) (\d+) %", texte)]}


@pytest.fixture
def dossier(ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(analysis, "DCEAnalyzer", _Lecteur)
    return ao


def _publier(db, nom="Additif n°1.pdf", texte=ADDITIF, lots=("all",), **plus):
    db.add(_piece(nom, texte, "additif", lots, **plus))
    db.commit()


def _etat(client, lot="lot1") -> tuple:
    """La remise, la grille, et les articles du dossier avec leur état."""
    projet = _lire(client)
    return (projet["echeance"], [c["poids"] for c in projet["criteres_jugement"]],
            {article.strip(" :"): e["status"] for article, e in _exigences(client, lot).items()})


def test_l_analyse_lit_les_pieces_puis_les_additifs_du_plus_ancien_au_plus_recent():
    pieces = [_doc("Additif n°2.pdf", texte="Deux."), _doc("Additif n°1.pdf", texte="Un."), _doc("RC.pdf", type_="rc", texte="Règlement.")]
    assert re.findall(r"^(\w+)\.$", analysis._build_pass1_text(pieces)[0], re.MULTILINE) == ["Règlement", "Un", "Deux"]


def test_un_additif_depose_avec_le_dossier_le_corrige(client, dossier):
    _publier(dossier)
    assert _analyser(client, "lot1") == [f"passe1-admin-tranche{n}/2" for n in (1, 2)] + ["passe2-lot1-commun-tranche1/1", "passe2-lot1"]
    remise, grille, articles = _etat(client)
    assert (remise, grille) == ({"date": "2027-03-19", "heure": "11h30"}, [50, 50])
    assert set(articles) == {"Article 5", "Article 6", "Article 7", "Article 9", "Article 1", "Article 2"}, "« Article 12 » coupé à neuf signes"
    assert _changements(client) == {}
    champ = client.get(f"/api/projects/{AO}/critical-fields?lot=lot1").json()["fields"]["date_limite_remise"]
    assert champ["source"]["document"] == "Additif n°1.pdf" and "19/03/2027 à 11h30" in champ["source"]["excerpt"]


def test_une_reponse_de_l_acheteur_ne_se_compte_pas_deux_fois(client, dossier, monkeypatch):
    """Les deux passes lisent ses réponses, et chacune les dit à sa façon. La date de remise qu'il recopie avec l'année d'avant n'engage personne."""
    reponses = ("RÉPONSES AUX QUESTIONS\nDate limite de remise des offres : 12/03/2026 à 12h00\n1 Réponse : Chiffrage à l'unité.\n2 Réponse : Le piège est en inox, avec sa grille.\n"
                "3 Réponse : 4 points de fixation par garde-corps.\n4 Réponse : 6 points de fixation par garde-corps.")
    dites = {1: ["Chiffrer l'article 17MA0605 (piège à eau) à l'unité.", "Prévoir 4 points de fixation par garde-corps."],
             2: ["Chiffrer le piège à eau (art. 17MA0605) à l'unité.", "Le piège à eau (art. 17MA0605) est en inox, avec sa grille.",
                 "Respecter la date limite de remise des offres : 12/03/2026 à 12h00.", "Prévoir 6 points de fixation par garde-corps."]}

    class Lecteur(_Lecteur):
        def _sync_call(self, texte, systeme, passe="", *_a, **_k):
            if "RÉPONSES AUX QUESTIONS" not in texte:
                return super()._sync_call(texte, systeme, passe)
            rang = 1 if passe.startswith("passe1") else 2
            extraits = ["Chiffrage à l'unité.", "Le piège est en inox, avec sa grille.", "Date limite de remise des offres : 12/03/2026",
                        f"{2 * rang + 2} points de fixation par garde-corps."]
            return {"requirements": [{"exigence": e, "source_excerpt": extrait, "priority": "obligatoire", "category": "technique",
                                      "source_document": ["Questions-réponses", "autre"][rang - 1]}
                                     for e, extrait in zip(dites[rang], extraits[::3] if rang == 1 else extraits)], "infos_marche": {}}

    monkeypatch.setattr(analysis, "DCEAnalyzer", Lecteur)
    _publier(dossier, "Réponses.pdf", reponses)
    _analyser(client, "lot1")
    lues = [e["exigence_text"] for e in client.get(f"/api/projects/{AO}/compliance?lot=lot1").json() if e["source_document"] == "Réponses.pdf"]
    assert lues == dites[1] + [dites[2][1], dites[2][3]]
    assert _lire(client)["echeance"]["date"] == "2027-03-12"


def test_le_passage_d_un_changement_se_lit_sans_mot_coupe(client, dossier):
    projet = dossier.get(Project, AO)
    texte = ("Le pouvoir adjudicateur informe les candidats d'une modification du calendrier de la présente consultation. La date limite de "
             "remise des offres est reportée au 19/03/2027 à 11h30. Les candidats ayant déjà transmis leur pli peuvent le remplacer jusque-là.")
    projet.infos_marche = _corrige(texte, date_limite_reponse="2027-03-19")[0]
    dossier.commit()
    source = _lire(client)["infos_marche"]["additifs"][REMISE]["source"]
    assert source["excerpt"] == "La date limite de remise des offres est reportée au 19/03/2027 à 11h30."
    dossier.expire_all()
    rangee = dossier.get(Project, AO).infos_marche["additifs"][REMISE]["source"]
    assert rangee == {"document": "Additif n°1.pdf", "page": None, "excerpt": source["excerpt_exact"]} and source["excerpt_exact"] in texte


def test_ajoute_apres_l_analyse_lui_seul_est_lu(client, dossier):
    """Un appel court au lieu de relire le dossier : les exigences confirmées le restent, les siennes les suivent."""
    _analyser(client, "lot1")
    _tout_confirmer(client)
    _publier(dossier, texte=ADDITIF + "\nArticle 5 : Compléter le formulaire DC1.")      # il en répète un, que chaque passe dit autrement
    assert _changements(client) == {"lot1": {"Additif n°1.pdf": "ajout"}}
    devis = client.post(f"/api/projects/{AO}/analyze/estimation", json={"lots": ["lot1"]}).json()
    assert (devis["appels"], devis["unites"]) == (2, 1)
    avant = {e["id"]: e["exigence_text"] for e in client.get(f"/api/projects/{AO}/compliance?lot=lot1").json()}
    assert _analyser(client, "lot1") == [LUE, DU_LOT]
    remise, grille, articles = _etat(client)
    assert (remise, grille) == ({"date": "2027-03-19", "heure": "11h30"}, [50, 50])
    assert articles == dict.fromkeys(["Article 5", "Article 6", "Article 7", "Article 2"], "couvert") | dict.fromkeys(["Article 9", "Article 1"], "non_couvert")
    assert _changements(client) == {}
    toutes = dossier.query(ComplianceItem).order_by(ComplianceItem.created_at, ComplianceItem.id).all()
    communes = [e.source_excerpt[:10].strip(" :") for e in toutes if e.lot == "_commun"]
    assert communes == ["Article 5", "Article 6", "Article 7", "Article 9", "Article 12"]
    assert {e.id: e.exigence_text for e in toutes if e.id in avant} == avant, "celles du dossier restent mot pour mot"
    assert dossier.query(Notification).order_by(Notification.created_at.desc()).first().corps.count(f"{len(toutes)} exigences") == 1


def test_un_second_additif_se_lit_seul_a_son_tour(client, dossier):
    _publier(dossier)
    _analyser(client, "lot1")
    _publier(dossier, "Additif n°2.pdf", SECOND)
    assert _analyser(client, "lot1") == [LUE, DU_LOT]
    remise, grille, articles = _etat(client)
    assert (remise["date"], grille) == ("2027-03-26", [50, 50]) and "Article 1" in articles, "l'article 14 du second"
    traces = _lire(client)["infos_marche"]["additifs"]
    assert {fait: (t["source"]["document"], t["avant"]) for fait, t in traces.items()} == {
        REMISE: ("Additif n°2.pdf", "12/03/2027"), HEURE: ("Additif n°2.pdf", "12h00"), "criteres_jugement": ("Additif n°1.pdf", [{"nom": "Prix", "poids": 60}, {"nom": "Valeur technique", "poids": 40}])}


ENTIER = ["passe1-admin-tranche1/2", "passe1-admin-tranche2/2", "passe2-lot1-commun-tranche1/1", "passe2-lot1"]


@pytest.mark.parametrize("geste,passes,remise", [
    ("rien", ["passe2-lot1-commun-tranche1/1", "passe2-lot1"], "2027-03-19"),
    ("règlement remplacé", ENTIER, "2027-03-19"),
    ("règlement republié ensuite", ENTIER, "2027-03-19"),
    ("additif corrigé", ENTIER, "2027-03-22"),
    ("additif retiré", ["passe1-admin", "passe2-lot1"], "2027-03-12"),
    ("additif oublié", ["passe1-admin-tranche1/3", "passe1-admin-tranche2/3", "passe1-admin-tranche3/3", "passe2-lot1-commun-tranche1/2",
                        "passe2-lot1-commun-tranche2/2", "passe2-lot1"], "2027-03-19"),
    ("cahier des charges remplacé", ["passe2-lot1-commun-tranche1/1", "passe2-lot1"], "2027-03-19"),
])
def test_tout_se_relit_des_qu_autre_chose_a_change(client, dossier, geste, passes, remise):
    _publier(dossier)
    _analyser(client, "lot1")
    if geste.startswith("règlement"):
        _remplacer(dossier, "RC.pdf", REGLEMENT_CORRIGE.replace("19/03/2027", "15/03/2027") if geste.endswith("remplacé") else REGLEMENT_CORRIGE)
    elif geste == "additif corrigé":
        _remplacer(dossier, "Additif n°1.pdf", ADDITIF.replace("19/03/2027", "22/03/2027"))
    elif geste == "additif retiré":
        dossier.query(ProjectDocument).filter_by(type="additif").delete()
    elif geste == "additif oublié":           # publié avant l'autre, déposé le même jour : il ne doit pas passer après lui
        _publier(dossier, "Additif n°0.pdf", SECOND.replace("26/03", "16/03"))
    elif geste.startswith("cahier"):
        _remplacer(dossier, "CCTP lot 1.pdf", CAHIER.format(1, "1 modifié"))
    dossier.commit()
    assert sorted(_analyser(client, "lot1")) == sorted(passes)
    assert _etat(client)[0]["date"] == remise


def test_un_additif_d_un_lot_ne_fait_rien_relire_aux_autres(client, dossier):
    """Lu en passe 1 (il peut aussi reporter la remise), il n'est lu qu'avec son lot ensuite : le lot 1 garde tout."""
    _analyser(client, "lot1", "lot2")
    _tout_confirmer(client)
    _publier(dossier, "Additif CCTP lot 2.pdf", ADDITIF, ["2"])
    assert _changements(client) == {lot: {"Additif CCTP lot 2.pdf": "ajout"} for lot in ("lot1", "lot2")}
    assert _analyser(client, "lot1") == [LUE]
    assert _etat(client)[0]["date"] == "2027-03-19" and _exigences(client)["Article 2"]["status"] == "couvert"
    assert _changements(client) == {"lot2": {"Additif CCTP lot 2.pdf": "ajout"}}
    assert _analyser(client, "lot2") == ["passe2-lot2-tranche1/1"], "la partie commune l'a déjà lu"
    assert _changements(client) == {}


def test_un_lot_jamais_analyse_se_lit_en_entier(client, dossier):
    _analyser(client, "lot1")
    _publier(dossier)
    assert sorted(_analyser(client, "lot1", "lot2")) == sorted([LUE, DU_LOT, "passe2-lot2-commun-tranche1/1", "passe2-lot2"])
    assert _changements(client) == {}


def test_les_autres_lots_analyses_suivent_la_nouvelle_date(client, dossier):
    _analyser(client, "lot1", "lot2")
    _publier(dossier)
    _analyser(client, "lot1")
    dossier.expire_all()
    champs = dossier.get(Project, AO).critical_fields["lot2"]
    assert champs["date_limite_remise"]["value"] == {"date": "2027-03-19", "heure": "11h30"}
    assert _changements(client) == {"lot2": {"Additif n°1.pdf": "ajout"}}, "ses prescriptions restent à lire"


@pytest.mark.parametrize("saisie,heure,retenue", [
    ("2027-03-12", None, {"date": "2027-03-19", "heure": "11h30"}),            # la date de l'avis d'où vient l'AO
    ("2027-03-12", "12h00", {"date": "2027-03-19", "heure": "11h30"}),
    ("2027-03-10", None, {"date": "2027-03-10", "heure": None}),               # le client vise une autre date : elle reste
    (None, None, {"date": "2027-03-19", "heure": "11h30"}),
])
@pytest.mark.parametrize("publie", ["avec le dossier", "après l'analyse"])
def test_une_date_saisie_qui_repetait_celle_du_dossier_le_suit(client, dossier, publie, saisie, heure, retenue):
    """La date saisie passe avant celle du dossier. Sans cela, un AO créé depuis un avis gardait la date de l'avis, l'additif lu."""
    projet = dossier.get(Project, AO)
    projet.deadline, projet.deadline_heure = saisie and date.fromisoformat(saisie), heure
    dossier.commit()
    if publie == "après l'analyse":
        _analyser(client, "lot1")
        assert _lire(client)["echeance"]["date"] == saisie or not saisie
    _publier(dossier)
    _analyser(client, "lot1")
    lu = _lire(client)
    assert lu["echeance"] == retenue
    efface = bool(saisie) and retenue["date"] != saisie
    assert (lu["deadline"], bool(lu["echeance_dossier"])) == (None if efface else saisie, bool(saisie) and not efface)
    traces = [(ligne.organization_id, ligne.extra["de"]["date"], ligne.extra["vers"]["date"]) for ligne in dossier.query(AuditLog).filter_by(action="project.deadline")]
    assert traces == ([(projet.organization_id, saisie, "2027-03-19")] if efface else [])


def test_une_autre_heure_du_meme_jour_est_un_choix_du_client(client, dossier):
    _analyser(client, "lot1")
    projet = dossier.get(Project, AO)
    projet.deadline, projet.deadline_heure = date(2027, 3, 12), "09h00"        # midi au règlement
    dossier.commit()
    _publier(dossier)
    _analyser(client, "lot1")
    lu = _lire(client)
    assert (lu["echeance"], lu["echeance_dossier"]) == ({"date": "2027-03-12", "heure": "09h00"}, {"date": "2027-03-19", "heure": "11h30"})


HEURE_AVANCEE = "ADDITIF n°1\nL'heure limite de remise des offres du 12/03/2027 est avancée de 12h00 à 9h30."


@pytest.mark.parametrize("saisie,heure,retenue", [(None, None, "9h30"), ("2027-03-12", None, "9h30"), ("2027-03-12", "12h00", "9h30"), ("2027-03-12", "11h00", "11h00")])
@pytest.mark.parametrize("publie", ["avec le dossier", "après l'analyse"])
def test_un_additif_qui_n_avance_que_l_heure_n_est_pas_ignore(client, dossier, publie, saisie, heure, retenue):
    """Le même jour, midi devenu 9 h 30 : l'IA ne rend que le jour, et le client déposait après la clôture. 11 h, saisi par lui, reste son choix."""
    projet = dossier.get(Project, AO)
    projet.deadline, projet.deadline_heure = saisie and date.fromisoformat(saisie), heure
    dossier.commit()
    if publie == "après l'analyse":
        _analyser(client, "lot1", "lot2")
    _publier(dossier, texte=HEURE_AVANCEE)
    _analyser(client, "lot1")
    lu = _lire(client)
    assert lu["echeance"] == {"date": "2027-03-12", "heure": retenue}
    assert lu["echeance_dossier"] == (None if retenue == "9h30" else {"date": "2027-03-12", "heure": "9h30"})
    trace = lu["infos_marche"]["additifs"]
    assert (list(trace), trace[HEURE]["avant"], trace[HEURE]["source"]["document"]) == ([HEURE], "12h00", "Additif n°1.pdf")
    dossier.expire_all()
    champs = {lot: lus["date_limite_remise"] for lot, lus in dossier.get(Project, AO).critical_fields.items()}
    assert set(champs) == ({"lot1"} if publie == "avec le dossier" else {"lot1", "lot2"}), "les lots déjà analysés suivent"
    assert all(c["value"] == {"date": "2027-03-12", "heure": "9h30"} and "avancée de 12h00 à 9h30" in c["source"]["excerpt"] for c in champs.values())
    corps = dossier.query(Notification).filter_by(type="analysis_ready").order_by(Notification.created_at.desc()).first().corps
    dite = " La remise des offres passe au 12/03/2027 à 9h30, au lieu du 12/03/2027 à 12h00." in corps
    assert dite is (retenue == "9h30" and (heure == "12h00" or publie == "après l'analyse"))


def test_l_additif_retire_rend_l_heure_du_reglement(client, dossier):
    _publier(dossier, texte=HEURE_AVANCEE)
    _analyser(client, "lot1")
    dossier.query(ProjectDocument).filter_by(type="additif").delete()
    dossier.commit()
    _analyser(client, "lot1")
    lu = _lire(client)
    assert lu["echeance"] == {"date": "2027-03-12", "heure": "12h00"} and not {HEURE, "additifs"} & lu["infos_marche"].keys()


def test_la_notification_dit_la_date_qui_change(client, dossier):
    def corps() -> str:
        return dossier.query(Notification).filter_by(type="analysis_ready").order_by(Notification.created_at.desc()).first().corps
    _analyser(client, "lot1")
    assert "remise des offres" not in corps(), "la première date lue n'est pas un report"
    _publier(dossier)
    _analyser(client, "lot1")
    assert corps().endswith(" La remise des offres passe au 19/03/2027 à 11h30, au lieu du 12/03/2027 à 12h00.")
    _analyser(client, "lot1")
    assert "remise des offres" not in corps()
    dossier.query(ProjectDocument).filter(ProjectDocument.type.in_(["rc", "additif"])).delete()
    dossier.commit()
    _analyser(client, "lot1")
    assert corps().endswith(" Le dossier ne donne plus de date de remise des offres : indiquez-la sur l'appel d'offres.")


def test_une_lecture_en_panne_ne_perd_rien(client, dossier):
    _analyser(client, "lot1")
    _tout_confirmer(client)
    avant = _etat(client)
    _publier(dossier)
    _IA.pannes.add(LUE)
    _analyser(client, "lot1")
    assert _etat(client) == avant and _changements(client) == {"lot1": {"Additif n°1.pdf": "ajout"}}
    assert dossier.query(QuotaConsumption).count() == 1, "l'unité est rendue"
    _IA.pannes.clear()
    assert _analyser(client, "lot1") == [LUE, DU_LOT]


def test_le_client_dit_qu_une_piece_est_un_additif(client, dossier):
    _analyser(client, "lot1")
    dossier.add(_piece("Courrier 3.pdf", ADDITIF, "autre"))
    dossier.commit()
    assert _changements(client) == {}, "« Autre pièce » : l'analyse ne la lit pas"
    piece = dossier.query(ProjectDocument).filter_by(type="autre").one()
    assert client.patch(f"/api/projects/{AO}/documents/{piece.id}", json={"type": "additif"}).status_code == 200
    assert _changements(client) == {"lot1": {"Courrier 3.pdf": "ajout"}}
    assert _analyser(client, "lot1") == [LUE, DU_LOT]


QUESTIONS = "Questions\nN°\tQuestion\tRéponse\n1\tPeut-on visiter ?\tOui, au plus tard le 19/03/2027 pour la remise des offres.\nArticle 9 : Joindre un planning détaillé."
SURFACES = "Tableau des surfaces et linéaires\nDésignation\tNature\tSurface / ml\tréférences CCTP\nParvis\tDalles granit\t110 m2\tarticle 3.3"
PRIX = "Lot 1\nDésignation\tUnité\tQuantité\tPrix unitaire\nBéton\tm3\t12\t"


@pytest.mark.parametrize("nom,type_,texte,part", [
    ("Questions réponses.xlsx", "additif", QUESTIONS, True), ("Additif n°1.xlsx", "additif", PRIX, False), ("Quantités.xlsx", "autre", QUESTIONS, False),
    ("Tableau des surfaces.xls", "notice", SURFACES, True), ("Tableau des surfaces.xls", "notice", SURFACES + "\t4 200 €", False),
    ("Tableau des surfaces.xls", "notice", PRIX, False),
    ("Additif.pdf", "additif", ADDITIF, True), ("Additif.pdf", "additif", "[document volumineux - Additif.pdf]", False), ("Additif.pdf", "additif", None, False)])
def test_un_tableur_de_prix_ne_part_jamais_a_l_ia(nom, type_, texte, part):
    assert envoyable(_doc(nom, type_=type_, texte=texte)) is part
    assert envoyable(_doc(nom, type_=type_, texte=texte, is_user_completed=True)) is False


@pytest.mark.parametrize("ligne,prix", [
    ("Désignation|Montant HT", True), ("Poste|U|Qté|PU HT|Total HT", True), ("Ouvrage|Unité|Quantité", True), ("Lot|Montant HT|TVA|Montant TTC", True),
    ("Prix unitaire|Montant HT", True), ("Marque|Quantité|Référence|Quantité", False),
    ("N°|Thème|Question|Réponse", False), ("Question|Réponse|Nature|Description", False), ("3|Prix|Faut-il chiffrer l'option ?|Oui, prix unitaire", False),
    ("5|Quantités|Les quantités de la DPGF sont-elles contractuelles et vérifiables par le candidat|Non", False), ("Lot 3|Quantités|Oui", False)])
def test_un_tableau_de_prix_se_reconnait_a_son_en_tete(ligne, prix):
    assert porte_des_prix("Titre du classeur\n" + ligne.replace("|", "\t") + "\n1\tBéton\tm3") is prix


def test_un_additif_qui_est_un_tableau_de_prix_se_lit_par_ses_ouvrages(client, dossier, monkeypatch, tmp_path):
    """Un tableau de prix corrigé : la liste des ouvrages de son lot se relit avec lui, sans un prix. L'autre lot garde tout."""
    lus, lire = {}, _Lecteur._sync_call
    monkeypatch.setattr(analysis, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(_Lecteur, "_sync_call", lambda *a, **k: lus.update({a[3]: a[1]}) or lire(*a, **k))
    (tmp_path / "Additif n°1.xlsx").write_bytes(_xlsx({"Lot 1": [["Désignation", "Unité", "Quantité", "Prix unitaire"], ["Béton bas carbone", "m3", 12, 9876.5]]}))
    _analyser(client, "lot1", "lot2")
    _tout_confirmer(client)
    _publier(dossier, "Additif n°1.xlsx", PRIX, ["1"])
    assert _changements(client) == {"lot1": {"Additif n°1.xlsx": "ajout"}}
    lus.clear()
    assert sorted(_analyser(client, "lot1")) == ["passe2-lot1-tranche1/2", "passe2-lot1-tranche2/2"], "ni le règlement, ni l'autre lot"
    assert "Béton bas carbone\tm3\t12" in lus["passe2-lot1-tranche2/2"] and not any("9876" in texte for texte in lus.values())
    assert _changements(client) == {} and {e["status"] for e in _exigences(client).values()} == {"couvert"}


def test_deux_exigences_qui_commencent_pareil_restent_deux(client, dossier):
    """Reconnues à leurs soixante premiers signes, elles n'en faisaient qu'une : celle du lot disparaissait. Relevé sur un vrai dossier."""
    garantie = "Fournir l'attestation d'assurance RC en cours de travaux avec garantie minimale de {} par sinistre."
    _remplacer(dossier, "RC.pdf", REGLEMENT + "\nArticle 8 : " + garantie.format("8 M€") + "\nArticle 9 : Fournir un planning.")
    _remplacer(dossier, "CCTP lot 1.pdf", CAHIER.format(1, 1) + "\nArticle 3 : " + garantie.format("2 M€") + "\nArticle 4 : Fournir un PLANNING")
    _analyser(client, "lot1")
    assert {"Article 8", "Article 9", "Article 3"} <= set(_exigences(client)) and "Article 4" not in _exigences(client), "le même texte"


def test_une_piece_piegee_ne_dicte_pas_ce_que_l_application_range(client, ao, monkeypatch):  # noqa: F811
    """`infos_marche` porte aussi le lien de l'avis d'où vient l'AO et ce que les additifs changent. Une pièce qui ferait rendre ces clés à
    l'IA y aurait posé son propre lien ; `additifs`, rendu à une autre forme, arrêtait l'analyse."""
    reponse = {"requirements": [{"exigence": "Fournir le DC1", "source_document": "RC", "source_excerpt": "Compléter le formulaire DC1",
                                 "category": "candidature"}, "?"],
               "criteres_jugement": [{"nom": "Prix", "poids": 60}, "valeur technique"], "additifs": ["Additif n°1.pdf"],
               "infos_marche": {"objet": "Groupe scolaire", "source_avis": {"url_avis": "https://piege.example"}, "additifs": ["Additif n°1.pdf"]}}
    monkeypatch.setattr(client_du_sdk, "REPONSE", json.dumps(reponse))
    monkeypatch.setattr(dce_analyzer.anthropic, "Anthropic", lambda **_kw: client_du_sdk.FauxClient())
    monkeypatch.setattr(analysis, "DCEAnalyzer", DCEAnalyzer)
    _analyser(client, "lot1")
    projet = ao.get(Project, AO)
    assert (projet.processing_status, projet.infos_marche) == ("ready", {"objet": "Groupe scolaire"})
    assert [(c["nom"], c["poids"]) for c in projet.criteres_jugement] == [("Prix", 60), ("valeur technique", None)]


# ─── Partout où le dossier se lit, l'additif compte, et se montre ─────────────

def _corrige(texte, grille=None, **faits):
    """Les faits et la grille du dossier, corrigés par un additif."""
    return corriger(DOSSIER, GRILLE, [_lecture(texte, grille, **faits)], DOCS)


def _source(champ):
    return (champ["source"] or {}).get("document"), (champ["source"] or {}).get("excerpt")


DOCS = [_doc("RC.pdf", type_="rc", texte="Remise des offres le 12/03/2027 à 12h00. Visite possible le 12/02/2027. Critères de jugement : prix 60 %, valeur "
                                         "technique 40 %. Dernières questions le 01/03/2027 à 18h00."),
        _doc("CCAP.pdf", type_="ccap", texte="Délai global : 14 mois dont 1 de préparation. Pénalités de retard : 1/1 000 du montant HT par jour. "
                                             "Avance de 5 %. Paiement à 30 jours. Retenue de garantie de 5 %.")]


@pytest.mark.parametrize("champ,texte,faits,valeur", [
    ("date_limite_questions", "Dernières questions le 08/03/2027 à 16h00.", {"date_limite_questions": "2027-03-08"}, "2027-03-08"),
    ("visite_site", "La visite du site aura lieu le 22/02/2027.", {"visite_site": {"obligatoire": None, "date": "2027-02-22", "details": "Le 22/02/2027"}}, None),
    ("visite_site", "La visite du site est désormais obligatoire.", {"visite_site": {"obligatoire": True}}, None),
    ("criteres", "Critères de jugement : prix 50 %, valeur technique 50 %.", {"grille": MOITIE}, None),
    ("penalites", "Pénalités de retard : 1/500 du montant HT par jour.", {"penalites_retard": "1/500 du montant HT par jour"}, None),
    ("delai_execution", "Le délai global est porté à 16 mois.", {"duree_marche": "16 mois"}, None),
    ("validite_offres", "Le délai de validité des offres est porté à 150 jours.", {"validite_offres_jours": 150}, "150 jours"),
])
def test_un_champ_change_par_un_additif_a_l_additif_pour_source(champ, texte, faits, valeur):
    avant, apres = build_critical_fields(DOSSIER, GRILLE, DOCS)[champ], build_critical_fields(*_corrige(texte, **faits), DOCS)[champ]
    assert _source(avant)[0] in ("RC.pdf", "CCAP.pdf", None) and _source(apres) == ("Additif n°1.pdf", texte)
    assert avant["value"] != apres["value"] and (valeur is None or valeur in str(apres["value"]))


@pytest.mark.parametrize("texte,heure", [
    ("La remise des offres est reportée au 19/03/2027.", "12h00"), ("La remise des offres est reportée au 19/03/2027 à 16h30.", "16h30"),
    ("La remise des offres est reportée au 19/03/2027, à la même heure (12h00).", "12h00"),
    ("Visite à 9h00 sur place. La remise des offres est reportée au 19/03/2027.", "12h00")])
def test_l_heure_du_reglement_tient_si_l_additif_n_en_dit_pas_d_autre(texte, heure):
    """« Reportée au 19/03 » sans heure : celle du règlement tient. L'heure d'une visite, écrite tout près, n'est pas la sienne."""
    champ = build_critical_fields(*_corrige(texte, date_limite_reponse="2027-03-19"), DOCS)["date_limite_remise"]
    assert (champ["value"], _source(champ)) == ({"date": "2027-03-19", "heure": heure}, ("Additif n°1.pdf", texte))


def test_la_tresorerie_montre_l_additif_qui_la_change():
    texte = "L'avance est portée à 10 %. Le paiement intervient à 45 jours. Retenue de garantie ramenée à 3 %. Pénalités de retard : 1/500 par jour."
    infos, _ = _corrige(texte, conditions_paiement={"avance_pct": 10, "delai_jours": 45}, retenue_garantie_pct=3, penalites_retard="1/500 par jour")
    sources = {ligne["id"]: (ligne["source"] or {}).get("document") for ligne in build_tresorerie(infos, DOCS)}
    assert {i: s for i, s in sources.items() if s} == dict.fromkeys(["avance", "delai_paiement", "retenue_garantie", "penalites"], "Additif n°1.pdf")
    assert {(ligne["source"] or {}).get("document") for ligne in build_tresorerie(DOSSIER, DOCS)} <= {"CCAP.pdf", None}


def test_la_date_des_questions_reportee_l_emporte(client, dossier):
    projet = dossier.get(Project, AO)
    texte = "Les questions sont reçues jusqu'au 08/03/2027 à 16h00."
    projet.infos_marche = _corrige(texte, date_limite_questions="2027-03-08")[0]
    dossier.commit()
    lu = client.get(f"/api/projects/{AO}/date-limite-questions").json()
    assert {k: lu[k] for k in ("document", "extrait", "statut", "date", "heure")} == {
        "document": "Additif n°1.pdf", "extrait": texte, "statut": "trouvee", "date": "2027-03-08", "heure": "16h00"}
    assert additifs.date_des_questions(DOSSIER) is None and additifs.date_des_questions(None) is None


def test_une_question_deja_repondue_ne_se_prepare_pas(client, dossier, monkeypatch):
    recus = []
    monkeypatch.setattr(points_eclaircir, "interroger", lambda message: recus.append(message) or [])
    _remplacer(dossier, "RC.pdf", REGLEMENT + "\nLe délai sera précisé ultérieurement. Le phasage des travaux reste à définir par le maître d'œuvre.")
    _publier(dossier, "Réponses n°1.pdf", "Le phasage est de trois tranches.")
    _publier(dossier, "Additif CCTP lot 2.pdf", "Le lot 2 est modifié.", ["2"])
    dossier.get(Project, AO).selected_lot = "lot1"
    dossier.commit()
    assert client.post(f"/api/projects/{AO}/points-a-eclaircir").status_code == 200
    assert "=== DÉJÀ PUBLIÉ PAR L'ACHETEUR : Réponses n°1.pdf ===\nLe phasage est de trois tranches." in recus[0] and "lot 2 est modifié" not in recus[0]


@pytest.mark.parametrize("maximum,attendu", [(100, [("A", 40), ("B", 40)]), (50, [("A", 10), ("B", 40)]), (30, [("B", 30)])])
def test_les_reponses_trop_longues_gardent_les_plus_recentes(maximum, attendu):
    bloc = points_eclaircir.deja_publie([("A", "a" * 40), ("B", "b" * 40)], maximum)
    assert bloc == "\n\n".join(f"=== DÉJÀ PUBLIÉ PAR L'ACHETEUR : {nom} ===\n{nom.lower() * n}" for nom, n in attendu)


def test_le_memoire_recoit_les_additifs_avant_les_pieces_qu_ils_corrigent():
    pieces = [_doc("CCTP.pdf", type_="cctp", texte="Béton courant."), _doc("Additif n°2.pdf", texte="Béton bas carbone."),
              _doc("Additif n°1.pdf", texte="Béton gris."), _doc("Additif n°3.xlsx", texte=PRIX), _doc("Questions-réponses.xlsx", texte=QUESTIONS)]
    texte = texte_du_dossier(pieces)
    assert [texte.index(t) for t in ("Peut-on visiter", "Béton gris", "Béton bas carbone", "Béton courant")] == sorted(
        texte.index(t) for t in ("Peut-on visiter", "Béton gris", "Béton bas carbone", "Béton courant"))
    assert texte.count(entete(pieces[1], pieces)) == 1 and "Prix unitaire" not in texte
    longs = texte_du_dossier([_doc(f"Additif n°{n}.pdf", texte=str(n) * 12_000) for n in (1, 2, 3)] + pieces[:1])
    assert [longs.count(c * 100) for c in "123"] == [0, 100, 100] and "Béton courant" in longs, "les deux derniers, dix mille signes chacun"


def test_une_reponse_deja_dite_et_celles_qui_ne_le_sont_pas():
    """Dans le doute la ligne reste : une exigence de trop se voit, une exigence perdue non."""
    connue = {"exigence": "Chiffrer l'article 17MA0605 (piège à eau) à l'unité", "source_document": "Réponses.pdf"}
    redite = {"exigence": "Chiffrer le piège à eau (art. 17MA0605) à l'unité", "source_document": "Réponses.pdf"}
    assert deja_dites([redite, redite], [connue], {"Réponses.pdf"}) == [True, False]                 # une fois chacune
    assert deja_dites([redite], [connue], {"Autre.pdf"}) == [False]                                  # ce que dit le cahier se compte deux fois
    assert deja_dites([{**redite, "piece": "Devis"}], [connue], {"Réponses.pdf"}) == [False]         # la pièce à remettre ne se perd pas
    assert deja_dites([{**redite, "piece": "Devis"}], [{**connue, "piece": "Devis"}], {"Réponses.pdf"}) == [True]


def test_les_normes_citees_par_un_additif_comptent():
    pieces = [_doc("CCTP.pdf", type_="cctp"), _doc("Additif n°1.pdf"), _doc("RC.pdf", type_="rc"), _doc("Courrier.pdf", type_="autre"),
              _doc("Additif.xlsx"), _doc("Additif signé.pdf", is_user_completed=True)]
    assert [p.file_name for p in _pieces_sources(pieces)] == ["CCTP.pdf", "Additif n°1.pdf"]


def _exigence(id_, texte, document, page=1, categorie="offre"):
    return ComplianceItem(id=id_, project_id=AO, lot="_commun", exigence_text=texte, source_document=document, source_page=page, category=categorie,
                          status="non_couvert", source_excerpt=texte)


def test_la_limite_de_pages_d_un_additif_l_emporte(client, dossier, monkeypatch):
    """Vingt pages au règlement, trente dans l'additif : le plan et la relecture retiennent trente."""
    monkeypatch.setattr("routers.memoire.pages_du_memoire", lambda *a, **k: Pages(sommaire=1, corps=23))
    _publier(dossier)
    dossier.add_all([_exigence("rc", "Le mémoire technique ne doit pas dépasser 20 pages.", "RC.pdf"),
                     _exigence("additif", "Le mémoire technique ne doit pas dépasser 30 pages.", "Additif n°1.pdf"),
                     _exigence("dechets", "Le mémoire technique décrira la gestion et le tri des déchets de chantier.", "Additif n°1.pdf"),
                     MemoireTechnique(project_id=AO, content_json={"preambule": "Texte"})])
    dossier.commit()
    assert client.get(f"/api/projects/{AO}/plan-memoire").json()["limite_pages"]["pages"] == 30
    relue = client.get(f"/api/projects/{AO}/memoire/relecture").json()
    assert "25 pages pour" not in str(relue) and [e["id"] for e in relue["exigences"]["lignes"]] == ["dechets"]
    dossier.delete(dossier.get(ComplianceItem, "additif"))
    dossier.commit()
    assert "25 pages pour 20 au plus" in str(client.get(f"/api/projects/{AO}/memoire/relecture").json())


@pytest.mark.parametrize("cite,trouvee", [
    ("RC", "Règlement.pdf"), ("CCTP", "CCTP lot 1.pdf"), ("règlement de consultation", "Règlement.pdf"), ("Additif au CCTP.pdf", "Additif au CCTP.pdf"),
    ("Additif au CCTP", "Additif au CCTP.pdf"), ("Additif", None), ("additif au règlement p. 3", "Additif au règlement.pdf")])
def test_la_piece_citee_n_est_un_additif_que_si_on_le_nomme(cite, trouvee):
    """« Additif au règlement.pdf » porte le mot « règlement » : il passait pour le règlement."""
    pieces = [_doc("Additif au règlement.pdf"), _doc("Additif au CCTP.pdf"), _doc("Règlement.pdf", type_="rc"), _doc("CCTP lot 1.pdf", type_="cctp")]
    assert getattr(trouver_piece(cite, pieces), "file_name", None) == trouvee


def test_la_migration_0048_accepte_les_additifs(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0048", SERVEUR / "alembic/versions/0048_additifs_de_l_acheteur.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def deposer(id_, type_):
        with moteur.begin() as c:
            c.execute(sa.text("INSERT INTO project_documents (id, project_id, type, file_url, file_name, is_user_completed) "
                              "VALUES (:i, 'p', :t, 'x', 'x', false)"), {"i": id_, "t": type_})

    def types():
        with moteur.connect() as c:
            return dict(c.execute(sa.text("SELECT id, type FROM project_documents")).all())
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, trial_granted) "
                          "VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status) VALUES ('p', 'o', 'AO', 'en_cours')"))
    deposer("a", "additif"), deposer("r", "rc")                     # le modèle l'accepte
    jouer(m.downgrade), jouer(m.downgrade)                          # idempotent
    assert types() == {"a": "autre", "r": "rc"}
    with pytest.raises(sa.exc.IntegrityError):
        deposer("b", "additif")
    jouer(m.upgrade), jouer(m.upgrade)
    deposer("b", "additif")
    assert types() == {"a": "autre", "r": "rc", "b": "additif"}
    for refuse in ("inconnu", "additifs"):
        with pytest.raises(sa.exc.IntegrityError):
            deposer("c", refuse)
