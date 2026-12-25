"""Banc d'essai des modèles (étape 3), le lanceur : rejouer l'analyse d'un dossier de référence avec le modèle choisi.

    cd backend && DEBUG=true SECRET_KEY=x DATABASE_URL=sqlite:///:memory: ANTHROPIC_API_KEY=<clé> \
        venv/bin/python scripts/banc_lancer.py DOSSIER --sortie ~/banc/essais --nom haiku55-p2 \
        [--modele-passe2 <identifiant de config/modeles_ia.py>] [--modele-passe1 …] [--etape tout|passe1|passe2 --passe1-de DIR] \
        [--repetitions 3] [--plafond-eur 6] [--oui | --simuler]

DOSSIER contient `dossier.json` et le texte des pièces (aucune base n'est lue) :
    {"nom": "Gueux, lot 02", "lot": "Lot 02 - Étanchéité - Couverture",
     "passe1": [{"type": "CCAP", "fichier": "ccap.txt"}],
     "passe2_commun": [{"type": "CCTP", "fichier": "cctp_generalites.txt"}],
     "passe2": [{"type": "CCTP", "fichier": "cctp_lot02.txt"}],
     "reference": "reference.json"}
Seuls `passe1` ou `passe2` sont obligatoires. Les appels sont ceux de l'analyse (routers/analysis.py) : mêmes
fonctions de `DCEAnalyzer`, mêmes consignes, même découpage, même en-tête de lot, mêmes référentiels.

Sécurités :
- Le modèle passe uniquement par les variables de rôle (MODELE_ANALYSE_FIN, MODELE_ANALYSE_RAPIDE), posées dans ce
  processus seulement ; un modèle sans tarif dans config/modeles_ia.py est refusé avant tout appel.
- Avant tout appel payant : nombre d'appels et coût estimé affichés, puis confirmation (taper OUI, ou --oui).
- Plafond dur (--plafond-eur, 6 € par défaut) : la garde de coût de l'analyse (services/garde_cout.py) arrête le
  lancement avant l'appel qui suivrait un dépassement ; tentatives coupées comprises (étape 2).
- --simuler : aucun appel, un faux client rend une analyse vide (vérifier le dossier et la chaîne sans dépenser).
- Les sorties vont dans --sortie/--nom (refusé à l'intérieur du dépôt : aucune donnée de DCE n'y entre) :
  passe1.json, passe2.json, analyse.json, jetons.log, resume.json ; puis le comparateur (scripts/banc_comparer.py)
  si le dossier a une référence. Avec --repetitions N : un sous-dossier par répétition.
Code de sortie : 0 tout accepté (ou rien à comparer), 1 au moins un essai refusé, 2 erreur ou arrêt.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

BACKEND = Path(__file__).resolve().parent.parent
DEPOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

ROLE_PASSE_1 = "MODELE_ANALYSE_FIN"
ROLE_PASSE_2 = "MODELE_ANALYSE_RAPIDE"
PLAFOND_DEFAUT_EUR = 6.0
# Estimation prudente avant l'essai (le coût réel vient des jetons) : entrée = caractères / 3, sortie 4 000 jetons
# par appel (mesure de Gueux : environ 3 650), aucun rabais de cache compté.
_CARACTERES_PAR_JETON = 3.0
_SORTIE_PAR_APPEL = 4_000


class BancErreur(Exception):
    """Dossier, modèle ou sortie invalide : rien n'a été appelé."""


# ── Le dossier de référence ──────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Dossier:
    chemin: Path
    nom: str
    lot: Optional[str]
    passe1: str
    passe2_commun: str
    passe2: str
    pieces: dict                    # type -> texte (toutes pièces, pour vérifier les citations)
    reference: Optional[Path]


def _assembler(chemin: Path, pieces: list, toutes: dict) -> str:
    """Comme `routers/analysis._entete` + texte : « === TYPE — fichier === », pièces séparées par une ligne vide."""
    morceaux = []
    for p in pieces or []:
        if not isinstance(p, dict) or not p.get("fichier"):
            raise BancErreur(f"pièce invalide dans dossier.json : {p!r}")
        fichier = chemin / p["fichier"]
        if not fichier.is_file():
            raise BancErreur(f"pièce introuvable : {fichier}")
        texte = fichier.read_text(encoding="utf-8", errors="replace")
        type_ = str(p.get("type") or "AUTRE")
        cle = type_ if type_ not in toutes else f"{type_} {p['fichier']}"
        toutes[cle] = texte
        morceaux.append(f"=== {type_} — {p['fichier']} ===\n" + texte)
    return "\n\n".join(morceaux)


def lire_dossier(chemin: str | Path) -> Dossier:
    chemin = Path(chemin).expanduser().resolve()
    fiche = chemin / "dossier.json"
    if not fiche.is_file():
        raise BancErreur(f"{fiche} absent")
    d = json.loads(fiche.read_text(encoding="utf-8"))
    pieces: dict = {}
    passe1 = _assembler(chemin, d.get("passe1"), pieces)
    commun = _assembler(chemin, d.get("passe2_commun"), pieces)
    passe2 = _assembler(chemin, d.get("passe2"), pieces)
    if not (passe1 or commun or passe2):
        raise BancErreur("dossier.json : aucune pièce en passe 1 ni en passe 2")
    ref = chemin / d["reference"] if d.get("reference") else None
    if ref is not None and not ref.is_file():
        raise BancErreur(f"référence introuvable : {ref}")
    return Dossier(chemin, str(d.get("nom") or chemin.name), d.get("lot"), passe1, commun, passe2, pieces, ref)


def entete_lot(lot: Optional[str]) -> str:
    """Le même en-tête que `routers/analysis._build_lot_spec` (un test les compare)."""
    if not lot:
        return ""
    return (f"IMPORTANT : Cette analyse concerne spécifiquement le {lot}. "
            f"Concentre-toi UNIQUEMENT sur les exigences relatives à ce lot. "
            f"Ignore les informations relatives aux autres lots.\n\n")


# ── Modèles et estimation ────────────────────────────────────────────────────────────────────────────────────────

def poser_modeles(passe1: Optional[str], passe2: Optional[str]) -> dict:
    """Pose les variables de rôle dans CE processus et vérifie les tarifs ; rend {rôle: modèle} résolu."""
    from services.ai import modeles
    for role, valeur in ((ROLE_PASSE_1, passe1), (ROLE_PASSE_2, passe2)):
        if valeur:
            os.environ[role] = valeur
    try:
        return {role: modeles.modele_pour(role) for role in (ROLE_PASSE_1, ROLE_PASSE_2)}
    except modeles.ModeleSansTarif as e:
        raise BancErreur(str(e)) from None


def _textes_par_role(dossier: Dossier, etape: str) -> list[tuple[str, str]]:
    textes = []
    if etape in ("tout", "passe1") and dossier.passe1:
        textes.append((ROLE_PASSE_1, dossier.passe1))
    if etape in ("tout", "passe2"):
        textes += [(ROLE_PASSE_2, t) for t in (dossier.passe2_commun, dossier.passe2) if t]
    return textes


def estimer(dossier: Dossier, etape: str) -> dict:
    """Appels (même découpage que l'analyse) et coût estimé en euros, par rôle. Aucun appel."""
    from services import couts_ia
    from services.ai import dce_analyzer, modeles
    systeme = len(dce_analyzer.DCE_PASS1_SYSTEM) + len(dce_analyzer._build_dce_skills(dossier.lot)[0])
    appels, euros = 0, 0.0
    par_role: dict = {}
    for role, texte in _textes_par_role(dossier, etape):
        tranches = dce_analyzer._build_call_texts(texte)
        modele = modeles.modele_pour(role)
        cout = sum(couts_ia.calculer(modele, {
            "input_tokens": int((len(t) + systeme) / _CARACTERES_PAR_JETON),
            "output_tokens": _SORTIE_PAR_APPEL})[1] for t in tranches)
        appels += len(tranches)
        euros += cout
        par_role.setdefault(role, {"modele": modele, "appels": 0, "eur": 0.0})
        par_role[role]["appels"] += len(tranches)
        par_role[role]["eur"] = round(par_role[role]["eur"] + cout, 4)
    return {"appels": appels, "eur": round(euros, 4), "par_role": par_role}


# ── Le lancement ─────────────────────────────────────────────────────────────────────────────────────────────────

def _client_simule():
    """Faux client du SDK : chaque appel rend une analyse vide et un petit usage (aucun réseau)."""
    vide = json.dumps({"requirements": [], "criteres_jugement": [], "infos_marche": {}})

    class _Flux:
        text_stream = iter([vide])

        def __enter__(self):
            self.text_stream = iter([vide])
            return self

        def __exit__(self, *exc):
            return False

        def get_final_message(self):
            return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(
                input_tokens=10, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0))

    return SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: _Flux()))


def _hors_du_depot(sortie: Path) -> Path:
    sortie = sortie.expanduser().resolve()
    if sortie == DEPOT or DEPOT in sortie.parents:
        raise BancErreur(f"{sortie} est dans le dépôt : les sorties d'un DCE n'y entrent pas, choisissez un dossier "
                         "hors du dépôt (ex. ~/banc/essais)")
    return sortie


def lancer_un(dossier: Dossier, dossier_sortie: Path, etape: str, plafond_eur: float,
              passe1_de: Optional[Path] = None, fabrique_client: Optional[Callable] = None) -> dict:
    """Une exécution : écrit ses fichiers dans `dossier_sortie` et rend le résumé (coût réel, durée, issue)."""
    from services import couts_ia, garde_cout, jetons
    from services.ai import dce_analyzer, modeles
    from services.ai.prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM

    dossier_sortie.mkdir(parents=True, exist_ok=True)
    analyseur = dce_analyzer.DCEAnalyzer()
    if fabrique_client is not None:
        analyseur.client = fabrique_client()     # simulation ou tests : aucun réseau
    entete = entete_lot(dossier.lot)
    resultats: dict = {"passe1": None, "passe2": None}
    issue, erreur = "termine", None
    t0 = time.monotonic()
    with jetons.collecter() as collecte, garde_cout.plafonner(plafond_eur):
        try:
            if etape in ("tout", "passe1"):
                skills1, _ = dce_analyzer._build_dce_skills(None)
                resultats["passe1"] = analyseur._run_pass_chunked(
                    dossier.passe1, DCE_PASS1_SYSTEM, "passe1-admin", skills1, None, "",
                    "Analyse des pièces administratives") if dossier.passe1 else {}
            elif passe1_de is not None:
                resultats["passe1"] = json.loads((passe1_de / "passe1.json").read_text(encoding="utf-8"))
            if etape in ("tout", "passe2"):
                exigences: list = []
                if dossier.passe2_commun:
                    skills_c, _ = dce_analyzer._build_dce_skills(None)
                    r2c = analyseur._run_pass_chunked(
                        dossier.passe2_commun, DCE_PASS2_SYSTEM, "passe2-commun", skills_c, None, entete,
                        "Analyse des pièces techniques", entete_apres=True, role=ROLE_PASSE_2)
                    exigences += r2c.get("requirements", [])
                    if r2c.get("partial_analysis"):
                        resultats["passe2_partielle"] = True
                if dossier.passe2:
                    skills_l, _ = dce_analyzer._build_dce_skills(dossier.lot)
                    r2 = analyseur._run_pass_chunked(
                        dossier.passe2, DCE_PASS2_SYSTEM, "passe2-lot", skills_l, None, entete,
                        "Analyse des pièces techniques", role=ROLE_PASSE_2)
                    exigences += r2.get("requirements", [])
                    if r2.get("partial_analysis"):
                        resultats["passe2_partielle"] = True
                resultats["passe2"] = {"requirements": exigences}
        except garde_cout.CoutMaxDepasse as e:
            issue, erreur = "arret_plafond", str(e)
        except Exception as e:   # noqa: BLE001 — le banc rend compte, il ne plante pas sans résumé
            issue, erreur = "erreur", f"{type(e).__name__}: {e}"
        lignes = list(collecte)
    duree = round(time.monotonic() - t0, 1)

    p1 = resultats["passe1"] or {}
    p2 = resultats["passe2"] or {}
    analyse = {
        "requirements": list(p1.get("requirements", [])) + list(p2.get("requirements", [])),
        "criteres_jugement": p1.get("criteres_jugement", []),
        "infos_marche": p1.get("infos_marche", {}),
        "_meta": {"elapsed_seconds": duree, "banc": True, "etape": etape,
                  "model": {r: modeles.modele_pour(r) for r in (ROLE_PASSE_1, ROLE_PASSE_2)}},
    }
    if p1.get("partial_analysis") or resultats.get("passe2_partielle"):
        analyse["partial_analysis"] = True
    for nom, contenu in (("passe1.json", p1), ("passe2.json", p2), ("analyse.json", analyse)):
        (dossier_sortie / nom).write_text(json.dumps(contenu, ensure_ascii=False, indent=1), encoding="utf-8")
    # Journal des jetons écrit depuis la collecte (hors collecte : rien n'est recompté), une ligne par appel, lisible
    # par scripts/couts_journal.py et le comparateur. L'écran mélange les fils ; ce fichier, jamais.
    (dossier_sortie / "jetons.log").write_text(
        "".join(jetons.ligne_jetons("banc", m, u) + "\n" for m, u in lignes), encoding="utf-8")
    cout_eur = round(sum(couts_ia.calculer(m, u)[1] for m, u in lignes), 4)
    resume = {"issue": issue, "erreur": erreur, "appels": len(lignes), "cout_eur": cout_eur, "duree_s": duree,
              "exigences": len(analyse["requirements"]), "plafond_eur": plafond_eur}
    (dossier_sortie / "resume.json").write_text(json.dumps(resume, ensure_ascii=False, indent=1), encoding="utf-8")
    return resume


def _comparer(dossier: Dossier, dossier_sortie: Path) -> Optional[dict]:
    if dossier.reference is None:
        return None
    spec = importlib.util.spec_from_file_location("banc_comparer", Path(__file__).with_name("banc_comparer.py"))
    bc = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("banc_comparer", bc)
    spec.loader.exec_module(bc)
    res = bc.comparer(bc.lire_analyse(dossier.reference), bc.lire_analyse(dossier_sortie / "analyse.json"),
                      dossier.pieces, journal_candidat=str(dossier_sortie / "jetons.log"))
    (dossier_sortie / "comparaison.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(bc.rendu_texte(res))
    return res


def main(argv: Optional[list[str]] = None, *, demander: Callable[[str], str] = input,
         fabrique_client: Optional[Callable] = None) -> int:
    p = argparse.ArgumentParser(description="Rejoue l'analyse d'un dossier de référence avec le modèle choisi.")
    p.add_argument("dossier")
    p.add_argument("--sortie", required=True, help="dossier des résultats, HORS du dépôt")
    p.add_argument("--nom", required=True, help="nom de l'essai (sous-dossier de --sortie)")
    p.add_argument("--modele-passe1", help="valeur de MODELE_ANALYSE_FIN pour cet essai")
    p.add_argument("--modele-passe2", help="valeur de MODELE_ANALYSE_RAPIDE pour cet essai")
    p.add_argument("--etape", choices=("tout", "passe1", "passe2"), default="tout")
    p.add_argument("--passe1-de", help="avec --etape passe2 : dossier d'un essai dont reprendre passe1.json")
    p.add_argument("--repetitions", type=int, default=1)
    p.add_argument("--plafond-eur", type=float, default=PLAFOND_DEFAUT_EUR,
                   help="plafond dur pour TOUTES les répétitions ensemble")
    groupe = p.add_mutually_exclusive_group()
    groupe.add_argument("--oui", action="store_true", help="ne pas demander de confirmation")
    groupe.add_argument("--simuler", action="store_true", help="aucun appel : faux client, analyse vide")
    a = p.parse_args(argv)
    try:
        if a.repetitions < 1 or a.plafond_eur <= 0:
            raise BancErreur("--repetitions ≥ 1 et --plafond-eur > 0")
        passe1_de = Path(a.passe1_de).expanduser().resolve() if a.passe1_de else None
        if passe1_de is not None and not (passe1_de / "passe1.json").is_file():
            raise BancErreur(f"{passe1_de}/passe1.json absent")
        sortie = _hors_du_depot(Path(a.sortie)) / a.nom
        if sortie.exists() and any(sortie.iterdir()):
            raise BancErreur(f"{sortie} existe déjà et n'est pas vide : choisissez un autre --nom")
        dossier = lire_dossier(a.dossier)
        modeles_resolus = poser_modeles(a.modele_passe1, a.modele_passe2)
        estimation = estimer(dossier, a.etape)
    except (BancErreur, OSError, ValueError) as e:
        print(f"Banc : {e}", file=sys.stderr)
        return 2

    total = round(estimation["eur"] * a.repetitions, 2)
    print(f"Dossier : {dossier.nom} ; étape : {a.etape} ; répétitions : {a.repetitions}")
    for role, r in estimation["par_role"].items():
        print(f"  {role} = {r['modele']} : {r['appels']} appels, environ {r['eur']:.2f} €")
    print(f"Estimation : {estimation['appels'] * a.repetitions} appels, environ {total:.2f} € "
          f"(prudente, sans rabais de cache) ; plafond dur : {a.plafond_eur:.2f} €")
    if a.simuler:
        fabrique_client = fabrique_client or _client_simule
        print("Simulation : aucun appel au modèle.")
    elif not a.oui and demander("Taper OUI pour lancer ces appels payants : ").strip() != "OUI":
        print("Annulé, aucun appel.")
        return 2

    restant = a.plafond_eur
    verdicts = []
    for n in range(1, a.repetitions + 1):
        cible = sortie if a.repetitions == 1 else sortie / f"repetition-{n}"
        resume = lancer_un(dossier, cible, a.etape, restant, passe1_de, fabrique_client)
        resume["modeles"] = modeles_resolus
        print(f"Essai {n} : {resume['issue']}, {resume['appels']} appels, {resume['cout_eur']:.4f} €, "
              f"{resume['duree_s']} s, {resume['exigences']} exigences")
        restant = round(restant - resume["cout_eur"], 4)
        if resume["issue"] != "termine":
            print(f"Arrêt : {resume['erreur']}", file=sys.stderr)
            return 2
        res = _comparer(dossier, cible)
        if res is not None:
            verdicts.append(res["accepte"])
        if restant <= 0 and n < a.repetitions:
            print("Plafond atteint : répétitions suivantes annulées.", file=sys.stderr)
            return 2
    return 0 if all(verdicts) else 1


if __name__ == "__main__":
    sys.exit(main())
