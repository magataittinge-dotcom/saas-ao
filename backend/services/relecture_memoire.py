"""« Relire mon mémoire » : un contrôle DÉTERMINISTE d'un mémoire rédigé (phase F, 0 € : aucun appel au modèle).

Fonction pure, sans base : elle reçoit le contenu du mémoire et ce que l'analyse a déjà lu (critères et
sous-critères du règlement de consultation, pièces de la checklist, liste des DTU autorisés, limite de pages
éventuelle) et rend UNE LISTE COURTE, une ligne par point à reprendre. Cinq contrôles :

  1. « À couvrir »  : chaque sous-critère du RC est abordé par un passage du mémoire (``passages_memoire``, le même rapprochement
     que les exigences du règlement) ; « À vérifier » quand un passage s'en approche seulement.
  2. « À citer »    : les pièces de l'offre technique demandées par le RC sont citées. Règle simple : les pièces
     de la checklist dont le type est un contenu de l'offre technique (planning, organigramme, références de
     travaux, effectifs) doivent apparaître par leur mot dans le mémoire. Les attestations et formulaires
     administratifs (Kbis, URSSAF, DC1…) n'ont pas à y être cités.
  3. « À compléter » : les informations que les passages « [À COMPLÉTER : …] » restants attendent, chacune une fois avec le nombre
     de ses passages (MÊME règle que l'export Word, ``docx_exporter``), plus la raison sociale de la page de garde quand elle est
     inconnue. Une information nommée se donne depuis la relecture (``informations_memoire``).
  4. « Hors liste autorisée » : les DTU cités qui ne sont pas dans la liste du lot (``dtu_autorises.regle_dtu``).
  5. « À resserrer » : la longueur dépasse la limite de pages du dossier (``limite_pages``). Sans limite lue, la
     ligne n'apparaît pas : rien n'est inventé.

Mots positifs seulement : jamais « manquant », « incomplet » ni « absent ».
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from services.accords import accord
from services.ai.dtu_autorises import trouver_dtu
from services.informations_memoire import attendues
from services.memoire_criteres import _est_prix
from services.passages_memoire import Memoire, Section, mots_du_sujet, noms_des_sections, sections_du_memoire
from services.plan_chapitres import points_enumeres

A_COUVRIR = "À couvrir"
A_VERIFIER = "À vérifier"
A_CITER = "À citer"
A_COMPLETER = "À compléter"
HORS_LISTE = "Hors liste autorisée"
A_RESSERRER = "À resserrer"

MESSAGE_RAS = ("Le mémoire aborde chaque sous-critère du règlement, cite les pièces attendues et ne contient "
               "aucun passage à compléter ni DTU hors liste.")

# Mots vides : n'identifient pas un sous-critère (« moyens humains ET matériels affectés AU chantier »).
_MOTS_VIDES = frozenset({
    "a", "au", "aux", "avec", "ce", "ces", "dans", "de", "des", "du", "en", "et", "la", "le", "les", "leur", "leurs",
    "l", "d", "s", "n", "qu", "ou", "par", "pour", "sur", "un", "une", "son", "sa", "ses", "est", "sont", "ete",
    "selon", "sous", "vers", "entre", "plus", "moins", "tres", "bien", "tout", "tous", "toute", "toutes",
})

# Pièces de l'offre technique, par type canonique de la checklist (checklist_typology) :
# (mots cherchés dans le mémoire, sections où la pièce a sa place : la première que ce mémoire a).
_PIECES_TECHNIQUES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "planning": (("planning", "calendrier"), ("respect_planning", "delai", "methodologie")),
    "organigramme_doc": (("organigramme",), ("organigramme", "roles_missions", "effectifs")),
    "attestation_travaux": (("reference", "references"), ("references", "historique")),
    "effectifs": (("effectif", "effectifs"), ("effectifs", "roles_missions", "organigramme")),
}

_LIBELLES_PIECES = {
    "planning": "Planning prévisionnel",
    "organigramme_doc": "Organigramme de l'entreprise",
    "attestation_travaux": "Références de travaux",
    "effectifs": "Déclaration des effectifs",
}


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texte or "") if not unicodedata.combining(c))


def _mot_simple(mot: str) -> str:
    """Pluriel simple retiré (« critères » = « critère », « travaux » = « travau » des deux côtés)."""
    if len(mot) > 3 and mot[-1] in "sx":
        return mot[:-1]
    return mot


def mots_significatifs(texte: str) -> list[str]:
    """Mots d'un texte, sans accents ni casse, sans mots vides, pluriel simple ramené au singulier."""
    brut = re.findall(r"[a-z0-9]+", _sans_accents(texte).lower())
    return [_mot_simple(m) for m in brut if m not in _MOTS_VIDES and len(m) > 1]


# ── 1. Sous-critères ───────────────────────────────────────────────────────────

def sous_criteres_du_rc(criteres: Any) -> list[tuple[str, str]]:
    """(critère, sous-critère) de ``projects.criteres_jugement``, hors prix (« Prix : DPGF, 5 % » ne se cherche pas dans un mémoire). Un critère
    sans sous-critère ne produit rien."""
    out: list[tuple[str, str]] = []
    for c in criteres if isinstance(criteres, list) else []:
        if not isinstance(c, dict) or _est_prix(str(c.get("nom") or "")):
            continue
        for sc in c.get("sous_criteres") or []:
            nom = sc.get("nom") if isinstance(sc, dict) else None
            if isinstance(nom, str) and nom.strip() and not _est_prix(nom):
                out.append((str(c.get("nom") or ""), nom.strip()))
    return out


# « Adéquation et qualité des moyens humains » : comment l'acheteur jugera, puis de quoi le mémoire parle.
_JUGE = r"(?:ad[ée]quation|pertinence|coh[ée]rence|qualit[ée]|clart[ée]|pr[ée]cision|cr[ée]dibilit[ée]|compl[ée]tude|suffisance)s?"
_JUGEMENT = re.compile(rf"\A\s*(?:(?:la|l['’])\s*)?{_JUGE}(?:\s*(?:,|et|/)\s*(?:(?:la|l['’])\s*)?{_JUGE})*\s+(?:du|des|de\s+la|de\s+l['’]|de|d['’]|entre)\b\s*", re.I)


def _points_notes(criteres: Any) -> Iterable[tuple[str, str]]:
    """(ce qui le contient, ce que le mémoire doit aborder) : un sous-critère, ou chacun des points qu'il énumère entre parenthèses, qu'aucun
    passage ne dirait tous."""
    for critere, nom in sous_criteres_du_rc(criteres):
        if points := points_enumeres(nom):
            yield from ((nom.partition("(")[0].strip(), point) for point in points)
        else:
            yield critere, nom


def _controle_sous_criteres(contenu: Any, criteres: Any, source: Optional[dict]) -> list[dict]:
    memoire = Memoire(contenu)
    lignes: list[dict] = []
    deja: set[frozenset[str]] = set()
    for critere, nom in _points_notes(criteres):
        mots = mots_du_sujet(_JUGEMENT.sub("", nom)) or mots_du_sujet(nom)
        if not mots or mots in deja:
            continue
        deja.add(mots)
        passage, aborde, proche = memoire.cherche(mots)
        if aborde:
            continue
        libelle, ancre = (A_VERIFIER, passage.ancre) if passage else (A_COUVRIR, proche or "preambule")
        lignes.append(_ligne("sous_critere", libelle, nom, ancre, source, detail=critere or None))
    return lignes


# ── 2. Pièces de l'offre technique ─────────────────────────────────────────────

def _controle_pieces(sections: list[Section], pieces: Iterable[dict], ancres: Iterable[str]) -> list[dict]:
    mots_memoire = {m for s in sections for m in mots_significatifs(s.texte)}
    lignes: list[dict] = []
    deja: set[str] = set()
    for p in pieces:
        type_ = p.get("type")
        if type_ not in _PIECES_TECHNIQUES or type_ in deja:
            continue
        deja.add(type_)
        mots, places = _PIECES_TECHNIQUES[type_]
        if any(_mot_simple(m) in mots_memoire for m in mots):
            continue
        ancre = next((f"sec-{cle}" for cle in places if f"sec-{cle}" in ancres), "preambule")
        lignes.append(_ligne("piece", A_CITER, _LIBELLES_PIECES[type_], ancre, p.get("source")))
    return lignes


# ── 3. Passages « À compléter » ────────────────────────────────────────────────

def _controle_a_completer(sections: list[Section], raison_sociale_vide: bool) -> list[dict]:
    lignes: list[dict] = []
    for info in attendues(sections):
        texte = info.libelle[:1].upper() + info.libelle[1:] or accord(info.nombre, "passage", "passages")
        ligne = _ligne("a_completer", A_COMPLETER, texte, info.ancres[0], None)
        ligne["nombre"] = info.nombre
        if info.libelle:
            ligne["information"] = info.libelle
            ligne["places"] = [{"ancre": a} for a in info.ancres]      # nommées par `relire_memoire`
        lignes.append(ligne)
    if raison_sociale_vide:
        # Même règle que l'export : la page de garde porte un passage de plus, compté.
        ligne = _ligne("a_completer", A_COMPLETER, "Raison sociale, page de garde", None, None)
        ligne["nombre"] = 1
        ligne["lien"] = "/company?rubrique=identite"
        lignes.append(ligne)
    return lignes


# ── 4. DTU hors liste ──────────────────────────────────────────────────────────

def _controle_dtu(sections: list[Section], autorises: set[str]) -> list[dict]:
    lignes: list[dict] = []
    vus: set[str] = set()
    for s in sections:
        for mention in trouver_dtu(s.texte):
            if mention.numero in autorises or mention.numero in vus:
                continue
            vus.add(mention.numero)
            lignes.append(_ligne("dtu", HORS_LISTE, f"DTU {mention.numero}", s.ancre, None))
    return lignes


# ── 5. Longueur ────────────────────────────────────────────────────────────────

def _controle_longueur(depassements: Iterable[tuple[Optional[str], Optional[dict]]]) -> list[dict]:
    return [_ligne("longueur", A_RESSERRER, dit, "preambule", source) for dit, source in depassements if dit]


# ── Assemblage ─────────────────────────────────────────────────────────────────

def _ligne(type_: str, libelle: str, texte: str, ancre: Optional[str], source: Optional[dict],
           detail: Optional[str] = None) -> dict:
    return {
        "type": type_, "libelle": libelle, "texte": texte,
        "ancre": ancre, "section": None,                   # nommée par `relire_memoire`
        "source": source if isinstance(source, dict) else None,
        "detail": detail,
    }


@dataclass
class Relecture:
    lignes: list[dict] = field(default_factory=list)

    def en_dict(self) -> dict:
        return {
            "lignes": self.lignes,
            "nombre": len(self.lignes),
            "message": MESSAGE_RAS if not self.lignes else None,
        }


def relire_memoire(
    contenu: dict[str, Any],
    *,
    criteres: Any = None,
    source_criteres: Optional[dict] = None,
    pieces: Iterable[dict] = (),
    dtu_autorises: Iterable[str] = (),
    depassement: Optional[str] = None,
    notes_trop_longues: Sequence[tuple[str, Optional[dict]]] = (),
    source_limite: Optional[dict] = None,
    raison_sociale_vide: bool = False,
) -> Relecture:
    """Le contrôle complet. ``pieces`` : ``[{type, source}]`` (type canonique de la checklist) ; ``depassement`` : « 25 pages pour 20 au
    plus » (``limite_pages.depassement``) ; ``source`` : ``{type: "champ", document, page, excerpt}`` ou ``{type: "exigence", id}`` (voir le
    routeur)."""
    sections = sections_du_memoire(contenu or {})
    noms = noms_des_sections(contenu)
    lignes = (
        _controle_sous_criteres(contenu, criteres, source_criteres)
        + _controle_pieces(sections, pieces, noms)
        + _controle_a_completer(sections, raison_sociale_vide)
        + _controle_dtu(sections, set(dtu_autorises))
        + _controle_longueur([(depassement, source_limite), *notes_trop_longues])
    )
    for ligne in lignes:
        for place in (ligne, *ligne.get("places", ())):
            place["section"] = noms.get(place["ancre"])
    return Relecture(lignes)
