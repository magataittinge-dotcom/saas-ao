"""Ce que la rédaction reçoit de l'entreprise (services/ai/memoire_entreprise.py) : son profil, ses références, ce qu'elle a fixé pour le
chantier. Sans IA ni base ; données inventées."""
import json
import re
from datetime import date
from types import SimpleNamespace

import pytest

from models.memoire_config import MemoireConfig
from models.organization import Organization
from schemas.memoire import PROFILE_OVERRIDE_FIELDS, MemoireGenerateRequest
from services.ai.memoire_entreprise import chantier_dit, entreprise_dite, reference_dite
from services.ai.memoire_generator import _SKILL_REDACTION
from services.ai.prompts import MEMOIRE_GENERATION_SYSTEM
from services.skill_loader import load_skill

CONSEILS = load_skill(_SKILL_REDACTION)
PHASES = [{"nom": "Installation", "duree_semaines": 2}, {"nom": "Façade nord", "duree_semaines": 3}, {"nom": "Repli", "duree_semaines": 1}]
CE_QUI_SE_DIT = {
    "nb_ouvriers": 4, "delai": "6 semaines", "chef_chantier_nom": "Camille Roy", "chef_chantier_qualification": "Chef d'équipe façadier",
    "conducteur_travaux_nom": "Dominique Petit", "conducteur_travaux_qualification": "15 ans d'expérience", "materiel_specifique": "Nacelle 16 m",
    "particularites": "École occupée le matin", "visite_le": "2026-12-01", "gantt_phases": PHASES}
# à l'écran, à l'export ou au dossier : rien que le mémoire ait à dire
CE_QUI_NE_SE_DIT_PAS = {
    "interlocuteur_id": "membre-1", "include_organigramme": True, "annexe_document_ids": ["doc-1"], "profile_overrides": {"nom": "Entreprise inventée"},
    "reference_ids": ["ref-1"], "update_profile": True}


def test_les_reponses_de_l_etape_rediger_sont_dites_avec_les_mots_de_l_ecran():
    assert chantier_dit(CE_QUI_SE_DIT) == {
        "ouvriers sur le chantier, chefs d'équipe compris, chef de chantier et conducteur de travaux en plus": 4,
        "délai": "6 semaines", "chef de chantier": "Camille Roy",
        "qualification du chef de chantier": "Chef d'équipe façadier", "conducteur de travaux": "Dominique Petit",
        "qualification du conducteur de travaux": "15 ans d'expérience", "matériel propre à ce chantier": "Nacelle 16 m",
        "contraintes particulières": "École occupée le matin", "visite du site, avant l'offre": "faite le 1er décembre 2026",
        "phases du chantier": ["S1 à S2 : Installation (2 semaines)", "S3 à S5 : Façade nord (3 semaines)", "S6 : Repli (1 semaine)"]}


def test_aucun_champ_de_l_etape_n_est_oublie():
    """Un champ ajouté au formulaire se range ici : dit à la rédaction, ou laissé de côté en connaissance de cause."""
    assert set(MemoireGenerateRequest.model_fields) == {*CE_QUI_SE_DIT, *CE_QUI_NE_SE_DIT_PAS}
    assert chantier_dit(CE_QUI_NE_SE_DIT_PAS) == {}


@pytest.mark.parametrize("vides", [{}, {"nb_ouvriers": 0, "delai": "", "particularites": None, "gantt_phases": []},
                                   {"gantt_phases": [{"nom": " ", "duree_semaines": 3}, {"nom": "Pose", "duree_semaines": 0}, "Pose"]}])
def test_ce_qui_n_est_pas_rempli_ne_se_dit_pas(vides):
    assert chantier_dit(vides) == {}


def test_les_semaines_sont_celles_du_planning_dessine():
    from services.visuels import gantt
    from services.visuels.couleurs import ACCENT_PAR_DEFAUT, Theme
    dessin = gantt.construire(PHASES, Theme(ACCENT_PAR_DEFAUT)).svg
    for ligne, etiquette in zip(chantier_dit({"gantt_phases": PHASES})["phases du chantier"], ("S1 à S2 · 2 sem.", "S3 à S5 · 3 sem.", "S6 · 1 sem.")):
        assert etiquette in dessin and ligne.partition(" : ")[0] == etiquette.partition(" · ")[0]


# ── Le profil de « Mon entreprise » ───────────────────────────────────────────

JOUR = date(2026, 12, 25)
# Un repère par champ : le texte qu'on doit retrouver dans ce qui part.
LISTES = {
    "chiffre_affaires": [{"annee": "2025", "montant": "repere chiffre_affaires"}],
    "postes_cles": [{"poste": "repere postes_cles", "nom": "Camille Roy", "role": "suit le chantier"}],
    "metiers": ["gros_oeuvre"],
    "departements_intervention": ["repere departements_intervention"],
    "effectifs_par_categorie": [{"categorie": "ouvrier", "specialite": "repere effectifs_par_categorie", "effectif": 6}],
    "habilitations": [{"type": "autre", "libelle": "repere habilitations", "nombre": 3, "valide_jusqu": None}],
    "materiel_liste": [{"quantite": 2, "designation": "repere materiel_liste"}],
    "vehicules_liste": [{"quantite": 1, "designation": "repere vehicules_liste"}],
    "sous_traitance_part_pct": 37,
}
AUTRES_REPERES = {"metiers": "Gros œuvre et maçonnerie", "sous_traitance_part_pct": "37 %"}
RIEN_A_DIRE = {"id", "organization_id", "updated_at", "created_at"}


def _org(**plus):
    return SimpleNamespace(**{**{c.name: None for c in Organization.__table__.columns}, "name": "compte.utilisateur", **plus})


def _cfg(**plus):
    return SimpleNamespace(**{**{c.name: None for c in MemoireConfig.__table__.columns}, **plus})


def _dit(cfg=None, org=None, raison_sociale=None, **plus):
    return entreprise_dite(org or _org(), cfg, raison_sociale, jour=JOUR, **plus)


def _qualification(famille="qualification", intitule="Maçonnerie courante", **plus):
    return SimpleNamespace(**{"famille": famille, "intitule": intitule, "organisme": None, "numero": None, "perimetre": None, "date_fin": None, **plus})


def test_tout_ce_que_mon_entreprise_demande_arrive_a_la_redaction():
    """Un champ ajouté au profil se range ici : dit à la rédaction, ou laissé de côté en connaissance de cause."""
    champs = {c.name for c in MemoireConfig.__table__.columns} - RIEN_A_DIRE
    cfg = _cfg(**{champ: LISTES.get(champ, f"repere {champ}") for champ in champs})
    texte = json.dumps(_dit(cfg), ensure_ascii=False)
    assert [champ for champ in sorted(champs) if AUTRES_REPERES.get(champ, f"repere {champ}") not in texte] == []


def test_le_profil_se_dit_avec_les_mots_de_l_ecran():
    dit = _dit(_cfg(
        nom_entreprise="Bâti Loire", gerant_nom="Alix Morel", gerant_titre="Présidence", materiel="Coffrages",
        chiffre_affaires=[{"annee": "2025", "montant": "1 200 000", "montant_domaine": "900 000", "effectif_moyen": 12}, {"annee": "2024", "montant": ""},
                          {"annee": "", "montant": "3"}],
        postes_cles=[{"poste": "Conduite de travaux", "nom": "Camille Roy", "role": "Planning et réunions"}, {"poste": "", "nom": "", "role": ""}],
        effectifs_par_categorie=[{"categorie": "encadrement", "specialite": None, "effectif": 2}, {"categorie": "chef_equipe", "specialite": "maçonnerie", "effectif": 1},
                                 {"categorie": "ouvrier", "effectif": 0}],
        habilitations=[{"type": "sst", "nombre": 3, "valide_jusqu": "2027-06-30"}, {"type": "caces", "libelle": "R482 A", "nombre": 1}],
        materiel_liste=[{"quantite": 4, "designation": "Échafaudage de façade"}], vehicules_liste=[{"quantite": 2, "designation": "Fourgon"}],
        sav_garantie="Intervention sous 48 heures"), _org(siret="12345678900011", address="1 rue des Tilleuls, Lorval", presentation="Maçons depuis 1998"))
    assert dit == {
        "nom": "Bâti Loire", "SIRET": "12345678900011", "adresse": "1 rue des Tilleuls, Lorval", "présentation": "Maçons depuis 1998",
        "dirigeant": "Alix Morel", "fonction du dirigeant": "Présidence", "service après-vente et garantie de parfait achèvement": "Intervention sous 48 heures",
        "chiffre d'affaires hors taxes": ["2025 : 1 200 000 ; dont 900 000 dans le domaine du marché ; effectif moyen : 12"],
        "effectifs de toute l'entreprise": ["encadrement : 2", "chefs d'équipe, maçonnerie : 1"],
        "postes clés": ["Conduite de travaux — Camille Roy — Planning et réunions"],
        "habilitations du personnel": ["sauveteurs secouristes du travail (SST) : 3 personnes ; valable jusqu'au 30/06/2027", "CACES (R482 A) : 1 personne"],
        "matériel": ["4 × Échafaudage de façade", "Coffrages"], "véhicules": ["2 × Fourgon"]}


def test_ce_qui_n_est_plus_valable_ne_part_pas():
    """Le mémoire dirait en cours une qualification périmée : une fausse déclaration, au nom de l'entreprise."""
    dit = _dit(_cfg(habilitations=[{"type": "sst", "nombre": 3, "valide_jusqu": "2026-12-24"}, {"type": "caces", "nombre": 2, "valide_jusqu": "2026-12-25"},
                                   {"type": "travail_hauteur", "nombre": 0}, {"type": "inconnu", "nombre": 1}]),
               qualifications=[_qualification(date_fin=date(2026, 12, 24)), _qualification("rge", "RGE façades", date_fin=JOUR),
                               _qualification("assurance", "Décennale périmée", date_fin=date(2025, 1, 1))])
    assert dit == {"habilitations du personnel": ["CACES : 2 personnes ; valable jusqu'au 25/12/2026"],
                   "qualifications et certifications": ["RGE façades ; valable jusqu'au 25/12/2026"]}


def test_une_qualification_dit_ses_preuves_une_assurance_jamais_son_contrat():
    dit = _dit(qualifications=[
        _qualification(organisme="Organisme inventé", numero="E-123", perimetre="2112, 2132", date_fin=date(2027, 3, 1)),
        _qualification("systeme_management", "ISO 14001", organisme=" "),
        _qualification("assurance", "Responsabilité décennale", organisme="Assureur inventé", numero="CONTRAT-9", perimetre="Maçonnerie")])
    assert dit == {
        "qualifications et certifications": ["Maçonnerie courante ; Organisme inventé ; n° E-123 ; 2112, 2132 ; valable jusqu'au 01/03/2027", "ISO 14001"],
        "assurances": ["Responsabilité décennale ; Assureur inventé ; Maçonnerie"]}


def test_ce_que_l_etape_rediger_corrige_vaut_pour_ce_memoire():
    cfg = _cfg(nom_entreprise="Bâti Loire", materiel="Coffrages", materiel_liste=[{"quantite": 4, "designation": "Échafaudage"}],
               vehicules_liste=[{"quantite": 2, "designation": "Fourgon"}], zone_intervention="Anjou", activites="Maçonnerie")
    dit = _dit(cfg, corrections={"nom": "Bâti Loire SAS", "materiel": "1 × Grue\n- Treuil", "zone_intervention": "", "activites": None, "inconnu": "x"})
    assert dit == {"nom": "Bâti Loire SAS", "matériel": ["1 × Grue", "Treuil"], "véhicules": ["2 × Fourgon"], "activités": "Maçonnerie"}
    # chaque champ que l'écran laisse corriger a sa place
    for champ in PROFILE_OVERRIDE_FIELDS:
        assert "repere corrige" in json.dumps(_dit(corrections={champ: "repere corrige"})), champ


def test_le_materiel_decoche_dans_le_plan_ne_part_pas_mais_les_vehicules_si():
    cfg = _cfg(materiel_liste=[{"quantite": 1, "designation": "Benne"}, {"quantite": 1, "designation": "Grue"}], vehicules_liste=[{"quantite": 1, "designation": "Benne"}])
    assert _dit(cfg, materiel_ecarte=["Benne"]) == {"matériel": ["1 × Grue"], "véhicules": ["1 × Benne"]}


def test_sans_profil_les_textes_de_l_organisation_et_jamais_le_nom_du_compte():
    org = _org(historique="Depuis 1998", activites="Façades", organigramme="Un gérant", materiel="Nacelle", vehicules="Fourgon", fournisseurs="Négoce",
               moyens_informatiques="Tablettes")
    attendu = {"historique": "Depuis 1998", "activités": "Façades", "organisation de l'équipe": "Un gérant", "moyens informatiques": "Tablettes",
               "fournisseurs": "Négoce", "matériel": ["Nacelle"], "véhicules": ["Fourgon"]}
    assert _dit(None, org) == attendu == _dit(_cfg(), org)
    assert _dit(None, org, "Raison Sociale SARL") == {"nom": "Raison Sociale SARL", **attendu}
    assert _dit(_cfg(nom_entreprise="Nom saisi"), raison_sociale="Raison Sociale SARL") == {"nom": "Nom saisi"}


@pytest.mark.parametrize("abime", ["texte", {"a": 1}, [None, "x", 3, {}], [{"nombre": "deux", "effectif": "x", "type": None, "quantite": None}]])
def test_un_profil_abime_ne_casse_rien(abime):
    cfg = _cfg(**dict.fromkeys(("chiffre_affaires", "postes_cles", "effectifs_par_categorie", "habilitations", "materiel_liste", "vehicules_liste"), abime))
    assert _dit(cfg) == {}


# ── Les références ────────────────────────────────────────────────────────────

def _reference(**plus):
    return SimpleNamespace(**{**dict.fromkeys(("adresse", "maitre_ouvrage", "maitre_oeuvre", "lot", "montant_ht", "annee", "description", "client_type",
                                               "mode_intervention")), "intitule": "École", "client_nom_complet": False, **plus})


def test_une_reference_dit_ou_pour_qui_et_dans_quel_role():
    assert reference_dite(_reference(adresse="Lorval (49)", maitre_ouvrage="Ville de Lorval", maitre_oeuvre="Atelier inventé", lot="Gros œuvre", montant_ht=1234567.0,
                                     annee=2025, description="Murs et planchers", client_type="public", mode_intervention="sous_traitance")) == {
        "chantier": "École", "maître d'ouvrage": "Ville de Lorval", "lieu": "Lorval (49)", "maître d'œuvre": "Atelier inventé", "lot": "Gros œuvre",
        "montant": "1 234 567 € HT", "année": 2025, "travaux": "Murs et planchers", "réalisé": "en sous-traitance"}
    assert reference_dite(_reference(mode_intervention="direct")) == {"chantier": "École"}


@pytest.mark.parametrize("accord, attendu", [(False, {"maître d'ouvrage": "Mme D."}), (True, {"maître d'ouvrage": "Mme Dubois", "lieu": "3 rue du Four, Lorval"})])
def test_le_chantier_d_un_particulier_ne_part_ni_a_son_nom_ni_a_son_adresse(accord, attendu):
    dite = reference_dite(_reference(adresse="3 rue du Four, Lorval", maitre_ouvrage="Mme Dubois", client_type="particulier", client_nom_complet=accord))
    assert dite == {"chantier": "École", **attendu}


# ── Les consignes générales ───────────────────────────────────────────────────

def test_les_consignes_ne_promettent_rien_a_la_place_de_l_entreprise():
    """« Désordres mineurs ≤10 jours, urgences 24/48h, disponibilité lun-sam 7h30-17h30 » : écrit dans les consignes, donc dans chaque mémoire."""
    assert re.findall(r"\b\d+ ?h(?:eures)?\b|\b\d+ jours\b|lun-sam", MEMOIRE_GENERATION_SYSTEM + CONSEILS) == []
    assert "engagent l'entreprise : n'écris que ceux que donnent son profil" in MEMOIRE_GENERATION_SYSTEM


def test_les_consignes_ne_se_contredisent_pas():
    """Quatre référentiels s'ajoutaient aux consignes : 3 à 5 références « strictes » ou 5 à 8, 15 à 25 pages ou 20 à 25, deux formes de ce qui reste à
    compléter, des parties A, B et C que le plan de l'acheteur remplace, et des conseils sur les prix. Le modèle choisissait."""
    consignes = MEMOIRE_GENERATION_SYSTEM + CONSEILS
    assert CONSEILS and not re.search(r"\bpages?\b|PARTIE [ABC]\b|[Pp]artie [ABC]\b|COMPL[ÉE]TER PAR|JSON", consignes)      # le message le dit, appel par appel
    assert not re.search(r"\bDTU \d|\bNF (?:EN|C|P) ?\d|\bR4\d\d\b", consignes)                                              # il l'écrirait
    assert not re.search(r"\bprix\b|anormalement|\bOAB\b|euros?\b|€", CONSEILS, re.I)
    assert len(re.findall(r"trois à huit", consignes)) == 1 and not re.search(r"\d ?(?:-|à) ?\d+ (?:références|RÉFÉRENCES)", consignes)


def test_les_consignes_ne_font_pas_plaider_contre_l_entreprise():
    """Vu sur un vrai dossier : un titre « L'éloignement de notre siège », « loin de Bourg-en-Bresse », « nous ne proposons pas de réduction du délai »."""
    assert "jamais une phrase qui dessert l'entreprise (siège loin du chantier" in MEMOIRE_GENERATION_SYSTEM
    assert "ni son contraire inventé" in MEMOIRE_GENERATION_SYSTEM
    assert "Point fort quand le chantier est proche" in MEMOIRE_GENERATION_SYSTEM


def test_les_consignes_ne_citent_aucun_nom_de_champ():
    """« postes_cles », « memoire_config » : ce que le modèle lit, il peut l'écrire."""
    assert re.findall(r"\b[a-z]+_[a-z_]+\b", MEMOIRE_GENERATION_SYSTEM + CONSEILS) == []
