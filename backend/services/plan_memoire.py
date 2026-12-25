"""Le plan du mémoire (B1) : proposé SANS IA, modifiable par le patron, puis validé.

Une « partie » du plan est une sous-section du mémoire (les 25 du modèle du générateur, ou une partie ajoutée
« ajout_<n> » rattachée à A, B ou C). Le service est pur : il reçoit les critères du RC et ce que le dossier demande,
il ne lit ni base ni fichier, il n'appelle aucun modèle.

Le plan a deux formes. Habituelle : les parties A, B, C du modèle (``proposer``). Celle de l'acheteur, quand il impose un
cadre ou annonce les parties du mémoire : chaque partie porte son ``chapitre`` (``{"id", "titre"}``), dans l'ordre de
l'acheteur (``services/plan_chapitres.py``).

- ``rattacher_criteres`` : pour chaque partie, les sous-critères du RC qu'elle sert (son sujet, ``services/sujets_memoire.py``, à
  défaut ses mots, AVANT toute rédaction), et ceux qu'aucune partie ne sert : « À couvrir ». Le critère prix est écarté avant
  tout calcul (frontière chiffrage) ;
- ``valider`` : la forme du plan (clés connues, titres, ordre A/B/C ou des chapitres, au moins une partie gardée).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from services.memoire_criteres import (
    PARTIES, _THEMES, _racines, _racines_precises, detailles, id_du_critere, unites_precises,
)
from services.structure_memoire import MODELE
from services.sujets_memoire import sujets

NOTE = "critere"                            # la source d'un chapitre qui répond à un sous-critère noté
MAX_PARTIES = 60
_MIN_GARDEES = 3                            # moins de parties servies par les critères seuls : le modèle entier
MAX_CHAPITRES = 30
MAX_TITRE = 120
MAX_TEXTE_LIBRE = 1000
FICHE_VIDE = {"references": None, "personnes": None, "materiel": None, "voulu": ""}


def parties_de_base() -> list[dict]:
    """Les 25 sous-sections du modèle du générateur, dans l'ordre du document, avec leur titre dans le Word."""
    return [{"cle": f"{partie}.{sous}", "partie": partie, "titre": titre} for partie, liste in MODELE.items() for sous, titre in liste]


_CLES_BASE = {p["cle"] for p in parties_de_base()}
_TITRES_BASE = {p["cle"]: p["titre"] for p in parties_de_base()}
_RE_AJOUT = re.compile(r"^(partie_[abc])\.ajout_([1-9]\d{0,3})$")


def _partie(cle: str, titre: str, attendue: str | None = None, chapitre: dict | None = None) -> dict:
    partie = {"cle": cle, "partie": cle.split(".")[0], "titre": titre, "retiree": False,
              "attendue": attendue, "fiche": dict(FICHE_VIDE)}
    return {**partie, "chapitre": chapitre} if chapitre else partie


# ── Proposition ───────────────────────────────────────────────────────────────

_POUR_A = _racines("entreprise presentation reference certification historique siege agence")
_POUR_B = _racines("demarrage interlocuteur planning delai securite dechet environnement qualite controle reception")


def _partie_d_une_attendue(racines: frozenset[str]) -> str:
    """Où ranger une partie nouvelle : B si elle parle d'organisation / suivi / sécurité / déchets, A si elle parle de
    l'entreprise, sinon C (méthodologie)."""
    if racines & _POUR_B:
        return "partie_b"
    if racines & _POUR_A:
        return "partie_a"
    return "partie_c"


def _theme_de(cle: str, titre: str) -> frozenset[str]:
    """Les mots d'une partie : ceux de son sujet dans le modèle, et ceux du titre qu'elle porte dans CE plan."""
    theme = _THEMES.get(cle, frozenset())
    return theme if titre == _TITRES_BASE.get(cle) else theme | _racines_precises(titre)


def proposer(criteres: Any, attendues: list[dict]) -> list[dict]:
    """Le plan proposé : les 25 parties du modèle, plus une partie nouvelle pour chaque partie annoncée par le dossier, et pour chaque
    sous-critère noté, qu'aucune partie du modèle ne traite.

    Plan court par défaut (décision du 3/11) : une partie du modèle est GARDÉE si elle sert au moins un sous-critère du
    règlement (hors prix) ou si le dossier l'annonce pour le mémoire ; une partie nouvelle annoncée est toujours gardée.
    Les autres restent dans le plan, décochées (``retiree``) : le patron les ajoute d'un geste. Quand rien ne permet de
    trier (aucune annonce, et l'essentiel de la note porte sur la « valeur technique » en général, ou sur le seul délai), le modèle
    entier est gardé : un mémoire d'une ou deux parties ne défend pas une offre.
    Ne sert que pour un plan NON enregistré : un plan enregistré par le patron n'est jamais recalculé."""
    plan = [_partie(p["cle"], p["titre"]) for p in parties_de_base()]
    annoncees: set[str] = set()
    suivant = 1      # numéro d'ajout UNIQUE dans tout le plan : les ancres « sec-ajout_<n> » du mémoire ne se doublent jamais
    for att in attendues or []:
        if traitees := {cle for s in sujets(att["libelle"]) for cle in s.gardees}:
            annoncees |= traitees         # déjà traitée : le plan l'indique par la source, sans partie en double
            continue
        partie = _partie_d_une_attendue(_racines_precises(att["libelle"]))
        plan.append(_partie(f"{partie}.ajout_{suivant}", att["libelle"][:MAX_TITRE], att["id"]))
        suivant += 1
    rattachement = rattacher_criteres(plan, criteres)
    servies = set(rattachement["par_partie"])
    for c in rattachement["a_couvrir"][:MAX_PARTIES - len(plan)]:
        plan.append(_partie(f"{c['partie']}.ajout_{suivant}", c["nom"][:MAX_TITRE]))
        suivant += 1
    a_garder = servies | annoncees
    if attendues or detailles(criteres) and len(servies) + suivant - 1 >= _MIN_GARDEES:
        for p in plan:
            if ".ajout_" not in p["cle"] and p["cle"] not in a_garder:
                p["retiree"] = True
    return valider(plan)


def reprendre(propose: list[dict], actuel: list[dict]) -> list[dict]:
    """Un autre plan proposé, sans perdre ce que l'entreprise a mis dans le sien : ses fiches, et les parties qu'elle a ajoutées."""
    plan = [dict(p) for p in propose]
    par_cle = {p["cle"]: p for p in plan if ".ajout_" not in p["cle"]}
    par_attendue = {p["attendue"]: p for p in plan if p["attendue"]}
    numero = max((int(p["cle"].split("ajout_")[1]) for p in plan if ".ajout_" in p["cle"]), default=0)
    chapitres = chapitres_du_plan(plan)
    for p in actuel:
        ajout = ".ajout_" in p["cle"]
        meme = par_attendue.get(p.get("attendue")) or par_cle.get(p["cle"])
        if meme and fiche_remplie(p.get("fiche")):
            meme.update(fiche=p["fiche"], retiree=meme["retiree"] and p["retiree"])
        elif not meme and ajout and not p["retiree"] and (not p.get("attendue") or fiche_remplie(p.get("fiche"))):
            numero += 1
            proche = chapitre_proche(plan, _racines_precises(p["titre"]))
            chapitre = {"id": proche, "titre": chapitres[proche]} if proche else None
            plan.append({**_partie(f"{p['partie']}.ajout_{numero}", p["titre"], None, chapitre), "fiche": p["fiche"]})
    return valider(plan[:MAX_PARTIES])


# ── Rattachement des sous-critères ────────────────────────────────────────────

def partie_proche(racines: frozenset[str]) -> str:
    """La partie A, B ou C dont les thèmes (sur les 25 parties du modèle, retirées comprises) recoupent le plus les mots
    d'un sous-critère ; sans recoupement, C (méthodologie)."""
    totaux = {p: 0 for p in PARTIES}
    for cle, theme in _THEMES.items():
        totaux[cle.split(".")[0]] += len(racines & theme)
    meilleur = max(PARTIES, key=lambda p: (totaux[p], p == "partie_c"))
    return meilleur if totaux[meilleur] > 0 else "partie_c"


def chapitre_proche(plan: list[dict], racines: frozenset[str]) -> str | None:
    """De même dans un plan par chapitres : celui dont les parties, décochées comprises, recoupent le plus ces mots ; à défaut
    celui de la méthodologie. None pour un plan sans chapitres."""
    notes: dict[str, int] = {}
    for p in plan:
        if chapitre := p.get("chapitre"):
            commun = racines & (_theme_de(p["cle"], p["titre"]) | _racines_precises(chapitre["titre"]))
            notes[chapitre["id"]] = notes.get(chapitre["id"], 0) + len(commun)
    if not notes:
        return None
    meilleur = max(notes, key=notes.__getitem__)
    methode = next((p["chapitre"]["id"] for p in plan if p["cle"] == "partie_c.methodologie"), meilleur)
    return meilleur if notes[meilleur] else methode


def _qui_servent(gardees: list[dict]) -> Callable[[str, str, frozenset[str]], list[str]]:
    """Pour un sous-critère, les parties gardées qui lui répondent : celles du chapitre qui porte son nom ; à défaut celles qui traitent son
    sujet ; à défaut celles qui emploient ses mots, ou la première du chapitre dont le titre les emploie. Une partie sur le même sujet vu
    autrement (« Matériel » de l'entreprise, « Matériels dédiés ») ne compte que si l'autre n'est pas là."""
    cles = {p["cle"] for p in gardees}
    themes = {p["cle"]: _theme_de(p["cle"], p["titre"]) for p in gardees}
    titres = {p["cle"]: {s.principale for s in sujets(p["titre"])} for p in gardees if p["titre"] != _TITRES_BASE.get(p["cle"])}
    chapitres: dict[str, list[str]] = {}
    tetes: dict[str, tuple[str, frozenset[str]]] = {}
    for p in gardees:
        if chapitre := p.get("chapitre"):
            chapitres.setdefault(chapitre["id"], []).append(p["cle"])
            tetes.setdefault(chapitre["id"], (p["cle"], _racines_precises(chapitre["titre"])))

    def servent(critere: str, nom: str, racines: frozenset[str]) -> list[str]:
        if siennes := chapitres.get(id_du_critere(critere, nom)):
            return siennes
        voulues: set[str] = set()
        for s in sujets(nom):
            directes = cles & {s.principale, *s.gardees} | {cle for cle, dits in titres.items() if s.principale in dits}
            voulues |= directes or cles & set(s.jumelles)
        return ([cle for cle in themes if cle in voulues] or [cle for cle, theme in themes.items() if racines & theme]
                or [cle for cle, mots in tetes.values() if racines & mots])
    return servent


def rattacher_criteres(plan: list[dict], criteres: Any) -> dict:
    """Pour chaque partie GARDÉE, les sous-critères hors prix qu'elle sert, et ceux qu'aucune partie gardée ne sert. Un sous-critère général
    (aucun mot précis) n'est pas compté, comme dans le mémoire rédigé."""
    servent = _qui_servent([p for p in plan if not p.get("retiree")])
    par_partie: dict[str, list[dict]] = {}
    a_couvrir, total, servis = [], 0, 0
    for critere, nom, poids in unites_precises(criteres):
        total += 1
        racines = _racines_precises(nom)
        parties = servent(critere, nom, racines)
        fiche = {"critere": critere, "nom": nom, "poids": poids}
        for cle in parties:
            par_partie.setdefault(cle, []).append(fiche)
        if parties:
            servis += 1
        else:
            # où proposer d'ajouter une partie pour lui
            a_couvrir.append({**fiche, "partie": partie_proche(racines), "chapitre": chapitre_proche(plan, racines)})
    return {"par_partie": par_partie, "a_couvrir": a_couvrir, "total": total, "servis": servis}


# ── Validation ────────────────────────────────────────────────────────────────

def _titre_propre(titre: Any) -> str:
    t = re.sub(r"[\x00-\x1f\x7f]", " ", str(titre or ""))
    return re.sub(r"\s+", " ", t).strip()


def cle_valide(cle: str) -> bool:
    return cle in _CLES_BASE or bool(_RE_AJOUT.match(cle or ""))


def chapitres_du_plan(plan: list[dict]) -> dict[str, str]:
    """``{identifiant: titre}`` dans l'ordre du plan ; vide pour un plan sans chapitres."""
    titres: dict[str, str] = {}
    for p in plan:
        if chapitre := p.get("chapitre"):
            titres.setdefault(chapitre["id"], _titre_propre(chapitre["titre"]))
    return titres


def _chapitres_valides(parties: list[dict]) -> dict[str, str]:
    titres = chapitres_du_plan(parties)
    if titres and not all(p.get("chapitre") for p in parties):
        raise ValueError("Rangez chaque partie dans un chapitre.")
    if not all(titres.values()):
        raise ValueError("Chaque chapitre a besoin d'un titre.")
    if len(titres) > MAX_CHAPITRES:
        raise ValueError(f"Un plan compte {MAX_CHAPITRES} chapitres au plus.")
    return titres


def valider(parties: list[dict]) -> list[dict]:
    """Le plan normalisé, ou ``ValueError`` (message pour le patron). Titres nettoyés (espaces, caractères de contrôle),
    parties regroupées par chapitre, sinon A, B, C, sans changer l'ordre à l'intérieur."""
    if len(parties) > MAX_PARTIES:
        raise ValueError(f"Un plan compte {MAX_PARTIES} parties au plus.")
    chapitres = _chapitres_valides(parties)
    vues: set[str] = set()
    ajouts: set[str] = set()
    sortie = []
    for p in parties:
        cle = p.get("cle") or ""
        if not cle_valide(cle):
            raise ValueError(f"Partie inconnue : {cle[:60]}")
        if cle in vues:
            raise ValueError(f"La partie « {cle} » figure deux fois.")
        vues.add(cle)
        if ".ajout_" in cle:
            numero = cle.split(".", 1)[1]
            if numero in ajouts:
                raise ValueError("Deux parties ajoutées ne peuvent pas porter le même numéro.")
            ajouts.add(numero)
        titre = _titre_propre(p.get("titre")) or _TITRES_BASE.get(cle, "")
        if not titre:
            raise ValueError("Chaque partie ajoutée a besoin d'un titre.")
        if len(titre) > MAX_TITRE:
            raise ValueError(f"Un titre compte {MAX_TITRE} caractères au plus.")
        propre = {**p, "cle": cle, "partie": cle.split(".")[0], "titre": titre,
                  "retiree": bool(p.get("retiree")), "attendue": p.get("attendue"),
                  "fiche": {**FICHE_VIDE, **(p.get("fiche") or {})}}
        propre.pop("chapitre", None)
        if chapitres:
            propre["chapitre"] = {"id": p["chapitre"]["id"], "titre": chapitres[p["chapitre"]["id"]]}
        sortie.append(propre)
    if not any(not p["retiree"] for p in sortie):
        raise ValueError("Gardez au moins une partie dans le plan.")
    rang = {identifiant: i for i, identifiant in enumerate(chapitres)}
    # tri stable : l'ordre dans chaque partie, ou dans chaque chapitre, est conservé
    sortie.sort(key=lambda p: rang[p["chapitre"]["id"]] if chapitres else PARTIES.index(p["partie"]))
    return sortie


# ── Vue pour l'écran ──────────────────────────────────────────────────────────

def _redite(demande: dict, sujet: Any, autres: list[dict]) -> bool:
    """L'analyse redit avec ses mots ce qu'une pièce demande : déjà lu dans la pièce elle-même, sur le même sujet."""
    source = demande["source"]
    return source.get("type") == "exigence" and any(
        a["source"].get("document") == source.get("document") and sujet in sujets(a["libelle"]) for a in autres)


def demandes(plan: list[dict], attendues: list[dict]) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    """Ce que le dossier annonce : par identifiant, et par partie du plan qui le traite (celle qui porte l'annonce, sinon celle du
    même sujet). Une rubrique devenue chapitre n'est dite que par son chapitre, et une demande n'est dite qu'une fois. Un sous-critère
    noté ne se dit que de son chapitre : ailleurs, ``rattacher_criteres`` le rattache déjà aux parties."""
    par_id = {x["id"]: x for a in attendues for x in (a, *a.get("sous", ()))}
    par_partie = {p["cle"]: [par_id[p["attendue"]]] for p in plan if p.get("attendue") in par_id}
    dites = {p.get("attendue") for p in plan} | set(chapitres_du_plan(plan)) | {i for i, d in par_id.items() if d["source"].get("type") == NOTE}
    retirees = {p["cle"]: p["retiree"] for p in plan}
    du_chapitre = {p["cle"]: [par_id[p["chapitre"]["id"]]] for p in plan if p.get("chapitre") and p["chapitre"]["id"] in par_id}
    for identifiant, demande in par_id.items():
        if identifiant in dites:
            continue
        for s in sujets(demande["libelle"]):
            candidates = [cle for cle in (s.principale, *s.jumelles) if cle in retirees]
            if not candidates:
                continue
            cle = min(candidates, key=retirees.__getitem__)
            if not _redite(demande, s, [*par_partie.get(cle, ()), *du_chapitre.get(cle, ())]):
                par_partie.setdefault(cle, []).append(demande)
    return par_id, par_partie


def _dite(demande: dict | None) -> dict | None:
    """Une demande de l'acheteur, à l'écran : ses mots, son numéro et l'endroit où il l'écrit."""
    return demande and {k: demande[k] for k in ("id", "libelle", "numero", "source", "poids") if k in demande}


def vue(plan: list[dict], criteres: Any, attendues: list[dict], limite_pages: dict | None) -> dict:
    """Le plan enrichi pour l'écran : sous-critères servis par partie, parties et chapitres annoncés par le dossier (avec leur
    source), « À couvrir », résumé. Tout est recalculé ; rien de cela n'est enregistré."""
    rattachement = rattacher_criteres(plan, criteres)
    par_id, annoncees = demandes(plan, attendues)
    parties = []
    for p in plan:
        propres = [_dite(a) for a in annoncees.get(p["cle"], [])]
        parties.append({
            **p,
            "chapitre": p.get("chapitre"),
            "titre_modele": _TITRES_BASE.get(p["cle"]),
            "sous_criteres": [{**s, "id": id_du_critere(s["critere"], s["nom"])}
                              for s in rattachement["par_partie"].get(p["cle"], []) if not p["retiree"]],
            "attendues": propres,
            "source": propres[0]["source"] if propres else None,
        })
    gardees = [p for p in plan if not p["retiree"]]
    fiches = sum(1 for p in gardees if fiche_remplie(p.get("fiche")))
    return {
        "parties": parties,
        "chapitres": [{"id": identifiant, "titre": titre, "demande": _dite(par_id.get(identifiant))}
                      for identifiant, titre in chapitres_du_plan(plan).items()],
        "a_couvrir": rattachement["a_couvrir"],
        "resume": {
            "parties": len(gardees), "retirees": len(plan) - len(gardees),
            "sous_criteres_total": rattachement["total"], "sous_criteres_servis": rattachement["servis"],
            "limite_pages": limite_pages["pages"] if limite_pages else None, "fiches_remplies": fiches,
        },
        "limite_pages": limite_pages,
    }


def fiche_remplie(fiche: dict | None) -> bool:
    """La fiche dit quelque chose : une case choisie (même une liste vide = un choix) ou une ligne libre."""
    f = fiche or {}
    return bool((f.get("voulu") or "").strip()) or any(f.get(k) is not None for k in ("references", "personnes", "materiel"))
