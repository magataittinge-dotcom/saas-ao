"""Banc d'essai des modèles (étape 3), le comparateur : une analyse d'essai face à l'analyse de référence du même DCE.

    cd backend && venv/bin/python scripts/banc_comparer.py REFERENCE.json CANDIDAT.json \
        --piece CCAP=ccap.txt --piece CCTP=cctp_lot02.txt \
        [--journal-reference ref.log] [--journal-candidat essai.log] [--json] [--detail]

Aucun appel au modèle, aucune base : deux fichiers d'analyse (la forme rendue par `DCEAnalyzer` : `requirements`,
`criteres_jugement`, `infos_marche`, `_meta`) et, pour vérifier les citations, le texte des pièces. Code de sortie :
0 si l'essai est accepté, 1 s'il est refusé, 2 si les entrées sont illisibles.

Seuil d'acceptation (plan du 13/12, fixé avant l'essai), réglable par option :
1. Exigences critiques de la référence (catégories candidature, offre, criteres_notation, planning : pièces à fournir,
   critères, dates et délais) : 100 % retrouvées. Critères de jugement et pondérations : identiques. Faits du marché
   (`infos_marche`, passe 1) : identiques.
2. Autres exigences (technique) : au moins 97 % retrouvées ; chaque manque est listé avec sa pièce et sa page.
3. Pas plus de citations introuvables que la référence (règle choisie par Mohamed le 19/12, la référence de juin
   ayant elle-même 2 citations reformulées ; `--citations-introuvables-max N` impose un nombre fixe, 0 = zéro
   strict) : chaque citation (`source_excerpt`) se cherche mot pour mot dans le texte d'une
   pièce fournie (comparaison sans accents, casse, blancs ni ponctuation ; « … » sépare des fragments). Sans pièce
   fournie, ce critère n'est pas évalué et l'essai ne peut pas être accepté.
4. Sortie complète : ni `partial_analysis` ni troncature signalée dans `_meta`.

« Retrouvée » : une exigence de l'essai lui est appariée (une seule fois) avec une similarité d'au moins
`--seuil-similarite` (0,55), sur les termes significatifs du texte de l'exigence. L'appariement est une aide :
les manques sont à relire un à un, et les paires entre 0,40 et le seuil sont listées « à relire ».
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # la racine du backend

from services.ai.excerpt_anchor import _flux, _termes  # noqa: E402

CATEGORIES_CRITIQUES = frozenset({"candidature", "offre", "criteres_notation", "planning"})
SEUIL_SIMILARITE = 0.55
SEUIL_A_RELIRE = 0.40
TAUX_AUTRES_MIN = 0.97
# « … », « ... », « [...] », « (...) » : fragments cités séparément.
_ELLIPSE = re.compile(r"\s*[\[(]?\s*(?:…|\.\.\.)\s*[\])]?\s*")
_FRAGMENT_MIN = 12          # caractères du flux : plus court, un fragment ne prouve rien et n'est pas vérifié


# ── Lecture ──────────────────────────────────────────────────────────────────────────────────────────────────────

def lire_analyse(chemin: str | Path) -> dict:
    with open(chemin, encoding="utf-8") as f:
        donnees = json.load(f)
    if not isinstance(donnees, dict) or not isinstance(donnees.get("requirements", []), list):
        raise ValueError(f"{chemin} : ce n'est pas une analyse (objet avec une liste « requirements » attendu)")
    return donnees


def _texte_norm(texte: str) -> str:
    return unicodedata.normalize("NFKD", str(texte or "")).encode("ascii", "ignore").decode().lower()


def _cle_doc(nom: str) -> str:
    """« CCTP lot 02 » et « cctp » se rapprochent : le premier mot, sans accents ni casse."""
    mots = re.findall(r"[a-z0-9]+", _texte_norm(nom))
    return mots[0] if mots else ""


def _categorie(exigence: dict) -> str:
    return str(exigence.get("category") or "").strip().lower()


def est_critique(exigence: dict) -> bool:
    return _categorie(exigence) in CATEGORIES_CRITIQUES


# ── 1. Décompte ──────────────────────────────────────────────────────────────────────────────────────────────────

def decompte(exigences: Iterable[dict]) -> dict[str, dict[str, int]]:
    """{pièce : {catégorie : nombre}}."""
    sortie: dict[str, dict[str, int]] = {}
    for e in exigences:
        piece = str(e.get("source_document") or "?")
        cat = _categorie(e) or "?"
        sortie.setdefault(piece, {}).setdefault(cat, 0)
        sortie[piece][cat] += 1
    return sortie


# ── 2. Appariement ───────────────────────────────────────────────────────────────────────────────────────────────

def _signature(exigence: dict) -> tuple[frozenset, str]:
    from services.ai.excerpt_anchor import _normalize
    texte = _normalize(str(exigence.get("exigence") or ""))
    return frozenset(_termes(texte)), texte


def similarite(a: dict, b: dict) -> float:
    """Moyenne du recouvrement des termes significatifs (Dice) et du rapport de séquence ; même pièce : +0,05."""
    (ta, sa), (tb, sb) = _signature(a), _signature(b)
    if not ta or not tb:
        return 0.0
    dice = 2 * len(ta & tb) / (len(ta) + len(tb))
    sequence = difflib.SequenceMatcher(None, sa, sb, autojunk=False).ratio()
    bonus = 0.05 if _cle_doc(a.get("source_document", "")) == _cle_doc(b.get("source_document", "")) else 0.0
    return min(1.0, (dice + sequence) / 2 + bonus)


@dataclass
class Appariement:
    paires: list[tuple[int, int, float]] = field(default_factory=list)   # (référence, essai, score)
    manquantes: list[int] = field(default_factory=list)                  # indices de la référence
    a_relire: list[tuple[int, int, float]] = field(default_factory=list)  # manquante, meilleur essai, score
    en_plus: list[int] = field(default_factory=list)                     # indices de l'essai non appariés


def apparier(reference: list[dict], candidat: list[dict], seuil: float = SEUIL_SIMILARITE) -> Appariement:
    """Un à un, du plus sûr au moins sûr (glouton sur les scores décroissants)."""
    scores = [(similarite(r, c), i, j) for i, r in enumerate(reference) for j, c in enumerate(candidat)]
    scores.sort(key=lambda t: (-t[0], t[1], t[2]))
    pris_r: set[int] = set()
    pris_c: set[int] = set()
    res = Appariement()
    meilleur: dict[int, tuple[int, float]] = {}
    for score, i, j in scores:
        if i not in meilleur:
            meilleur[i] = (j, score)
        if score < seuil or i in pris_r or j in pris_c:
            continue
        pris_r.add(i)
        pris_c.add(j)
        res.paires.append((i, j, round(score, 3)))
    res.manquantes = [i for i in range(len(reference)) if i not in pris_r]
    res.a_relire = [(i, meilleur[i][0], round(meilleur[i][1], 3)) for i in res.manquantes
                    if i in meilleur and meilleur[i][1] >= SEUIL_A_RELIRE]
    res.en_plus = [j for j in range(len(candidat)) if j not in pris_c]
    res.paires.sort()
    return res


# ── 3. Citations ─────────────────────────────────────────────────────────────────────────────────────────────────

def fragments(citation: str) -> list[str]:
    return [f for f in (_flux(x) for x in _ELLIPSE.split(str(citation or ""))) if len(f) >= _FRAGMENT_MIN]


def citation_retrouvee(citation: str, flux_pieces: dict[str, str], document: str = "") -> Optional[bool]:
    """True si chaque fragment se lit mot pour mot dans une même pièce (celle nommée d'abord) ; None si la citation est
    trop courte pour être vérifiée."""
    morceaux = fragments(citation)
    if not morceaux:
        return None
    cle = _cle_doc(document)
    ordre = sorted(flux_pieces, key=lambda nom: _cle_doc(nom) != cle)
    return any(all(m in flux_pieces[nom] for m in morceaux) for nom in ordre)


# ── 4. Faits du marché et critères ───────────────────────────────────────────────────────────────────────────────

def _valeur_norm(valeur) -> object:
    if isinstance(valeur, str):
        return _flux(valeur)
    if isinstance(valeur, dict):
        return {k: _valeur_norm(v) for k, v in sorted(valeur.items())}
    if isinstance(valeur, list):
        return [_valeur_norm(v) for v in valeur]
    return valeur


def ecarts_faits(ref: dict, essai: dict) -> list[dict]:
    """Champs de `infos_marche` dont la valeur diffère (sans accents, casse ni ponctuation)."""
    sortie = []
    for cle in sorted(set(ref) | set(essai)):
        a, b = ref.get(cle), essai.get(cle)
        if _valeur_norm(a) != _valeur_norm(b):
            sortie.append({"champ": cle, "reference": a, "essai": b})
    return sortie


def _criteres_norm(criteres: list) -> list:
    def un(c: dict):
        return (_flux(c.get("nom", "")), c.get("poids"),
                sorted(un(s) for s in (c.get("sous_criteres") or []) if isinstance(s, dict)))
    return sorted(un(c) for c in (criteres or []) if isinstance(c, dict))


def criteres_identiques(ref: list, essai: list) -> bool:
    return _criteres_norm(ref) == _criteres_norm(essai)


# ── 5. Coût et durée ─────────────────────────────────────────────────────────────────────────────────────────────

def cout_journal_usd(chemin: Optional[str]) -> Optional[float]:
    """Somme des lignes « jetons » d'un journal (même calcul que scripts/couts_journal.py) ; None sans journal ou si
    un modèle n'a pas de tarif."""
    if not chemin:
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("couts_journal", Path(__file__).with_name("couts_journal.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with open(chemin, encoding="utf-8", errors="replace") as f:
        totaux = module.additionner(f)
    if any(t["usd"] is None for t in totaux.values()):
        return None
    return round(sum(t["usd"] for t in totaux.values()), 4)


def _verifier_citations(exigences: list[dict], flux_pieces: dict[str, str]) -> dict:
    sortie = {"verifiees": 0, "retrouvees": 0, "trop_courtes": 0, "inventees": []}
    if not flux_pieces:
        return sortie
    for j, e in enumerate(exigences):
        ok = citation_retrouvee(e.get("source_excerpt", ""), flux_pieces, e.get("source_document", ""))
        if ok is None:
            sortie["trop_courtes"] += 1
            continue
        sortie["verifiees"] += 1
        if ok:
            sortie["retrouvees"] += 1
        else:
            sortie["inventees"].append(j)
    return sortie


def _tronquee(analyse: dict) -> bool:
    meta = analyse.get("_meta") or {}
    return bool(analyse.get("partial_analysis") or meta.get("partial_analysis") or meta.get("truncated")
                or meta.get("stop_reason") == "max_tokens")


# ── Le verdict ───────────────────────────────────────────────────────────────────────────────────────────────────

def comparer(reference: dict, candidat: dict, pieces: Optional[dict[str, str]] = None, *,
             seuil_similarite: float = SEUIL_SIMILARITE, taux_autres_min: float = TAUX_AUTRES_MIN,
             citations_introuvables_max: Optional[int] = None, journal_reference: Optional[str] = None, journal_candidat: Optional[str] = None) -> dict:
    ref_ex = reference.get("requirements") or []
    ess_ex = candidat.get("requirements") or []
    app = apparier(ref_ex, ess_ex, seuil_similarite)
    retrouvees = {i for i, _, _ in app.paires}

    critiques = [i for i, e in enumerate(ref_ex) if est_critique(e)]
    autres = [i for i, e in enumerate(ref_ex) if not est_critique(e)]
    taux = (lambda idx: (sum(1 for i in idx if i in retrouvees) / len(idx)) if idx else 1.0)
    taux_critiques, taux_autres = taux(critiques), taux(autres)

    flux_pieces = {nom: _flux(texte) for nom, texte in (pieces or {}).items()}
    citations = _verifier_citations(ess_ex, flux_pieces)
    citations_ref = _verifier_citations(ref_ex, flux_pieces)
    # None : pas plus que la référence (règle du 19/12) ; un nombre : plafond fixe.
    plafond_citations = (len(citations_ref["inventees"]) if citations_introuvables_max is None
                         else citations_introuvables_max)
    nom_controle = ("citations_introuvables_pas_plus_que_reference" if citations_introuvables_max is None
                    else f"citations_introuvables_au_plus_{citations_introuvables_max}")

    faits = ecarts_faits(reference.get("infos_marche") or {}, candidat.get("infos_marche") or {})
    criteres_ok = criteres_identiques(reference.get("criteres_jugement"), candidat.get("criteres_jugement"))
    tronquee = _tronquee(candidat)

    controles = {
        "exigences_critiques_100": taux_critiques >= 1.0,
        "criteres_identiques": criteres_ok,
        "faits_du_marche_identiques": not faits,
        f"autres_exigences_{round(taux_autres_min * 100)}": taux_autres >= taux_autres_min,
        nom_controle: bool(flux_pieces) and len(citations["inventees"]) <= plafond_citations,
        "sortie_complete": not tronquee,
    }
    duree = lambda a: (a.get("_meta") or {}).get("elapsed_seconds")   # noqa: E731

    def fiche(i: int, ex: list) -> dict:
        e = ex[i]
        return {"index": i, "exigence": e.get("exigence"), "piece": e.get("source_document"),
                "page": e.get("source_page"), "categorie": _categorie(e), "critique": est_critique(e)}

    return {
        "accepte": all(controles.values()),
        "controles": controles,
        "nombres": {"reference": len(ref_ex), "essai": len(ess_ex), "appariees": len(app.paires),
                    "critiques": len(critiques), "autres": len(autres),
                    "taux_critiques": round(taux_critiques, 4), "taux_autres": round(taux_autres, 4)},
        "decompte": {"reference": decompte(ref_ex), "essai": decompte(ess_ex)},
        "manquantes": [fiche(i, ref_ex) for i in app.manquantes],
        "a_relire": [{"reference": fiche(i, ref_ex), "essai": fiche(j, ess_ex), "score": s}
                     for i, j, s in app.a_relire],
        "en_plus": [fiche(j, ess_ex) for j in app.en_plus],
        "citations": {**citations, "inventees": [fiche(j, ess_ex) for j in citations["inventees"]],
                      "evaluees": bool(flux_pieces),
                      "introuvables_dans_la_reference": len(citations_ref["inventees"]),
                      "plafond_introuvables": plafond_citations},
        "faits_differents": faits,
        "tronquee": tronquee,
        "cout_usd": {"reference": cout_journal_usd(journal_reference), "essai": cout_journal_usd(journal_candidat)},
        "duree_s": {"reference": duree(reference), "essai": duree(candidat)},
        "modele": {"reference": (reference.get("_meta") or {}).get("model"),
                   "essai": (candidat.get("_meta") or {}).get("model")},
    }


# ── Rendu ────────────────────────────────────────────────────────────────────────────────────────────────────────

def rendu_texte(res: dict, detail: bool = False) -> str:
    n = res["nombres"]
    ok = lambda b: "oui" if b else "NON"   # noqa: E731
    lignes = [
        f"Verdict : {'ACCEPTÉ' if res['accepte'] else 'REFUSÉ'}",
        f"Modèles : référence {res['modele']['reference']} / essai {res['modele']['essai']}",
        f"Exigences : référence {n['reference']}, essai {n['essai']}, appariées {n['appariees']}",
        f"Critiques retrouvées : {n['taux_critiques']:.1%} ({n['critiques']})",
        f"Autres retrouvées : {n['taux_autres']:.1%} ({n['autres']})",
    ]
    c = res["citations"]
    if c["evaluees"]:
        taux = (c["retrouvees"] / c["verifiees"]) if c["verifiees"] else 0.0
        lignes.append(f"Citations retrouvées mot pour mot : {c['retrouvees']}/{c['verifiees']} ({taux:.1%}), "
                      f"introuvables {len(c['inventees'])} (référence : {c['introuvables_dans_la_reference']}, "
                      f"plafond : {c['plafond_introuvables']}), "
                      f"trop courtes {c['trop_courtes']}")
    else:
        lignes.append("Citations : non vérifiées (aucune pièce fournie)")
    cout, duree = res["cout_usd"], res["duree_s"]
    lignes.append(f"Coût : référence {cout['reference']} $ / essai {cout['essai']} $ ; "
                  f"durée : {duree['reference']} s / {duree['essai']} s")
    lignes.append("Contrôles : " + ", ".join(f"{k} {ok(v)}" for k, v in res["controles"].items()))
    for f in res["faits_differents"]:
        lignes.append(f"  fait différent : {f['champ']} : {f['reference']!r} -> {f['essai']!r}")
    lignes.append(f"Manquantes ({len(res['manquantes'])}) :")
    for m in res["manquantes"]:
        lignes.append(f"  {'[critique] ' if m['critique'] else ''}{m['piece']} p.{m['page']} : {m['exigence']}")
    for e in res["citations"]["inventees"]:
        lignes.append(f"  citation introuvable : {e['piece']} p.{e['page']} : {e['exigence']}")
    if detail:
        for r in res["a_relire"]:
            lignes.append(f"  à relire ({r['score']}) : {r['reference']['exigence']}  ~  {r['essai']['exigence']}")
        for e in res["en_plus"]:
            lignes.append(f"  en plus dans l'essai : {e['piece']} p.{e['page']} : {e['exigence']}")
    return "\n".join(lignes)


def _pieces(options: list[str]) -> dict[str, str]:
    sortie = {}
    for opt in options or []:
        nom, _, chemin = opt.partition("=")
        if not chemin:
            raise ValueError(f"--piece {opt!r} : forme attendue NOM=chemin")
        sortie[nom] = Path(chemin).read_text(encoding="utf-8", errors="replace")
    return sortie


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Compare une analyse d'essai à l'analyse de référence (aucun appel).")
    p.add_argument("reference")
    p.add_argument("candidat")
    p.add_argument("--piece", action="append", default=[], help="NOM=fichier texte d'une pièce (répétable)")
    p.add_argument("--journal-reference")
    p.add_argument("--journal-candidat")
    p.add_argument("--seuil-similarite", type=float, default=SEUIL_SIMILARITE)
    p.add_argument("--taux-autres-min", type=float, default=TAUX_AUTRES_MIN)
    p.add_argument("--citations-introuvables-max", type=int, default=None,
                   help="plafond fixe de citations introuvables (défaut : pas plus que la référence ; 0 = zéro strict)")
    p.add_argument("--json", action="store_true", help="sortie JSON complète")
    p.add_argument("--detail", action="store_true", help="paires à relire et exigences en plus")
    a = p.parse_args(argv)
    try:
        res = comparer(lire_analyse(a.reference), lire_analyse(a.candidat), _pieces(a.piece),
                       seuil_similarite=a.seuil_similarite, taux_autres_min=a.taux_autres_min,
                       citations_introuvables_max=a.citations_introuvables_max, journal_reference=a.journal_reference, journal_candidat=a.journal_candidat)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"Entrée illisible : {e}", file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else rendu_texte(res, a.detail))
    return 0 if res["accepte"] else 1


if __name__ == "__main__":
    sys.exit(main())
