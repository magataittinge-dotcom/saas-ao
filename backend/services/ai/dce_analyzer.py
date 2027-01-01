"""Analyse DCE — moteur d'extraction des exigences d'un dossier de consultation.

Orchestre l'analyse IA (modèles des rôles d'analyse) du DCE : classification des pièces, extraction
des exigences administratives/techniques/critères, détection des pièges, synthèse.
Applique le chunking anti-troncature (CCAP/CCTP entiers + dedup) pour ne pas amputer
les gros documents. Les consignes tiennent toutes dans `prompts.py` : aucun référentiel ne s'y ajoute.
"""
import re
import asyncio
from collections.abc import Collection
from itertools import zip_longest
from typing import Optional

import anthropic
from pydantic import ValidationError
from config import get_settings
from services.jetons import transmettre  # la collecte des jetons suit les fils (S-01)
from services import garde_cout  # 1c — plafond de coût du run, vérifié avant chaque appel
from services.additifs import lire_entete
from schemas.compliance import RequirementFromAI
from schemas.marche import chiffre, criteres_lus, faits_lus
from .prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM
from services.ai import appels
from services.ai.redites import sans_redites
from services.journaux import mot_cle, motif
from services.options_cochees import consigne
from services.piece_scannee import avis
from services.pieces_demandees import demandee
import logging

logger = logging.getLogger(__name__)

# Rôles du modèle (config/modeles_ia.py) : passe 1 = pièces administratives, passe 2 = pièces techniques (communes et
# propres à chaque lot). Transmis explicitement de l'appelant jusqu'à `_sync_call`.
ROLE_PASSE_1 = "MODELE_ANALYSE_FIN"
ROLE_PASSE_2 = "MODELE_ANALYSE_RAPIDE"
# Le texte d'une réponse, en jetons. Une tranche de CCTP dense en demande 18 000 : aucun nombre d'exigences ne la limite.
SORTIE_MAX = 32_000
_DEMANDES = {"requirements", "criteres_jugement", "infos_marche"}     # une réponse lisible porte au moins l'une des trois
# La réponse à une tranche dense, en caractères : ce que vaut 100 % de la barre d'une tranche.
CARACTERES_D_UNE_REPONSE = 57_344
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
# Taille d'une tranche envoyée au modèle : la réponse à une tranche dense (55 000 caractères) tient dans SORTIE_MAX, et un
# document court reste entier.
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


def _recouvrement(avant: str, apres: str) -> str:
    """Ce que deux appels qui se suivent lisent tous deux d'une même pièce ; vide pour deux pièces."""
    debut = apres.partition("\n")[2][:_CHUNK_OVERLAP]
    return debut if avant.partition("\n")[0] == apres.partition("\n")[0] and avant.endswith(debut) else ""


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
    entre tranches. La même phrase qui demande deux pièces reste deux exigences ;
    de deux copies, celle qui dit la pièce l'emporte. Pur → testé unitairement.
    """
    rangs: dict[str, dict] = {}         # texte → {pièce demandée, None sans elle : rang dans `out`}
    out: list[dict] = []
    for r in reqs:
        if not isinstance(r, dict):
            continue
        key = re.sub(r"\s+", " ", (r.get("exigence") or "").strip().lower())
        piece = demandee(r)
        deja = rangs.setdefault(key, {})
        if not key or piece in deja or (piece is None and deja):
            continue
        if None in deja:
            deja[piece] = deja.pop(None)
            out[deja[piece]] = r
        else:
            deja[piece] = len(out)
            out.append(r)
    return out


def entete_du_lot(lot: Optional[str], sa_piece: bool = False) -> str:
    """Ce qui dit à l'IA, avant ou après une pièce, le lot dont elle doit relever les exigences ; vide sans lot nommé. `sa_piece` : la pièce
    n'est écrite que pour lui. Le cahier « VMC Plomberie » du lot « Ventilation » perdait tout son chapitre de plomberie."""
    if not lot:
        return ""
    if sa_piece:
        return (f"IMPORTANT : Cette pièce est celle du {lot}. Tout ce qu'elle demande concerne ce lot, y compris les travaux que son intitulé ne "
                f"nomme pas. Ce qu'elle confie à un autre lot est une limite de prestations.\n\n")
    return (f"IMPORTANT : Cette analyse concerne spécifiquement le {lot}. "
            f"Concentre-toi UNIQUEMENT sur les exigences relatives à ce lot. "
            f"Ignore les informations relatives aux autres lots.\n\n")


def _contenu_utilisateur(dce_text: str, suffixe: str = "") -> list[dict]:
    """Message utilisateur d'un appel d'analyse.

    Sans suffixe : un seul bloc, comme avant. Avec suffixe (pièces communes à
    tous les lots, décision du 26/10) : le bloc du document vient d'abord, marqué
    pour le cache, et l'en-tête du lot ensuite. Le préfixe système + document est
    alors identique pour tous les lots : le premier lot écrit le cache, les
    suivants le lisent au dixième du prix."""
    texte = f"{avis(dce_text)}{consigne(dce_text)}Voici les documents DCE à analyser :\n\n{dce_text}"
    if not suffixe:
        return [{"type": "text", "text": texte}]
    return [{"type": "text", "text": texte, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": suffixe}]


def _piece_de(texte: str) -> str:
    """Le nom de la pièce d'où vient un texte envoyé à l'IA : chacun de ses morceaux porte son en-tête."""
    additif = lire_entete(texte)
    if additif:
        return additif[0]
    entete = texte.partition("\n")[0]
    if not entete.startswith("=== "):
        return "une pièce du dossier"
    libelle, _, nom = entete.removeprefix("=== ").removesuffix(" ===").partition(" — ")
    return nom or libelle.capitalize()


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


_ASSURANCES = {"décennale": re.compile(r"\bd[ée]cennale?s?\b"), "rc": re.compile(r"\bresponsabilit[ée]s? civiles?\b(?! d[ée]cennale)|\brc\b(?! d[ée]cennale)")}
_NOM_D_ASSURANCE = re.compile(r"\b(?:assurances?|attestations?|garanties?|polices?|responsabilit[ée]s?|civiles?|professionnelles?|pro|rc|d[ée]cennales?|"
                              r"d|de|des|du|l|la|le|les|et|en|une?|au|titre)\b|\W")
_SI_ELLE_VAUT = re.compile(r"\b(?:lorsqu|si)\W{0,2}(?:elles?\s+(?:est|sont)\s+)?(?:applicables?|requises?|exig[ée]es?|obligatoires?|n[ée]cessaires?)\b"
                           r"|\ble cas [ée]ch[ée]ant\b")


def _assurances(demandees: list[str]) -> list[str]:
    """Sans doublon : le nom seul (« Décennale ») cède à la même assurance dite avec ses montants, ou par son nom entier, dans une autre pièce,
    et une phrase à celle qui la contient (« Dommages corporels sans limite »). « Lorsqu'elle est requise » ne fait pas une assurance de plus."""
    uniques = {" ".join(a.lower().split()): a for a in demandees}
    genres = {cle: {g for g, motif in _ASSURANCES.items() if motif.search(cle)} for cle in uniques}
    precise = {cle: _NOM_D_ASSURANCE.sub("", _SI_ELLE_VAUT.sub("", cle)) for cle in uniques}
    gardees: set[str] = set()
    for cle in sorted(uniques, key=lambda c: (not precise[c], bool(_SI_ELLE_VAUT.search(c)), -len(c))):       # les plus précises d'abord
        deja = set().union(*(genres[g] for g in gardees))
        if not genres[cle] and any(cle in g for g in gardees):
            continue
        if precise[cle] or not genres[cle] or genres[cle] - deja:
            gardees.add(cle)
    return [a for cle, a in uniques.items() if cle in gardees]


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
    if delais := list(filter(chiffre, dits.get("duree_marche", []))):
        from services.exigences_du_lot import la_plus_large
        infos["duree_marche"] = la_plus_large(delais)
    if "visite_site" in dits:
        infos["visite_site"] = _visite(dits["visite_site"])
    if "conditions_paiement" in dits:
        infos["conditions_paiement"] = _completer(dits["conditions_paiement"])
    if "assurances_specifiques" in dits:
        infos["assurances_specifiques"] = _assurances([a for liste in dits["assurances_specifiques"] for a in liste])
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
        on_pass1_done: callable = None,
        on_pass1_results: callable = None,  # reçoit le dict passe 1 (persistance fil de l'eau)
        project_id: str | None = None,
    ) -> dict:
        """Two-pass analysis: admin docs (RC+CCAP) then technical docs (CCTP+DPGF).
        Each call is <30K chars → response <60s → no WSL2 timeout."""
        if self._demo_mode:
            return _DEMO_RESULT

        # ── Pass 1: RC + CCAP (administrative) — chunké si volumineux ────────
        result1 = await asyncio.to_thread(
            self._run_pass_chunked, pass1_text, DCE_PASS1_SYSTEM, "passe1-admin",
            project_id, lot_header, "Analyse des pièces administratives",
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
                project_id, lot_header, "Analyse des pièces techniques",
                role=ROLE_PASSE_2,
            )

        # ── Merge results ────────────────────────────────────────────────────
        reqs = result1.get("requirements", []) + result2.get("requirements", [])
        partial = result1.get("partial_analysis") or result2.get("partial_analysis")

        if len(reqs) < 15 and len(reqs) > 0:
            logger.warning(f"Seulement {len(reqs)} exigences au total")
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
        thread par l'appelant (préserve le prompt caching : la consigne est
        la même sur chaque tranche → cache hit).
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

        # Les pièces dont un morceau n'a pas été lu jusqu'au bout (réponse coupée, déclinée ou illisible) : dites au client.
        a_verifier: set[str] = set()

        def _appel(texte: str, etiquette: str, cb):
            # Pièces communes (entete_apres) : document en premier, en cache,
            # l'en-tête du lot après ; sinon l'en-tête précède, comme avant.
            if entete_apres:
                lu = self._sync_call(texte, system_prompt, etiquette,
                                     project_id, progress_cb=cb, suffixe=lot_header, role=role)
            else:
                lu = self._sync_call(lot_header + texte, system_prompt, etiquette,
                                     project_id, progress_cb=cb, role=role)
            if lu.get("partial_analysis"):
                a_verifier.add(_piece_de(texte))
            return lu

        # Cas nominal : un seul appel (document(s) sous le seuil de tranche).
        if n == 1 and not lire_entete(call_texts[0]):
            seul = _appel(call_texts[0], label, _tranche_cb(0))
            return {**seul, "infos_marche": fusionner_infos_marche([seul.get("infos_marche")]), "a_verifier": sorted(a_verifier)}

        # Document(s) volumineux → plusieurs tranches.
        if n > 1:
            logger.warning(
                "[%s] document volumineux → analyse en %d tranches (chunking, aucune perte)",
                label, len(call_texts),
            )
            print(f"[DCE Analyzer] [{label}] CHUNKING : {n} tranches", flush=True)

        # ── Parallélisation cache-friendly : la 1re tranche part SEULE
        # (elle écrit la consigne en cache), les suivantes en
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

        releves = [(subs.get(i) or {}).get("requirements", []) for i in range(n)]
        for i in range(1, n):
            releves[i - 1], releves[i] = sans_redites(releves[i - 1], releves[i], _recouvrement(call_texts[i - 1], call_texts[i]))
        merged: list[dict] = [exigence for releve in releves for exigence in releve]
        grilles: list = []
        faits: list = []
        du_ccap: list = []
        additifs: list = []
        for i in range(n):
            sub = subs.get(i) or {}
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
            "a_verifier": sorted(a_verifier),
        }
        if additifs:
            result["additifs"] = additifs
        if a_verifier:
            result["partial_analysis"] = True
        return result

    # ── Core sync call with retries ──────────────────────────────────────────

    def _sync_call(
        self,
        dce_text: str,
        system_prompt: str,
        label: str = "",
        project_id: str | None = None,
        progress_cb=None,  # ratio 0-1 par tranche (agrégé par _run_pass_chunked)
        suffixe: str = "",  # en-tête du lot APRÈS le document (pièces communes, en cache)
        role: str = ROLE_PASSE_1,  # rôle du modèle (services/ai/modeles.py) : passe 1 = fin, passe 2 = rapide
    ) -> dict:
        """L'appel au modèle pour une tranche, et ce qu'elle demande, à la forme demandée. Synchrone : joué dans un fil.

        Le flux garde la connexion vivante (un octet toutes les ~100 ms : pas de coupure NAT sous WSL2) et donne l'avancement
        réel ; les essais, le modèle de secours et le journal des jetons sont ceux de `services/ai/appels.py`. La consigne
        est en cache : les tranches suivantes de la même passe la relisent au dixième du prix."""
        consigne_systeme = [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}]

        def avancer(recus: int) -> None:
            ratio = min(recus / CARACTERES_D_UNE_REPONSE, 0.99)
            if progress_cb is not None:
                try:
                    progress_cb(ratio)
                except Exception:
                    pass
            elif project_id:
                _safe_update_progress(project_id, ratio)

        try:
            # 1c — la garde de coût passe avant chaque essai ; `CoutMaxDepasse` remonte telle quelle et arrête le run entier.
            reponse = appels.en_flux(
                self.client, role, systeme=consigne_systeme, message=_contenu_utilisateur(dce_text, suffixe),
                sortie=SORTIE_MAX, etape=label, temperature=0, avant_essai=garde_cout.verifier, au_fil=avancer,
                lisible=lambda texte: bool(_DEMANDES & appels.objet_json(texte).keys()))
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
        except appels.SansReponse as e:
            # Ni le modèle ni son secours n'ont rien rendu de lisible pour ce morceau : l'analyse garde le reste, et la pièce est
            # dite à vérifier (`a_verifier`).
            logger.warning("[%s] aucune réponse lisible : %s", label, motif(e))
            return {**self._demande({}, label), "partial_analysis": True}
        except Exception as e:
            if appels.nature(e) == appels.DEBIT:
                raise ClaudeRateLimitError(f"[{label}] Limite de débit Anthropic dépassée. Réessayez dans une minute.") from e
            raise

        print(f"[DCE Analyzer] [{label}] {reponse.duree_s:.1f}s, {len(reponse.texte)} chars, stop_reason={reponse.arret}", flush=True)
        partial = reponse.arret == "max_tokens"
        if partial:
            logger.warning("[%s] Réponse tronquée (max_tokens atteint)", label)

        result = self._demande(appels.objet_json(reponse.texte), label)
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

    @property
    def is_demo(self) -> bool:
        return self._demo_mode
