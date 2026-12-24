"""Analyse DCE — moteur d'extraction des exigences d'un dossier de consultation.

Orchestre l'analyse IA (modèles des rôles d'analyse) du DCE : classification des pièces, extraction
des exigences administratives/techniques/critères, détection des pièges, synthèse.
Applique le chunking anti-troncature (CCAP/CCTP entiers + dedup) pour ne pas amputer
les gros documents. Skills domaine chargés depuis `ai_skills/` via `skill_loader`.
"""
import json
import re
import asyncio
import time
from collections.abc import Collection
from itertools import zip_longest
from typing import Optional

import anthropic
from json_repair import repair_json
from pydantic import ValidationError
from config import get_settings
from services.jetons import ligne_jetons, ligne_jetons_interrompu, transmettre  # transmettre : la collecte des jetons suit les fils (S-01)
from services import garde_cout  # 1c — plafond de coût du run, vérifié avant chaque appel
from services.additifs import lire_entete
from schemas.compliance import RequirementFromAI
from schemas.marche import chiffre, criteres_lus, faits_lus
from .prompts import DCE_ANALYSIS_SYSTEM, DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM
from services.skill_loader import load_skill, load_skill_section
from services.ai import modeles
from services.journaux import mot_cle
import logging

logger = logging.getLogger(__name__)

# Rôles du modèle (config/modeles_ia.py) : passe 1 = pièces administratives, passe 2 = pièces techniques (communes et
# propres à chaque lot). Transmis explicitement de l'appelant jusqu'à `_sync_call`.
ROLE_PASSE_1 = "MODELE_ANALYSE_FIN"
ROLE_PASSE_2 = "MODELE_ANALYSE_RAPIDE"
settings = get_settings()


def _safe_update_progress(project_id: str, ratio: float, detail: str | None = None) -> None:
    """Best-effort publish of a real progress signal. Never raises so
    pipeline_tracker / progress_bus failures can't break the AI call."""
    try:
        from services import pipeline_tracker
        pipeline_tracker.update_step_progress(project_id, ratio, detail=detail)
    except Exception:
        pass


class ClaudeRateLimitError(Exception):
    """Raised when Anthropic's API stays rate-limited after our retries.
    The router turns this into a 503 (Service Unavailable) with Retry-After
    rather than a confusing 500."""


class ClaudeAuthenticationError(Exception):
    """B9 — clé API refusée (révoquée, invalide), sans SYNORIX_ANALYSE_DEMO :
    l'analyse échoue proprement et l'unité est rendue. Jamais de jeu de
    démonstration renvoyé comme une vraie analyse."""

# ── Mapping lot keywords → DTU section headers in normes-dtu-btp ────────────
_DTU_SECTION_KEYWORDS: list[tuple[list[str], str]] = [
    (["façade", "facade", "ravalement", "bardage", "enduit ext"],
     "Façades / Ravalement"),
    (["ite", "isolation ext", "isolation thermique"],
     "Isolation thermique / ITE"),
    (["gros œuvre", "gros oeuvre", "maçonnerie", "maconnerie", "béton", "beton", "fondation", "structure"],
     "Gros œuvre / Maçonnerie"),
    (["peinture", "revêtement", "revetement", "sol souple", "papier peint", "enduit int", "carrelage"],
     "Peinture / Revêtements"),
    (["électricité", "electricite", "electricité", "electrique", "électrique", "courant", "cfo", "cfa"],
     "Électricité"),
    (["vrd", "voirie", "assainissement", "réseaux divers", "enrobé", "enrobe", "terrassement"],
     "VRD"),
    (["plomberie", "sanitaire"],
     "Plomberie / Sanitaire"),
    (["chauffage", "cvc", "ventilation", "climatisation"],
     "Chauffage / Climatisation"),
    (["étanchéité", "etancheite", "couverture", "toiture", "terrasse"],
     "Couverture"),
    (["menuiserie", "fenêtre", "fenetre", "porte ext", "baie", "volet", "fermeture"],
     "Menuiserie / Fermeture"),
    (["charpente", "bois", "ossature bois"],
     "Charpente / Structure bois"),
    (["plâtrerie", "platrerie", "cloison", "placo", "plâtre", "platre"],
     "Plâtrerie / Cloisons"),
]

# Skills always loaded for DCE analysis
_ALWAYS_LOAD_DCE = ["analyse-dce-expert", "reglementation-marches-publics", "pieges-dce-detecteur"]


def _build_dce_skills(selected_lot_name: str | None = None) -> tuple[str, list[str]]:
    """Build DCE skills supplement per-call, loading only relevant DTU sections.

    Returns (combined_text, list_of_skill_names_loaded).
    """
    skills_loaded: list[str] = []
    parts: list[str] = []

    # Always load core skills
    for name in _ALWAYS_LOAD_DCE:
        content = load_skill(name)
        if content:
            parts.append(f"━━━ RÉFÉRENTIEL : {name} ━━━\n{content}")
            skills_loaded.append(name)

    # Conditionally load normes-dtu-btp sections matching the lot
    if selected_lot_name:
        lot_lower = selected_lot_name.lower()
        dtu_sections: list[str] = []
        matched_names: list[str] = []
        seen: set[str] = set()
        for keywords, section_header in _DTU_SECTION_KEYWORDS:
            if section_header in seen:
                continue
            if any(kw in lot_lower for kw in keywords):
                section = load_skill_section("normes-dtu-btp", section_header)
                if section:
                    dtu_sections.append(section)
                    matched_names.append(section_header)
                    seen.add(section_header)

        # Always include transversal regulations when loading partial DTU
        transversal = load_skill_section("normes-dtu-btp", "Réglementation transversale")
        if transversal:
            dtu_sections.append(transversal)

        if dtu_sections:
            dtu_text = "\n\n".join(dtu_sections)
            parts.append(f"━━━ RÉFÉRENTIEL : normes-dtu-btp (sections pertinentes) ━━━\n{dtu_text}")
            skills_loaded.append(f"normes-dtu-btp[{', '.join(matched_names)}]")
        else:
            # No match found → load full DTU as fallback
            content = load_skill("normes-dtu-btp")
            if content:
                parts.append(f"━━━ RÉFÉRENTIEL : normes-dtu-btp ━━━\n{content}")
                skills_loaded.append("normes-dtu-btp")
    else:
        # No lot specified → load full DTU
        content = load_skill("normes-dtu-btp")
        if content:
            parts.append(f"━━━ RÉFÉRENTIEL : normes-dtu-btp ━━━\n{content}")
            skills_loaded.append("normes-dtu-btp")

    combined = "\n\n".join(parts)
    total_chars = len(combined)
    logger.info(f"Skills chargés : {skills_loaded} — {total_chars:,} chars")
    print(f"[DCE Analyzer] Skills chargés : {skills_loaded} — {total_chars:,} chars", flush=True)
    return combined, skills_loaded

_PLACEHOLDER_KEY = "sk-ant-placeholder"

_DEMO_CRITERES = [
    {"nom": "Prix", "poids": 60, "sous_criteres": []},
    {"nom": "Valeur technique", "poids": 40, "sous_criteres": [
        {"nom": "Méthodologie d'exécution", "poids": 20},
        {"nom": "Moyens humains et matériels", "poids": 10},
        {"nom": "Planning", "poids": 10},
    ]},
]

_DEMO_INFOS_MARCHE = {
    "objet": "Rénovation bâtiment administratif Mairie",
    "maitre_ouvrage": "Commune Test",
    "maitre_oeuvre": None,
    "lots": ["Lot unique"],
    "date_limite_reponse": None,
    "duree_marche": "8 semaines",
    "montant_estime": None,
    "type_procedure": "procédure adaptée",
}

_DEMO_REQUIREMENTS = [
    {
        "exigence": "Fournir une attestation de régularité fiscale datant de moins de 6 mois",
        "source_document": "RC", "source_page": 4,
        "source_excerpt": "Le candidat devra fournir une attestation fiscale datant de moins de 6 mois",
        "category": "candidature", "priority": "obligatoire",
    },
]

_DEMO_RESULT = {
    "requirements": _DEMO_REQUIREMENTS,
    "criteres_jugement": _DEMO_CRITERES,
    "infos_marche": _DEMO_INFOS_MARCHE,
}


# ── Chunking (Option A — corrige la troncature 30k SANS perte) ───────────────
# Taille d'une tranche envoyée au modèle. Choisie < plafond de SORTIE
# (max_tokens=16384 ≈ ~55k chars JSON) pour qu'une tranche dense ne tronque pas
# la réponse, et assez grande pour éviter un chunking inutile sur les docs courts.
_CHUNK_CHARS = 40_000
_CHUNK_OVERLAP = 1_500   # recouvrement : évite de couper une exigence à la frontière


def _split_into_chunks(text: str, max_chars: int = _CHUNK_CHARS, overlap: int = _CHUNK_OVERLAP) -> list[str]:
    """Découpe `text` en tranches <= max_chars, coupées sur une frontière propre
    (double saut de ligne > saut de ligne > espace), avec recouvrement.

    Garantit la couverture de 100 % du texte (aucun caractère perdu). Pur et
    déterministe → testé unitairement sans aucun appel API.
    """
    text = text or ""
    if len(text) <= max_chars:
        return [text] if text.strip() else []
    chunks: list[str] = []
    start, n = 0, len(text)
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            window = text[start:end]
            cut = window.rfind("\n\n")
            if cut < max_chars // 2:
                cut = window.rfind("\n")
            if cut < max_chars // 2:
                cut = window.rfind(" ")
            if cut > 0:
                end = start + cut
        piece = text[start:end]
        if piece.strip():
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def _split_segments(text: str) -> list[tuple[str, str]]:
    """Sépare un texte de passe en segments par document, en repérant les
    en-têtes '=== TYPE — fichier ==='. Retourne [(header, body), ...].

    Permet de chunker CHAQUE document séparément et de ré-injecter son en-tête
    dans chaque tranche → l'attribution source_document reste correcte même au
    milieu d'un gros document. Pur → testé unitairement.
    """
    segments: list[tuple[str, str]] = []
    cur_header, cur_body = "", []
    for ln in (text or "").split("\n"):
        stripped = ln.strip()
        if stripped.startswith("=== ") and stripped.endswith("==="):
            if cur_header or cur_body:
                segments.append((cur_header, "\n".join(cur_body)))
            cur_header, cur_body = ln, []
        else:
            cur_body.append(ln)
    if cur_header or cur_body:
        segments.append((cur_header, "\n".join(cur_body)))
    return segments


def _dedup_requirements(reqs: list[dict]) -> list[dict]:
    """Déduplique par texte d'exigence normalisé (casse/espaces), en gardant la
    première occurrence (ordre stable). Élimine les doublons nés du recouvrement
    entre tranches. Pur → testé unitairement.
    """
    seen: set[str] = set()
    out: list[dict] = []
    for r in reqs:
        if not isinstance(r, dict):
            continue
        key = re.sub(r"\s+", " ", (r.get("exigence") or "").strip().lower())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def _contenu_utilisateur(dce_text: str, suffixe: str = "") -> list[dict]:
    """Message utilisateur d'un appel d'analyse.

    Sans suffixe : un seul bloc, comme avant. Avec suffixe (pièces communes à
    tous les lots, décision du 26/10) : le bloc du document vient d'abord, marqué
    pour le cache, et l'en-tête du lot ensuite. Le préfixe système + document est
    alors identique pour tous les lots : le premier lot écrit le cache, les
    suivants le lisent au dixième du prix."""
    texte = f"Voici les documents DCE à analyser :\n\n{dce_text}"
    if not suffixe:
        return [{"type": "text", "text": texte}]
    return [{"type": "text", "text": texte, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": suffixe}]


def _build_call_texts(pass_text: str) -> list[str]:
    """Transforme le texte d'une passe en liste de textes d'appels modèle :
    chaque document est chunké, et l'en-tête du document est ré-injecté en tête
    de chaque tranche. Pur → testé unitairement.
    """
    call_texts: list[str] = []
    for header, body in _split_segments(pass_text):
        pieces = _split_into_chunks(body) or ([body] if body.strip() else [])
        for piece in pieces:
            call_texts.append(f"{header}\n{piece}" if header else piece)
    return call_texts


ENTETE_CCAP = "=== CCAP"         # le début de l'en-tête d'un CCAP, seul ou réuni au CCTP, dans le texte d'une passe (`_entete`, routers/analysis.py)
# Ce que fixe le contrat : le CCAP l'emporte sur le règlement, qui le rappelle parfois.
_DU_CONTRAT = frozenset({"conditions_paiement", "penalites_retard", "retenue_garantie_pct", "caution_remplacante", "conditions_sous_traitance",
                         "assurances_specifiques"})
# « Voir CCAP », que dit une pièce, cède à « 1/3000 par jour », que dit une autre.
_CHIFFRES = frozenset({"date_limite_reponse", "date_limite_questions", "duree_marche", "montant_estime", "penalites_retard"})


def _dit(valeur) -> bool:
    """« false » est une réponse ; un zéro (« avance : 0 % ») vient d'une partie qui n'en parle pas."""
    return valeur is False or bool(valeur)


def _completer(lectures: list[dict]) -> Optional[dict]:
    """La première valeur dite de chaque élément d'un fait ; None si aucune ne l'est."""
    complet = {cle: next((lu[cle] for lu in lectures if _dit(lu.get(cle))), None) for lu in lectures for cle in lu}
    return complet if any(map(_dit, complet.values())) else None


def _visite(lectures: list[dict]) -> Optional[dict]:
    """Obligatoire dès qu'une partie la dit telle : la manquer fait écarter l'offre. La passe 1 demande « true ou false » : « false » sans un
    mot de plus vient d'une partie qui ne parle d'aucune visite."""
    dites = [v for v in lectures if v.get("obligatoire") or v.get("details") or v.get("date")]
    obligatoires = [v for v in dites if v.get("obligatoire")]
    return _completer(sorted(obligatoires or dites, key=lambda v: not v.get("date")))      # celle qui donne le jour d'abord


def fusionner_infos_marche(infos_par_tranche: list, du_ccap: Collection[int] = ()) -> dict:
    """Les faits du marché, réunis de ce que l'IA a lu dans chaque partie du dossier : une pièce, ou un morceau d'une longue pièce.
    `du_ccap` : le rang des parties tirées du CCAP.

    Chaque partie est lue à part et presque aucune ne parle de tout : celle qui ne dit rien d'un fait ne cache pas celle qui le dit. De deux
    qui le disent, la première l'emporte (le règlement est lu avant le CCAP, l'acte d'engagement en dernier), sauf pour ce que fixe le contrat.
    Les assurances demandées et les questions à l'acheteur s'ajoutent.

    `lieu_execution` doit encore passer le contrôle sans IA (extrait retrouvé dans le RC ou le CCAP), que seule la finalisation peut faire :
    elle a les pièces. Toutes les propositions sont donc gardées sous `lieu_execution_candidats` ; `controler_infos_marche` retient la
    première qui passe et retire cette clé."""
    parties = [partie or {} for partie in infos_par_tranche]
    ccap_d_abord = sorted(range(len(parties)), key=lambda i: i not in du_ccap)
    dits = {}
    for fait in dict.fromkeys(fait for partie in parties for fait in partie):
        rangs = ccap_d_abord if fait in _DU_CONTRAT else range(len(parties))
        if valeurs := [parties[i][fait] for i in rangs if _dit(parties[i].get(fait))]:
            dits[fait] = valeurs

    infos = {fait: valeurs[0] for fait, valeurs in dits.items()}
    infos |= {fait: next(filter(chiffre, dits[fait]), infos[fait]) for fait in _CHIFFRES & dits.keys()}
    if "visite_site" in dits:
        infos["visite_site"] = _visite(dits["visite_site"])
    if "conditions_paiement" in dits:
        infos["conditions_paiement"] = _completer(dits["conditions_paiement"])
    if "assurances_specifiques" in dits:
        infos["assurances_specifiques"] = list({" ".join(a.lower().split()): a for liste in dits["assurances_specifiques"] for a in liste}.values())
    if len(dits.get("lieu_execution", [])) > 1:
        infos["lieu_execution_candidats"] = dits["lieu_execution"]
    questions = [partie["points_a_eclaircir"] for partie in parties if isinstance(partie.get("points_a_eclaircir"), list)]
    if questions:                                                                  # huit en tout, prises tour à tour dans chaque partie
        from services.points_eclaircir import fusionner
        infos["points_a_eclaircir"] = fusionner([q for rang in zip_longest(*questions) for q in rang if q])
    return {fait: valeur for fait, valeur in infos.items() if valeur is not None}


def _grille(grilles: list[list]) -> list:
    """La première grille de critères où chacun a son poids ; à défaut la première : des pages les citent sans les pondérer."""
    dites = [grille for grille in grilles if grille]
    return next((grille for grille in dites if all(c.get("poids") for c in grille)), dites[0] if dites else [])


class DCEAnalyzer:
    def __init__(self):
        key = settings.ANTHROPIC_API_KEY
        # B9 — jeu de démonstration seulement sur drapeau explicite
        # (SYNORIX_ANALYSE_DEMO=1, désactivé par défaut, indépendant de DEBUG) :
        # sinon une clé absente ou d'exemple échoue (401) au lieu de produire
        # une analyse factice.
        self._demo_mode = settings.SYNORIX_ANALYSE_DEMO and (
            not key or key == _PLACEHOLDER_KEY or key.startswith("sk-ant-placeholder"))
        if not self._demo_mode:
            self.client = anthropic.Anthropic(
                api_key=key,
                timeout=300.0,
            )

    # ── Public API — 2-pass analysis ─────────────────────────────────────────

    async def extract_full_analysis_multi_pass(
        self,
        pass1_text: str,
        pass2_text: str | None,
        lot_header: str = "",
        selected_lot_name: str | None = None,
        on_pass1_done: callable = None,
        on_pass1_results: callable = None,  # reçoit le dict passe 1 (persistance fil de l'eau)
        project_id: str | None = None,
    ) -> dict:
        """Two-pass analysis: admin docs (RC+CCAP) then technical docs (CCTP+DPGF).
        Each call is <30K chars → response <60s → no WSL2 timeout."""
        if self._demo_mode:
            return _DEMO_RESULT

        # Build skills supplement once for both passes (context-aware)
        skills_ref, _ = _build_dce_skills(selected_lot_name)

        # ── Pass 1: RC + CCAP (administrative) — chunké si volumineux ────────
        result1 = await asyncio.to_thread(
            self._run_pass_chunked, pass1_text, DCE_PASS1_SYSTEM, "passe1-admin",
            skills_ref, project_id, lot_header, "Analyse des pièces administratives",
        )

        # Notify caller that pass 1 is done (for progress tracking +
        # persistance fil de l'eau des exigences de la passe 1)
        if on_pass1_done:
            on_pass1_done()
        if on_pass1_results:
            try:
                on_pass1_results(result1)
            except Exception:
                logger.warning("on_pass1_results a échoué (non bloquant)", exc_info=True)

        # ── Pass 2: CCTP + DPGF (technical) — chunké si volumineux ──────────
        result2 = {"requirements": []}
        if pass2_text:
            result2 = await asyncio.to_thread(
                self._run_pass_chunked, pass2_text, DCE_PASS2_SYSTEM, "passe2-technique",
                skills_ref, project_id, lot_header, "Analyse des pièces techniques",
                role=ROLE_PASSE_2,
            )

        # ── Merge results ────────────────────────────────────────────────────
        reqs = result1.get("requirements", []) + result2.get("requirements", [])
        partial = result1.get("partial_analysis") or result2.get("partial_analysis")

        if len(reqs) < 15 and len(reqs) > 0:
            logger.warning(f"Seulement {len(reqs)} exigences au total (attendu 40-80+)")
            print(f"[DCE Analyzer] ⚠ Faible nombre d'exigences total: {len(reqs)}", flush=True)

        p1_count = len(result1.get("requirements", []))
        p2_count = len(result2.get("requirements", []))
        print(
            f"[DCE Analyzer] TOTAL: {len(reqs)} exigences "
            f"(passe1: {p1_count}, passe2: {p2_count})",
            flush=True,
        )

        output = {
            "requirements": reqs,
            "criteres_jugement": result1.get("criteres_jugement", []),
            "infos_marche": result1.get("infos_marche", {}),
        }
        if partial:
            output["partial_analysis"] = True
        if len(reqs) < 15 and len(reqs) > 0:
            output["low_requirement_count"] = True
        chunks_used = (result1.get("chunked_passes") or 0) + (result2.get("chunked_passes") or 0)
        if chunks_used:
            output["analyzed_in_chunks"] = chunks_used

        return output

    # ── Pass runner with chunking (Option A) ─────────────────────────────────

    def _run_pass_chunked(
        self,
        pass_text: str,
        system_prompt: str,
        label: str,
        skills_ref: str = "",
        project_id: str | None = None,
        lot_header: str = "",
        detail_label: str = "Analyse",
        entete_apres: bool = False,
        role: str = ROLE_PASSE_1,
    ) -> dict:
        """Exécute une passe en découpant chaque document en tranches si besoin,
        puis FUSIONNE et DÉDUPLIQUE les exigences. Les faits et les critères lus
        dans un additif ne se fondent pas dans ceux du dossier : ils sont rendus à
        part, tranche par tranche (`additifs`), pour les corriger (services/additifs.py).

        Corrige la troncature : 100 % de chaque document est analysé, sans perte
        silencieuse. Si > 1 tranche, un avertissement est loggé et le nombre de
        tranches est remonté (`chunked_passes`). Synchrone — exécuté dans un
        thread par l'appelant (préserve le prompt caching : system + skills
        identiques sur chaque tranche → cache hit).
        """
        call_texts = _build_call_texts(pass_text)
        if not call_texts:
            return {"requirements": [], "criteres_jugement": [], "infos_marche": {}}

        n = len(call_texts)

        # ── Barre HONNÊTE par tranche : chaque tranche streame son ratio ;
        # le % du step = moyenne des ratios (monotone, proportionnel au
        # volume réel). Le libellé reste une phrase de patron (« Lecture des
        # pièces administratives »), sans compteur de tranches (R10). Sans ça,
        # la barre restait figée pendant chaque tranche longue puis sautait
        # d'un bloc.
        import threading as _threading
        ratios: dict[int, float] = {}
        ratios_lock = _threading.Lock()

        def _tranche_cb(idx: int):
            def cb(ratio: float) -> None:
                if not project_id:
                    return
                with ratios_lock:
                    ratios[idx] = ratio
                    total = sum(ratios.values()) / n
                _safe_update_progress(
                    project_id, min(total, 0.99),
                    detail=detail_label,
                )
            return cb

        def _appel(texte: str, etiquette: str, cb):
            # Pièces communes (entete_apres) : document en premier, en cache,
            # l'en-tête du lot après ; sinon l'en-tête précède, comme avant.
            if entete_apres:
                return self._sync_call(texte, system_prompt, etiquette, skills_ref,
                                       project_id, progress_cb=cb, suffixe=lot_header, role=role)
            return self._sync_call(lot_header + texte, system_prompt, etiquette, skills_ref,
                                   project_id, progress_cb=cb, role=role)

        # Cas nominal : un seul appel (document(s) sous le seuil de tranche).
        if n == 1 and not lire_entete(call_texts[0]):
            seul = _appel(call_texts[0], label, _tranche_cb(0))
            return {**seul, "infos_marche": fusionner_infos_marche([seul.get("infos_marche")])}

        # Document(s) volumineux → plusieurs tranches.
        if n > 1:
            logger.warning(
                "[%s] document volumineux → analyse en %d tranches (chunking, aucune perte)",
                label, len(call_texts),
            )
            print(f"[DCE Analyzer] [{label}] CHUNKING : {n} tranches", flush=True)

        # ── Parallélisation cache-friendly : la 1re tranche part SEULE
        # (elle écrit le prompt cache system+skills), les suivantes en
        # parallèle borné (3) profitent du cache_read. Le chunking
        # anti-troncature est INTACT : mêmes tranches, même dédup.
        subs: dict[int, dict] = {}
        subs[0] = _appel(call_texts[0], f"{label}-tranche1/{n}", _tranche_cb(0))
        _tranche_cb(0)(1.0)
        if n > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = {
                    pool.submit(transmettre(_appel), ct, f"{label}-tranche{i + 1}/{n}", _tranche_cb(i)): i
                    for i, ct in enumerate(call_texts[1:], start=1)
                }
                for future, i in futures.items():
                    subs[i] = future.result()
                    _tranche_cb(i)(1.0)

        merged: list[dict] = []
        grilles: list = []
        faits: list = []
        du_ccap: list = []
        additifs: list = []
        partial = False
        for i in range(n):
            sub = subs.get(i) or {}
            merged.extend(sub.get("requirements", []))
            if sub.get("partial_analysis"):
                partial = True
            if lire_entete(call_texts[i]):
                additifs.append({"texte": call_texts[i], "infos_marche": sub.get("infos_marche"),
                                 "criteres_jugement": sub.get("criteres_jugement")})
                continue
            if call_texts[i].startswith(ENTETE_CCAP):
                du_ccap.append(len(faits))
            faits.append(sub.get("infos_marche"))
            grilles.append(sub.get("criteres_jugement"))
        infos = fusionner_infos_marche(faits, du_ccap)

        deduped = _dedup_requirements(merged)
        print(
            f"[DCE Analyzer] [{label}] fusion {len(call_texts)} tranches : "
            f"{len(merged)} exigences brutes → {len(deduped)} après dédup",
            flush=True,
        )
        result: dict = {
            "requirements": deduped,
            "criteres_jugement": _grille(grilles),
            "infos_marche": infos,
            "chunked_passes": len(call_texts),
        }
        if additifs:
            result["additifs"] = additifs
        if partial:
            result["partial_analysis"] = True
        return result

    # ── Legacy single-pass (kept for compatibility) ──────────────────────────

    async def extract_full_analysis(self, dce_text: str) -> dict:
        if self._demo_mode:
            return _DEMO_RESULT

        max_chars = 60_000
        if len(dce_text) > max_chars:
            dce_text = dce_text[:max_chars] + "\n\n[Document tronqué pour analyse]"

        skills_ref, _ = _build_dce_skills()  # no lot → full DTU
        print(f"[DCE Analyzer] Envoi à Claude (single-pass): {len(dce_text)} chars", flush=True)
        return await asyncio.to_thread(
            self._sync_call, dce_text, DCE_ANALYSIS_SYSTEM, "single-pass", skills_ref
        )

    # ── Token guard ────────────────────────────────────────────────────────

    @staticmethod
    def _guard_tokens(text: str, label: str, max_tokens: int = 150_000) -> str:
        """Log estimated tokens and truncate if over limit."""
        est = len(text) // 4
        print(f"[DCE Analyzer] {label}: ~{est:,} tokens estimés ({len(text):,} chars)", flush=True)
        max_chars = max_tokens * 4
        if len(text) > max_chars:
            logger.warning(f"[{label}] Texte trop long ({est:,} tokens), troncature à {max_tokens:,} tokens")
            print(f"[DCE Analyzer] ⚠ {label}: troncature {len(text):,} → {max_chars:,} chars", flush=True)
            text = text[:max_chars] + "\n\n[Document tronqué pour respecter la limite de tokens]"
        return text

    # ── Core sync call with retries ──────────────────────────────────────────

    def _sync_call(
        self,
        dce_text: str,
        system_prompt: str,
        label: str = "",
        skills_ref: str = "",
        project_id: str | None = None,
        progress_cb=None,  # ratio 0-1 par tranche (agrégé par _run_pass_chunked)
        suffixe: str = "",  # en-tête du lot APRÈS le document (pièces communes, en cache)
        role: str = ROLE_PASSE_1,  # rôle du modèle (services/ai/modeles.py) : passe 1 = fin, passe 2 = rapide
    ) -> dict:
        """Synchronous streaming Claude call with 3 retries — runs in a thread.

        Streaming keeps TCP alive (bytes every ~100ms), avoiding WSL2 NAT timeout.
        Prompt caching is enabled on the system prompt + skills bundle: a typical
        DCE pipeline calls this fn 3-8 times for chunks of the same archive →
        cache hit on calls 2..N saves ~90 % of system+skills input tokens.

        If ``project_id`` is set, the chars received during streaming are
        published to ``pipeline_tracker.update_step_progress`` so SSE clients
        get a real progress signal (no more elapsed-time interpolation).
        """
        # Stable system blocks (cached) — system prompt + BTP skills bundle.
        system_blocks: list[dict] = [{"type": "text", "text": system_prompt}]
        if skills_ref:
            system_blocks.append({
                "type": "text",
                "text": (
                    "━━━ RÉFÉRENTIELS COMPLÉMENTAIRES (expertise BTP) ━━━\n"
                    "Utilise ces référentiels pour enrichir ton analyse — "
                    "ils contiennent les normes DTU exactes, la réglementation "
                    "marchés publics 2026, et les bonnes pratiques d'extraction "
                    "d'exigences DCE.\n\n"
                    f"{skills_ref}"
                ),
                "cache_control": {"type": "ephemeral"},
            })
        else:
            system_blocks[-1] = {
                **system_blocks[-1],
                "cache_control": {"type": "ephemeral"},
            }

        user_content = _contenu_utilisateur(dce_text, suffixe)
        last_error = None

        # Larger output budget: at 8000 the model truncated systematically
        # on dense DCEs (cf logs "stop_reason=max_tokens" on every pass).
        # 16384 is the safe upper bound for the analysis models without the extended-
        # output beta header. We log a warning further down if even this
        # cap is hit so we know it's time for option B (continue-from-cut).
        _MAX_TOKENS = 16384
        # Approx 3.5 chars per output token in French → ~57k chars at full
        # 16384 budget. Used as the denominator for the streaming progress.
        chars_estimate = _MAX_TOKENS * 3.5

        for attempt in range(1, 4):
            # 1c — garde de coût du run, AVANT chaque appel (chaque tranche, chaque tentative) et HORS du `try` :
            # aucune clause de la boucle de réessai ne la voit ; `CoutMaxDepasse` remonte telle quelle jusqu'au
            # travail, qui arrête le run entier. Sans plafond posé (hors analyse) : ne fait rien.
            garde_cout.verifier()
            t0 = time.monotonic()
            try:
                print(f"[DCE Analyzer] [{label}] Tentative {attempt}/3 (streaming)...", flush=True)
                collected = ""
                last_publish = time.time()

                # Modèle résolu à l'appel (une variable d'environnement posée en cours de route est prise en compte).
                parametres_modele = modeles.parametres(role, temperature=0)
                modele_utilise = parametres_modele["model"]
                flux = None
                try:
                    with self.client.messages.stream(
                        **parametres_modele,
                        max_tokens=_MAX_TOKENS,
                        system=system_blocks,
                        messages=[{"role": "user", "content": user_content}],
                    ) as stream:
                        flux = stream
                        for text in stream.text_stream:
                            collected += text
                            # Throttled real-progress signal — at most ~3 publishes
                            # per second per ongoing stream. We only publish if a
                            # project_id was supplied (else the call is one-shot).
                            if project_id or progress_cb:
                                now = time.time()
                                if now - last_publish >= 0.3:
                                    ratio = min(len(collected) / chars_estimate, 0.99)
                                    if progress_cb is not None:
                                        try:
                                            progress_cb(ratio)
                                        except Exception:
                                            pass
                                    else:
                                        _safe_update_progress(project_id, ratio)
                                    last_publish = now
                except Exception:
                    # Étape 2 — un flux coupé après son démarrage est payé : ses jetons vont au journal, à la
                    # collecte (couts_ia) et à la garde de coût, avant que la boucle de réessai ne reparte.
                    ligne_coupee = ligne_jetons_interrompu(label, modele_utilise, flux, collected)
                    if ligne_coupee:
                        print(ligne_coupee, flush=True)
                    raise

                final_message = stream.get_final_message()
                elapsed = time.monotonic() - t0
                stop_reason = final_message.stop_reason
                print(f"[TIMING] [{label}] Streaming: {elapsed:.1f}s (attempt {attempt})", flush=True)
                print(ligne_jetons(label, modele_utilise, getattr(final_message, "usage", None)), flush=True)
                break

            except anthropic.AuthenticationError as e:
                if settings.SYNORIX_ANALYSE_DEMO:
                    # Démonstration explicite seulement (SYNORIX_ANALYSE_DEMO=1).
                    logger.warning("[%s] clé API refusée — jeu de démonstration "
                                   "(SYNORIX_ANALYSE_DEMO)", label)
                    self._demo_mode = True
                    return _DEMO_RESULT
                # B9 — sans le drapeau, jamais de _DEMO_RESULT présenté comme une
                # vraie analyse : l'erreur remonte, le job rend l'unité.
                raise ClaudeAuthenticationError(f"[{label}] Clé API Anthropic refusée") from e
            except (anthropic.APITimeoutError, anthropic.APIConnectionError) as e:
                elapsed = time.monotonic() - t0
                print(f"[DCE Analyzer] [{label}] Tentative {attempt} échouée après {elapsed:.1f}s: {e}", flush=True)
                last_error = e
                if attempt < 3:
                    time.sleep(3)
            except anthropic.APIStatusError as e:
                last_error = e
                # 429 = input-token-per-minute rate limit (default 30k for
                # a free tier). 5 s sleep was not enough to clear
                # the window; back off 20 s, 45 s on subsequent attempts.
                # Other transient errors keep the original 5 s backoff.
                if e.status_code == 429:
                    if attempt < 3:
                        wait = 20 if attempt == 1 else 45
                        elapsed = time.monotonic() - t0
                        print(
                            f"[DCE Analyzer] [{label}] Rate-limit 429 après {elapsed:.1f}s, "
                            f"retry dans {wait}s...",
                            flush=True,
                        )
                        time.sleep(wait)
                    # else: fall through to the for/else branch below.
                elif e.status_code in (500, 502, 503, 529) and attempt < 3:
                    elapsed = time.monotonic() - t0
                    print(f"[DCE Analyzer] [{label}] Tentative {attempt} status {e.status_code} après {elapsed:.1f}s, retry...", flush=True)
                    time.sleep(5)
                else:
                    raise Exception(f"Erreur API Claude (status {e.status_code}): {e.message}")
        else:
            # Loop completed all 3 attempts without breaking — final error.
            if isinstance(last_error, anthropic.APIStatusError) and getattr(last_error, "status_code", None) == 429:
                raise ClaudeRateLimitError(
                    f"[{label}] Limite de débit Anthropic dépassée après 3 tentatives. "
                    f"Réessayez dans une minute."
                )
            raise Exception(f"[{label}] Échec après 3 tentatives. Dernière erreur: {last_error}")

        # Check stop_reason for truncated responses
        partial = False
        if stop_reason == "max_tokens":
            logger.warning(f"[{label}] Réponse tronquée (max_tokens atteint)")
            print(f"[DCE Analyzer] [{label}] ⚠ TRONQUÉ — stop_reason=max_tokens", flush=True)
            partial = True

        raw = collected.strip()
        print(f"[DCE Analyzer] [{label}] Réponse: {len(raw)} chars, stop_reason={stop_reason}", flush=True)

        result = self._demande(self._parse_json(raw), label)
        reqs = result["requirements"]
        print(f"[DCE Analyzer] [{label}] {len(reqs)} exigences extraites", flush=True)

        if partial:
            result["partial_analysis"] = True

        return result

    @classmethod
    def _demande(cls, reponse: dict, label: str) -> dict:
        """De la réponse de l'IA, ce que les passes demandent, à la forme demandée ; rien d'autre."""
        requirements = reponse.get("requirements")
        return {
            "requirements": cls._validate_requirements(requirements if isinstance(requirements, list) else [], label),
            "criteres_jugement": criteres_lus(reponse.get("criteres_jugement")),
            "infos_marche": faits_lus(reponse.get("infos_marche")),
        }

    @staticmethod
    def _validate_requirements(raw_reqs: list, label: str) -> list[dict]:
        """Chaque exigence à la forme de RequirementFromAI. Une exigence n'est jamais perdue pour un détail : une catégorie inconnue ou une
        page « 12-13 » prend sa valeur par défaut. Seule celle qui n'a pas de texte est laissée."""
        gardees = []
        for lue in (raw if isinstance(raw, dict) else {} for raw in raw_reqs):
            try:
                exigence = RequirementFromAI.model_validate(lue)
            except ValidationError as e:
                hors_schema = {err["loc"][0] for err in e.errors()}
                logger.warning("[%s] exigence hors schéma : %s", label, ", ".join(f"{c}={mot_cle(lue.get(c))}" for c in sorted(hors_schema)))
                if "exigence" in hors_schema:
                    continue
                exigence = RequirementFromAI.model_validate({c: v for c, v in lue.items() if c not in hors_schema})
            gardees.append(exigence.model_dump())
        return gardees

    def _parse_json(self, raw: str) -> dict:
        """Extract JSON object from Claude's response, with repair fallback."""
        start = raw.find("{")
        if start == -1:
            return {"requirements": [], "criteres_jugement": [], "infos_marche": {}}

        try:
            decoder = json.JSONDecoder()
            result, _ = decoder.raw_decode(raw, start)
        except json.JSONDecodeError:
            try:
                result = repair_json(raw[start:], return_objects=True)
                if not isinstance(result, dict):
                    return {"requirements": [], "criteres_jugement": [], "infos_marche": {}}
            except Exception:
                return {"requirements": [], "criteres_jugement": [], "infos_marche": {}}

        return result

    @property
    def is_demo(self) -> bool:
        return self._demo_mode
