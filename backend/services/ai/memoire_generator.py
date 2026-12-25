"""Génération du mémoire technique, en plusieurs appels.

Le préambule part seul (il écrit le prompt cache), les parties ensuite, en parallèle (elles le relisent) : même schéma que l'analyse.
Ce que chaque appel écrit, et sa consigne : `memoire_appels.py`. Le modèle est celui du rôle de rédaction
(`modeles.modele_pour("MODELE_REDACTION")`, forçable par la variable `MODELE_REDACTION`, ancien nom `MEMOIRE_MODELE`).
La densité normative vient du PROMPT + corpus skills, mais un DTU n'est cité que s'il est dans le CCTP du lot ou dans un article du lot des pièces communes (dtu_autorises.py, regle_dtu : même règle que la réécriture de paragraphe : liste dans le prompt + garde-fou après génération).
"""
import json
import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import threading
import time
import anthropic
from config import get_settings
from services.ai import appels, modeles
from services.ai.memoire_appels import PREAMBULE, Appel, appel_pour_refaire, appels_du_memoire
from .prompts import MEMOIRE_GENERATION_SYSTEM
from services.skill_loader import load_skills_bundle, load_skill_reference
from models.project import TYPE_ADDITIF, TYPE_AE, TYPE_CADRE, TYPE_CCP, TYPE_REUNIES, TYPES_GRILLES_DE_PRIX
from services import additifs
from services.ai.dtu_autorises import formater_liste_dtu, regle_dtu  # noqa: F401  (formater_liste_dtu ré-exporté)
from services.journaux import motif
from services.nom_client import nom_du_client
from services.pieces_lues import envoyable
from services.structure_memoire import MODELE, plan_range
import logging

logger = logging.getLogger(__name__)
settings = get_settings()


def _safe_update_progress(project_id: str, ratio: float) -> None:
    """Best-effort publish of a real progress signal. Never raises so
    pipeline_tracker / progress_bus failures can't break the AI call."""
    try:
        from services import pipeline_tracker
        pipeline_tracker.update_step_progress(project_id, ratio)
    except Exception:
        pass


class _AvancementSegments:
    """Avancement d'ensemble quand plusieurs parties s'écrivent en même temps.

    Chaque partie pèse sa taille attendue ; sa fraction ne fait que monter, donc
    l'ensemble aussi (de 2 % à 99 %), quel que soit l'ordre des threads."""

    def __init__(self, project_id: str | None, poids: list[int]):
        self._project_id = project_id
        self._poids = poids
        self._fait = [0.0] * len(poids)
        self._verrou = threading.Lock()

    def rappel(self, i: int):
        def maj(local: float) -> None:
            with self._verrou:
                self._fait[i] = max(self._fait[i], min(local, 1.0))
                total = sum(p * f for p, f in zip(self._poids, self._fait)) / sum(self._poids)
            if self._project_id:
                _safe_update_progress(self._project_id, min(0.02 + total * 0.96, 0.99))
        return maj


# Raison sociale inconnue (SIRET non validé, rien de saisi) : la consigne vit dans le bloc « profil », donc dans
# le préfixe mis en cache de CETTE entreprise (stable : ni date ni aléa). Elle prime sur la règle générale
# « donnée manquante → [À COMPLÉTER] » : le nom de l'entreprise n'est jamais un trou à signaler dans le texte.
_CONSIGNE_SANS_RAISON_SOCIALE = (
    "NOM DE L'ENTREPRISE : non renseigné. Désigne l'entreprise par « notre entreprise » ou « l'entreprise », "
    "jamais de crochets, jamais de [À COMPLÉTER] pour son nom, et n'invente aucun nom ni aucune forme juridique.\n\n"
)

_DETAIL_INSTRUCTION = "Génère un mémoire technique COMPLET et DÉTAILLÉ de 20 à 25 pages. Chaque section doit être exhaustive."

# Skills always loaded for mémoire generation
_ALWAYS_LOAD_MEMOIRE = ["memoire-technique-expert", "scoring-offres-expert", "redaction-gagnante-btp"]

# Les appels d'un mémoire sans plan et leurs sections : pour les tests et les essais `scripts/e2e_memoire_gueux*.py`.
_MEMOIRE_SEGMENTS: list[tuple[str, list[str] | None]] = [
    (PREAMBULE, None), *((partie, [cle for cle, _titre in sections]) for partie, sections in MODELE.items())]

# ── Le modèle : celui du rôle de rédaction, le même pour tous les appels ────────────────────────────────
# Le modèle (et la réflexion qu'il demande, jamais de `temperature`) vient de la couche `services/ai/modeles.py` :
# `config/modeles_ia.py` en porte le défaut et les réglages. Décision du 26/10 : tout sur un seul modèle, moins
# cher et plus rapide que l'ancien modèle de rédaction sur le DCE Gueux (cf. docs/comparaison-memoire-AB/RESULTAT.md). La
# densité normative est récupérée par le PROMPT (prompts.py) ; les DTU citables sont bornés par la liste autorisée
# (dtu_autorises.py).
# ⚠️ CACHE : le préfixe stable est caché PAR MODÈLE. Tous les appels sur le même modèle → 1 seul cache_write puis
# cache_read sur les suivants (optimal). Ne jamais donner à un appel un autre modèle que celui du rôle.
ROLE_REDACTION = modeles.ROLE_REDACTION
SORTIE_MAX = 32_000      # jetons d'une partie : une partie dense en prend 9 000 environ


def _build_memoire_skills(has_references: bool) -> tuple[str, list[str]]:
    """Build mémoire skills supplement per-call.

    Only loads references-intelligentes when the enterprise has references.
    Returns (combined_text, list_of_skill_names_loaded).
    """
    skill_names = list(_ALWAYS_LOAD_MEMOIRE)
    if has_references:
        skill_names.append("references-intelligentes")

    combined = load_skills_bundle(skill_names)
    total_chars = len(combined)
    logger.info(f"Skills chargés : {skill_names} — {total_chars:,} chars")
    print(f"[Memoire Generator] Skills chargés : {skill_names} — {total_chars:,} chars", flush=True)
    return combined, skill_names

# ── Mapping corps de métier → fichier référence méthodologie ──────────────
_METHODOLOGY_SKILL = "methodologie-par-corps-de-metier"

_CORPS_METIER_KEYWORDS: list[tuple[list[str], str]] = [
    (["façade", "facade", "ite", "ravalement", "bardage", "enduit ext", "isolation ext"],
     "01-facades-ite-ravalement.md"),
    (["gros œuvre", "gros oeuvre", "maçonnerie", "maconnerie", "béton", "beton", "fondation", "structure"],
     "02-gros-oeuvre-maconnerie.md"),
    (["peinture", "revêtement", "revetement", "sol souple", "papier peint", "enduit int"],
     "03-peinture-revetements.md"),
    (["électricité", "electricite", "electricité", "electrique", "électrique", "courant", "cfo", "cfa"],
     "04-electricite.md"),
    (["vrd", "voirie", "assainissement", "réseaux divers", "enrobé", "enrobe", "terrassement"],
     "05-vrd.md"),
    (["plomberie", "cvc", "chauffage", "ventilation", "climatisation", "sanitaire", "ecs"],
     "06-plomberie-cvc.md"),
    (["étanchéité", "etancheite", "couverture", "toiture", "terrasse", "charpente"],
     "07-etancheite-couverture.md"),
    (["menuiserie", "fenêtre", "fenetre", "porte ext", "baie", "volet", "fermeture"],
     "08-menuiseries-exterieures.md"),
]


_ORDRE_CATEGORIES_EXIGENCES = {
    "technique": 0, "planning": 1, "offre": 2, "criteres_notation": 3, "candidature": 4,
}


def _exigences_compactes(compliance_items: list) -> str:
    """Toutes les exigences remises, sous un titre par catégorie (plus de préfixe
    « [TECHNIQUE] » répété sur chaque ligne). Catégories dans l'ordre utile au
    mémoire, ordre d'origine conservé à l'intérieur (tri stable). Une exigence
    tient sur une ligne ; « (souhaitée) » seulement quand elle ne l'est pas
    obligatoirement. Chaîne vide s'il n'y en a aucune."""
    triees = sorted(
        compliance_items,
        key=lambda c: _ORDRE_CATEGORIES_EXIGENCES.get(c.category, 5),
    )
    groupes: dict[str, list[str]] = {}
    for item in triees:
        texte = " ".join((item.exigence_text or "").split())
        if not texte:
            continue
        if getattr(item, "priority", None) == "souhaitée":
            texte += " (souhaitée)"
        groupes.setdefault(item.category or "autre", []).append(f"- {texte}")
    blocs = [
        f"{cat.upper()} ({len(lignes)})\n" + "\n".join(lignes)
        for cat, lignes in groupes.items()
    ]
    return "\n\n".join(blocs)


def _rank_references_for_lot(references: list, selected_lot_name: str | None) -> list:
    """Sort references so the ones matching the lot's corps de métier come first.

    A candidate offering façade ITE ought to push its 3 façade references on top,
    not its 12 best-paid plumbing jobs. We bucket references in 3 tiers:
      • TIER 1: lot keywords match the reference's `lot` field
      • TIER 2: same broad family (gros œuvre / second œuvre / VRD …)
      • TIER 3: rest
    Within each tier we sort by year desc, then montant_ht desc.
    """
    if not references:
        return []
    if not selected_lot_name:
        return sorted(
            references,
            key=lambda r: (r.annee or 0, r.montant_ht or 0),
            reverse=True,
        )

    lot_lower = selected_lot_name.lower()
    matched_keywords: list[str] = []
    for keywords, _file in _CORPS_METIER_KEYWORDS:
        if any(kw in lot_lower for kw in keywords):
            matched_keywords = keywords
            break

    tier1, tier2, tier3 = [], [], []
    for r in references:
        ref_lot = (r.lot or "").lower()
        if matched_keywords and any(kw in ref_lot for kw in matched_keywords):
            tier1.append(r)
        elif matched_keywords and any(kw in (r.intitule or "").lower() for kw in matched_keywords):
            tier2.append(r)
        else:
            tier3.append(r)

    def _sort_key(r):
        return (r.annee or 0, r.montant_ht or 0)

    tier1.sort(key=_sort_key, reverse=True)
    tier2.sort(key=_sort_key, reverse=True)
    tier3.sort(key=_sort_key, reverse=True)
    print(
        "[Memoire Generator] References ranked for the lot: "
        f"tier1={len(tier1)} (lot match), tier2={len(tier2)} (intitule match), "
        f"tier3={len(tier3)} (other)",
        flush=True,
    )
    return tier1 + tier2 + tier3


def _load_methodology_reference(selected_lot_name: str | None) -> str:
    """Load the BTP methodology reference matching the lot's corps de métier.

    Returns the combined text of the matching reference file + the transversal
    data (autocontrôles, conditions météo, sécurité). Returns empty string if
    no match or files not found.
    """
    if not selected_lot_name:
        return ""

    lot_lower = selected_lot_name.lower()

    # Find matching reference file
    matched_file: str | None = None
    for keywords, filename in _CORPS_METIER_KEYWORDS:
        if any(kw in lot_lower for kw in keywords):
            matched_file = filename
            break

    if not matched_file:
        return ""

    parts: list[str] = []

    # Load specific corps de métier reference via skill_loader
    content = load_skill_reference(_METHODOLOGY_SKILL, matched_file)
    if content:
        parts.append(content)

    # Load transversal data (autocontrôles, météo, sécurité, déchets)
    transversal = load_skill_reference(_METHODOLOGY_SKILL, "00-transversal.md")
    if transversal:
        parts.append(transversal)

    if not parts:
        return ""

    print(f"[Memoire Generator] Référentiel méthodologie chargé: {matched_file} + 00-transversal.md", flush=True)
    return "\n\n".join(parts)


def _append_reglementaire(dynamic_block: str, reglementaire_block: str | None) -> str:
    """Lot 7 T3 — bloc réglementaire (RAG_ENRICHMENT). None/vide → le prompt
    est retourné STRICTEMENT inchangé (identique à l'octet, testé)."""
    if not reglementaire_block:
        return dynamic_block
    return (
        dynamic_block
        + "\n\n━━━ RÉFÉRENCES RÉGLEMENTAIRES (Code de la commande publique) ━━━\n"
        + reglementaire_block
    )


# ── Extraits du DCE envoyés au mémoire (B2) ──────────────────────────────────
# Décision de Mohamed (25/10/2026) : jamais le tableur brut à l'IA, jamais une
# colonne de prix ou de montant ; la DPGF chiffrée par l'entreprise ne part
# jamais. La DPGF n'entre donc que par la liste de ses ouvrages (lue sans IA,
# services/dpgf_ouvrages.py), à la place qu'avait son texte brut.
# Le cadre de l'acheteur en tête (il est court), puis le CCTP : la méthodologie.
_PRIORITE_DCE = {TYPE_CADRE: -1, "cctp": 0, TYPE_CCP: 0, TYPE_REUNIES: 0, "rc": 1, TYPE_AE: 2, "plan": 4}
_EN_TETES = {TYPE_CADRE: "CADRE DE MÉMOIRE DE L'ACHETEUR", "autre": "DOCUMENT"}
_PRIORITE_OUVRAGES = 3
_MAX_DCE_CHARS = 90_000
_MAX_PAR_PIECE = {TYPE_CADRE: 8_000, "rc": 8_000, "cctp": 55_000, TYPE_CCP: 60_000, TYPE_REUNIES: 68_000}      # réunies : la somme de leurs parts
_MAX_AUTRE_PIECE = 5_000
_MAX_OUVRAGES = 15_000
_MAX_ADDITIF, _MAX_ADDITIFS = 10_000, 20_000


def _additifs_en_tete(docs: list) -> list[str]:
    """Les additifs, avant les pièces qu'ils corrigent, du plus ancien au plus récent ; s'ils sont trop longs, les plus récents."""
    gardes, reste = [], _MAX_ADDITIFS
    for doc in reversed(additifs.dans_l_ordre(d for d in docs if envoyable(d))):
        extrait = doc.extracted_text[:min(_MAX_ADDITIF, reste)]
        reste -= len(extrait)
        gardes += [additifs.entete(doc, docs) + extrait] if extrait else []
    return gardes[::-1]


def texte_dce_pour_memoire(all_docs: list, ouvrages_dpgf: str | None = None) -> str:
    """Extraits du DCE pour le prompt du mémoire, par priorité et dans un budget.

    Jamais : une grille de prix (DPGF, BPU, DQE), un tableur, une pièce remplie
    par l'entreprise."""
    entrees = []   # (priorité, rang, en-tête, texte, plafond)
    for rang, doc in enumerate(all_docs):
        type_ = doc.type or "autre"
        if type_ in TYPES_GRILLES_DE_PRIX or type_ == TYPE_ADDITIF or not envoyable(doc):
            continue
        entrees.append((_PRIORITE_DCE.get(type_, 5), rang, f"=== {_EN_TETES.get(type_, type_.upper())} — {doc.file_name} ===\n",
                        doc.extracted_text, _MAX_PAR_PIECE.get(type_, _MAX_AUTRE_PIECE)))
    if ouvrages_dpgf:
        entrees.append((_PRIORITE_OUVRAGES, -1, "", ouvrages_dpgf, _MAX_OUVRAGES))
    entrees.sort(key=lambda e: (e[0], e[1]))

    parts = _additifs_en_tete(all_docs)
    total = sum(map(len, parts))
    for _priorite, _rang, entete, texte, plafond in entrees:
        reste = _MAX_DCE_CHARS - total
        if reste <= 0:
            break
        extrait = texte[:min(plafond, reste)]
        parts.append(entete + extrait)
        total += len(extrait)
    return "\n\n".join(parts)


def modele_du_segment(segment_key: str) -> str:
    """Le modèle d'une partie : celui du rôle de rédaction, le même pour toutes les parties. Source commune à
    « Refaire cette partie » et à son estimation de coût."""
    return modeles.modele_pour(ROLE_REDACTION)


@dataclass(frozen=True)
class _PromptMemoire:
    stable_skills_block: str
    org_block_text: str
    dynamic_block: str
    regle: object   # RegleDtu


class MemoireGenerator:
    def __init__(self):
        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)

    def _construire_prompt(
        self,
        organization,
        memoire_config,
        project_name: str,
        maitre_ouvrage: str,
        selected_lot_name: str,
        all_docs: list,
        compliance_items: list,
        references: list,
        variables: dict,
        criteres_jugement: list | None = None,
        reference_template_text: str | None = None,
        profile_overrides: dict | None = None,
        reglementaire_block: str | None = None,
        ouvrages_dpgf: str | None = None,
        selected_lot: str | None = None,
        lots_detectes: list | None = None,
        raison_sociale: str | None = None,  # règle de lecture unique (services/raison_sociale) ; jamais organization.name
    ) -> "_PromptMemoire":
        """Le préfixe de tous les appels du mémoire (système + référentiels, profil, bloc du marché).

        Source UNIQUE : la génération complète et « Refaire cette partie » passent par ici, donc le préfixe mis
        en cache est identique à l'octet ; seule la consigne de segment (non cachée) change."""

        # ── 1. Company profile ────────────────────────────────────────────────
        cfg = memoire_config
        company_block = {
            # Jamais `organization.name` : à la création d'un compte il a longtemps reçu le nom de l'utilisateur
            # (décision du 2/11). Sans raison sociale connue, la clé est omise (filtre des clés vides plus bas).
            "nom": (cfg.nom_entreprise if cfg and cfg.nom_entreprise else raison_sociale),
            "siret": organization.siret,
            "adresse": organization.address,
        }

        if cfg:
            company_block.update({
                "date_creation": cfg.date_creation,
                "gerant_nom": cfg.gerant_nom,
                "gerant_titre": cfg.gerant_titre,
                "zone_intervention": cfg.zone_intervention,
                "historique": cfg.historique or organization.historique,
                "activites": cfg.activites or organization.activites,
                "chiffre_affaires": cfg.chiffre_affaires,
                "organigramme_description": cfg.organigramme_description or organization.organigramme,
                "postes_cles": cfg.postes_cles,
                "moyens_informatiques": cfg.moyens_informatiques or organization.moyens_informatiques,
                "vehicules": cfg.vehicules or organization.vehicules,
                "materiel": cfg.materiel or organization.materiel,
                "demarche_qualite": cfg.demarche_qualite,
                "procedure_demarrage": cfg.procedure_demarrage,
                "gestion_securite": cfg.gestion_securite,
                "traitement_dechets": cfg.traitement_dechets,
                "mesures_environnementales": cfg.mesures_environnementales,
                "fournisseurs": cfg.fournisseurs_principaux or organization.fournisseurs,
            })
        else:
            company_block.update({
                "historique": organization.historique,
                "activites": organization.activites,
                "organigramme_description": organization.organigramme,
                "moyens_informatiques": organization.moyens_informatiques,
                "vehicules": organization.vehicules,
                "materiel": organization.materiel,
                "fournisseurs": organization.fournisseurs,
            })

        # C9a — couche override du pre-flight : prime sur cfg et organization,
        # LOCALE à ce mémoire (le profil org n'est jamais modifié ici).
        if profile_overrides:
            company_block.update({
                k: v for k, v in profile_overrides.items() if v is not None
            })

        # Les clés vides (None, "", [], {}) ne partent pas : elles n'apportent rien au modèle et gonflent le
        # préfixe mis en cache (constat § 6.5 de l'étude du 1er/11). Le reste du branchement (team_members,
        # adresse et maître d'œuvre des références, champs 0029) est une tranche d'après Ozcan.
        company_block = {k: v for k, v in company_block.items() if v not in (None, "", [], {})}

        # ── 2. References — sorted by relevance to the lot, then by year ──────
        # The acheteur public scores higher when a candidate proves it has done
        # similar projects. Façade reference for a façade lot beats a generic
        # one by year alone. We do NOT drop unrelated references — Claude will
        # still see them as fallbacks — but we put the matching ones first.
        sorted_refs = _rank_references_for_lot(references, selected_lot_name)
        ref_list = [
            {
                "intitule": r.intitule,
                # Un client particulier n'entre dans le prompt que par ses initiales, sauf accord coché (RGPD, 0031).
                "maitre_ouvrage": nom_du_client(r) or None,
                "lot": r.lot,
                "montant_ht": r.montant_ht,
                "annee": r.annee,
                "description": getattr(r, "description", None),
            }
            for r in sorted_refs[:35]
        ]

        # ── 3. DCE text (priority: CCTP first — critical for méthodologie) ─────
        dce_text = texte_dce_pour_memoire(all_docs, ouvrages_dpgf)

        # ── 4. Compliance summary ─────────────────────────────────────────────
        # Toutes les exigences du lot (le routeur fournit communes + propres au
        # lot) : plus de plafond à 80. Forme compacte, voir _exigences_compactes.
        compliance_summary = _exigences_compactes(compliance_items)

        # ── 5. Critères de jugement block ─────────────────────────────────────
        criteres_block = ""
        if criteres_jugement:
            def _poids(critere) -> float:
                return critere.get("poids") or 0          # un règlement peut les classer sans les pondérer

            def _ligne(critere) -> str:
                return critere["nom"] + (f" : {critere['poids']}%" if _poids(critere) else "")
            lines = ["CRITÈRES D'ÉVALUATION DES OFFRES " + ("(pondérations réelles du RC) :" if any(map(_poids, criteres_jugement)) else
                                                            "(dans l'ordre du RC, qui ne donne aucune pondération) :")]
            for c in criteres_jugement:
                lines.append(f"- {_ligne(c)}")
                for sc in c.get("sous_criteres") or []:
                    lines.append(f"    • {_ligne(sc)}")
            tech = next((c for c in criteres_jugement if _poids(c) >= 40 and c.get("sous_criteres")), None)
            top_sc = max(tech["sous_criteres"], key=_poids) if tech else None
            if top_sc and _poids(top_sc):
                lines.append(f"\n⚡ INSISTE PARTICULIÈREMENT sur '{top_sc['nom']}' ({top_sc['poids']}%) — c'est le sous-critère le mieux pondéré.")
            criteres_block = "\n".join(lines)

        # ── 6. Build STABLE blocks (cached) — same across all calls of an org ─
        methodology_ref = _load_methodology_reference(selected_lot_name)
        memoire_skills, _ = _build_memoire_skills(has_references=len(references) > 0)

        # Each big stable text becomes its own block with cache_control on the
        # last one of the group (Anthropic caches the prefix up to that block).
        stable_skills_block = ""
        if memoire_skills:
            stable_skills_block += (
                "━━━ RÉFÉRENTIELS COMPLÉMENTAIRES (expertise mémoire BTP) ━━━\n"
                "Expertise complémentaire sur la notation des offres et les techniques "
                "de rédaction gagnantes. Utilise ces conseils pour maximiser la note.\n\n"
                f"{memoire_skills}\n\n"
            )
        if methodology_ref:
            stable_skills_block += (
                "━━━ RÉFÉRENTIEL MÉTHODOLOGIE BTP (corps de métier détecté depuis le lot) ━━━\n"
                "Utilise ce référentiel technique comme base pour rédiger la PARTIE C (méthodologie). "
                "Il contient les tolérances, les étapes détaillées, les autocontrôles et les "
                "erreurs fréquentes du corps de métier ; les numéros de DTU qu'il mentionne "
                "ne sont citables que s'ils figurent dans la LISTE DES DTU AUTORISÉS du message. "
                "ADAPTE ce contenu au CCTP spécifique du marché — ne recopie pas tel quel.\n\n"
                f"{methodology_ref}\n\n"
            )

        org_block_text = (
            "━━━ PROFIL ENTREPRISE (memoire_config) ━━━\n"
            f"{json.dumps(company_block, ensure_ascii=False, indent=2)}\n\n"
            + ("" if company_block.get("nom") else _CONSIGNE_SANS_RAISON_SOCIALE)
            + "━━━ RÉFÉRENCES CHANTIERS ━━━\n"
            + f"{json.dumps(ref_list, ensure_ascii=False, indent=2)}\n"
        )

        # ── 7. Build DYNAMIC block (uncached — varies per AO) ────────────────
        # DTU autorisés : lus sans IA dans le CCTP du lot et les pièces communes.
        # Dans le bloc VARIABLE, jamais dans le préfixe stable (cache par modèle).
        # Pièces du lot 00 : seuls les articles rattachés au lot comptent (décision du 27/10).
        # Même règle que la réécriture de paragraphe (regle_dtu, décision du 27/10).
        regle = regle_dtu(all_docs, selected_lot, selected_lot_name,
                          lots_detectes=lots_detectes, deja_filtre=True)
        liste_dtu = regle.consigne()
        dynamic_block = (
            f"MARCHÉ : {project_name}\n"
            f"MAÎTRE D'OUVRAGE : {maitre_ouvrage or 'Non renseigné'}\n"
            f"TYPE DE LOT : {selected_lot_name or 'Non renseigné'}\n\n"
            f"CONSIGNE LONGUEUR : {_DETAIL_INSTRUCTION}\n\n"
            f"━━━ VARIABLES CHANTIER ━━━\n"
            f"{json.dumps(variables, ensure_ascii=False, indent=2)}\n\n"
            + (f"━━━ CRITÈRES DE JUGEMENT ━━━\n{criteres_block}\n\n" if criteres_block else "")
            + (f"━━━ EXIGENCES DCE (compliance matrix) ━━━\n{compliance_summary}\n\n" if compliance_summary else "")
            + f"{liste_dtu}\n\n"
            + f"━━━ DOCUMENTS DCE ━━━\n{dce_text}"
        )

        if reference_template_text:
            dynamic_block += (
                "\n\n━━━ MÉMOIRE DE RÉFÉRENCE (style et structure à reproduire) ━━━\n"
                "Voici un extrait d'un mémoire technique précédent de l'entreprise. "
                "Adapte le style, le ton, le niveau de détail et la structure à cet exemple. "
                "Ne copie PAS le contenu — adapte uniquement le style.\n\n"
                f"{reference_template_text[:10_000]}"
            )

        # Lot 7 T3 — enrichissement réglementaire (flag RAG_ENRICHMENT).
        # None (flag off / retrieve indisponible) → prompt inchangé À L'OCTET.
        dynamic_block = _append_reglementaire(dynamic_block, reglementaire_block)

        return _PromptMemoire(stable_skills_block, org_block_text, dynamic_block, regle)

    async def generate(
        self,
        organization,           # Organization ORM object
        memoire_config,         # MemoireConfig ORM object or None
        project_name: str,
        maitre_ouvrage: str,
        selected_lot_name: str,  # e.g. "Lot 05 — Revêtement de Façade + ITE"
        all_docs: list,         # list of ProjectDocument objects
        compliance_items: list, # list of ComplianceItem objects
        references: list,       # list of Reference objects
        variables: dict,
        criteres_jugement: list | None = None,
        reference_template_text: str | None = None,  # text from imported mémoire
        project_id: str | None = None,
        profile_overrides: dict | None = None,  # C9a — overrides locaux du pre-flight
        reglementaire_block: str | None = None,  # Lot 7 T3 — RAG_ENRICHMENT
        ouvrages_dpgf: str | None = None,  # B2 — ouvrages du lot, lus sans IA dans la DPGF
        selected_lot: str | None = None,   # « lot5 » : sert au rattachement des articles du lot 00
        lots_detectes: list | None = None,  # lots du projet [{id, nom}] (désignations des autres lots)
        raison_sociale: str | None = None,  # règle de lecture unique (services/raison_sociale) ; jamais organization.name
        plan: list[dict] | None = None,  # B3 — le plan suivi (services/plan_dossier.plan_de_la_redaction) ; None = modèle d'origine
    ) -> dict:
        """Generate a complete mémoire technique (modèle du rôle de rédaction).

        Cost optimisation — prompt caching: the *stable* parts of every call
        (system prompt, BTP skills, methodology references, company profile,
        chantiers references) are tagged with `cache_control=ephemeral` so
        Anthropic only bills the cached-read price (~10 % of the input price)
        on subsequent calls within the 5 min TTL.

        Result on a typical mémoire:
          • 1st generation of an org : full price (~80k input tokens)
          • subsequent generations : ~70k tokens cached (90 % discount) +
            ~10k uncached → ~5x cost reduction.
        """

        prompt = self._construire_prompt(
            organization, memoire_config, project_name, maitre_ouvrage, selected_lot_name, all_docs,
            compliance_items, references, variables, criteres_jugement, reference_template_text,
            profile_overrides, reglementaire_block, ouvrages_dpgf, selected_lot, lots_detectes,
            raison_sociale)

        # ── 8. Génération : le préambule SEUL, puis les autres appels EN PARALLÈLE ──
        # Évite la troncature du monobloc. Le préambule écrit le prompt cache du préfixe
        # stable (système + skills + profil + DCE) ; les parties partent ensuite
        # ensemble et le relisent (cache_read). Même schéma que l'analyse
        # (dce_analyzer : 1re tranche seule, puis parallèle borné).
        # Durée ≈ préambule + le plus long des autres appels, au lieu de la somme.
        a_faire = appels_du_memoire(plan)
        modele_redaction = modeles.modele_pour(ROLE_REDACTION)
        meta: dict = {
            "mode": "chapitres-parallele" if plan and plan[0].get("chapitre") else "per-partie-parallele",
            "default_model": modele_redaction,
            "models": {appel.segment: modele_redaction for appel in a_faire},
            "segments": [],
            "warnings": [],
        }
        print(f"[Memoire Generator] {len(a_faire)} appels, modèle {modele_redaction}", flush=True)
        avancement = _AvancementSegments(project_id, [appel.poids for appel in a_faire])

        async def _lancer(i: int) -> tuple[dict[str, str], dict]:
            appel = a_faire[i]
            try:
                resultat = await asyncio.to_thread(self._appeler, prompt, appel, avancement.rappel(i))
            except anthropic.AuthenticationError:
                raise
            except Exception as e:  # noqa: BLE001 — ne jamais perdre les bonnes parties
                logger.error("Appel '%s' échoué (placeholders conservés) : %s", appel.segment, motif(e))
                resultat = ({}, {"segment": appel.segment, "sections": list(appel.sections), "model": modele_redaction, "error": motif(e)})
            avancement.rappel(i)(1.0)
            return resultat

        t_gen = time.monotonic()
        resultats = [await _lancer(0)]
        resultats += await asyncio.gather(*(_lancer(i) for i in range(1, len(a_faire))))
        print(f"[TIMING] Mémoire : {len(resultats)} appels en {time.monotonic() - t_gen:.1f}s "
              f"(le 1er seul, puis {len(resultats) - 1} en parallèle)", flush=True)

        # Le contrat de sortie est toujours entier : {preambule, partie_a, partie_b, partie_c}.
        assembled: dict = {PREAMBULE: "", **{partie: {} for partie in MODELE}}
        for appel, (textes, seg_meta) in zip(a_faire, resultats):
            meta["segments"].append(seg_meta)
            meta["warnings"] += [section for section in appel.sections if section not in textes]
            for section in appel.sections:
                texte = textes.get(section, f"[SECTION À RÉGÉNÉRER : {section}]")
                partie, _, cle = section.partition(".")
                if cle:
                    assembled[partie][cle] = texte
                else:
                    assembled[partie] = texte

        if meta["warnings"]:
            logger.warning(
                f"Mémoire généré avec {len(meta['warnings'])} section(s) à régénérer: "
                f"{meta['warnings']}"
            )
            print(
                f"[Memoire Generator] ⚠ {len(meta['warnings'])} section(s) manquante(s): "
                f"{meta['warnings']}",
                flush=True,
            )
        else:
            print(f"[Memoire Generator] ✅ {sum(len(a.sections) for a in a_faire)} sections générées (aucune troncature)", flush=True)

        if project_id:
            _safe_update_progress(project_id, 0.99)
        # Garde-fou déterministe : tout DTU cité hors de la liste autorisée est retiré
        # du texte (jamais remplacé par un autre). Trace = numéros seulement.
        meta["dtu"] = prompt.regle.garde_contenu(assembled)
        if meta["dtu"]["retraits"]:
            print(f"[Memoire Generator] Garde-fou DTU : {meta['dtu']['retraits']} citation(s) retirée(s) "
                  f"({', '.join(meta['dtu']['retires'])})", flush=True)
        assembled["_generation_meta"] = meta
        if plan:
            assembled["_plan"] = plan_range(plan)      # clé technique (« _ »), ignorée comme _generation_meta
        return assembled

    async def refaire_section(
        self,
        part: str,
        cle: str,
        project_id: str | None = None,
        plan: list[dict] | None = None,    # le plan du mémoire (structure_memoire.plan_redige) ; None ou partie absente = comme avant
        **contexte,
    ) -> tuple[str, dict]:
        """« Refaire cette partie » : régénère UNE sous-section, rien d'autre.

        Même construction que `generate` (`_construire_prompt`, même préfixe mis en cache, même modèle) ; seule la
        consigne, non cachée, est limitée à cette sous-section. Retourne (texte, méta de l'appel).
        Lève `appels.ReponseIllisible` si le modèle ne rend rien pour elle ; ne touche jamais au reste du mémoire."""
        appel = appel_pour_refaire(part, cle, plan)
        prompt = self._construire_prompt(**contexte)

        def maj(local: float) -> None:
            if project_id:
                _safe_update_progress(project_id, min(0.02 + local * 0.96, 0.99))

        textes, meta = await asyncio.to_thread(self._appeler, prompt, appel, maj, f"memoire_refaire_{part}_{cle}")
        # Même garde-fou DTU que la génération : une citation hors de la liste autorisée est retirée.
        contenu = {part: {cle: textes[f"{part}.{cle}"]}}
        meta["dtu"] = prompt.regle.garde_contenu(contenu)
        return contenu[part][cle], meta

    def _appeler(self, prompt: _PromptMemoire, appel: Appel, avancer: Callable[[float], None] = lambda fait: None,
                 etape: str | None = None) -> tuple[dict[str, str], dict]:
        """Un appel en flux, avec le modèle du rôle de rédaction. Retourne (les sections que donne la réponse, méta de l'appel).

        Une réponse coupée est lue jusqu'où elle va (l'appelant remplit ce qui manque) ; une réponse qui ne donne aucune
        des sections demandées, déclinée ou une panne passe par les essais de `services/ai/appels.py`, puis lève.

        Prompt caching : le préfixe stable (système + skills + profil + bloc DCE dynamique) est IDENTIQUE pour tous les
        appels et marqué ephemeral. Le cache est lié AU MODÈLE : le 1er appel l'écrit (seul), les suivants le relisent
        (cache_read) ; changer de modèle force un nouveau write. Seule la consigne varie (non cachée).
        """
        # System: prompt complet + skills (cachés). Le schéma global du prompt
        # reste en cache ; la consigne de l'appel (user, non cachée) le scope.
        cache = {"cache_control": {"type": "ephemeral"}}
        systeme = [{"type": "text", "text": texte} for texte in (MEMOIRE_GENERATION_SYSTEM, prompt.stable_skills_block) if texte]
        systeme[-1].update(cache)
        # User: org-stable + bloc DCE dynamique CACHÉS (identiques pour chaque
        # appel) ; seule la consigne (dernière, non cachée) varie.
        message = [
            {"type": "text", "text": prompt.org_block_text, **cache},
            {"type": "text", "text": prompt.dynamic_block, **cache},
            {"type": "text", "text": appel.consigne},
        ]
        reponse = appels.en_flux(
            self.client, ROLE_REDACTION, systeme=systeme, message=message, sortie=SORTIE_MAX, etape=etape or f"memoire_{appel.segment}",
            au_fil=lambda recus: avancer(min(recus / appel.poids, 1.0)), lisible=lambda texte: bool(appel.lire(texte)))
        meta: dict = {
            "segment": appel.segment, "sections": list(appel.sections), "model": reponse.modele,
            "stop_reason": reponse.arret,
            "elapsed_s": round(reponse.duree_s, 1),
            "chars": len(reponse.texte),
            "input_tokens": reponse.usage["input_tokens"],
            "cache_read": reponse.usage["cache_read_input_tokens"],
            "cache_write": reponse.usage["cache_creation_input_tokens"],
            "output_tokens": reponse.usage["output_tokens"],
        }
        print(f"[TIMING] Appel '{appel.segment}' [{reponse.modele}]: {reponse.duree_s:.1f}s, {len(reponse.texte)} chars, "
              f"stop_reason={reponse.arret}", flush=True)
        if reponse.arret == "max_tokens":
            meta["truncated"] = True
            print(f"[Memoire Generator] ⚠ Appel '{appel.segment}' TRONQUÉ (stop_reason=max_tokens) : à découper plus finement", flush=True)
        return appel.lire(reponse.texte), meta
