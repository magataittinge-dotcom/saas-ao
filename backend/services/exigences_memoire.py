"""B4 (PLAN § 7.3, reste) — chaque exigence de contenu technique du règlement pointe vers le paragraphe du mémoire
qui en parle, sinon « À couvrir ». Déterministe, sans IA, recalculé à chaque lecture (rien n'est écrit).

Quelles exigences : celles que l'analyse a classées « offre » (documents et contenu de l'offre) ou « critères de
notation », lues dans le RÈGLEMENT (le routeur garde celles dont le document source est un RC), avec leur source. Sont
écartées avant tout calcul celles qui ne demandent rien à écrire : les pièces et formulaires (DC1, DUME, acte
d'engagement, DPGF, attestations…), la forme (nombre de pages, police, langue, cadre à utiliser), les règles de la
consultation (validité des offres, variantes, lots, visite, dépôt, sous-traitants à déclarer), et tout ce qui parle de
prix (frontière chiffrage : ``memoire_criteres._est_prix``). Quand l'analyse a dit quelle pièce l'exigence demande
(``ComplianceItem.piece``), sa réponse passe avant ces mots : une pièce remise à part est dans la liste des pièces. Une exigence générale (« la valeur technique de l'offre »),
sans mot précis, se lit sur l'ensemble du mémoire : elle n'est pas listée (même règle que les sous-critères).

Le rapprochement est celui de ``passages_memoire`` : des mots, pas un sens. Il dit donc « Abordée », avec le passage à
relire, jamais que le mémoire y répond ; « À vérifier » quand le passage s'en approche seulement ; sinon « À couvrir »,
avec la section la plus proche, s'il y en a une.

Mots positifs seulement ; jamais « manquant », « incomplet » ni « absent ».
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from services.limite_pages import fixe_une_longueur
from services.memoire_markdown import en_clair
from services.memoire_criteres import _est_prix, _racines, _sans_accents
from services.passages_memoire import Memoire, mots_du_sujet
from services.pieces_demandees import AUCUNE

ABORDEE = "abordee"
A_VERIFIER = "a_verifier"
A_COUVRIR = "a_couvrir"
_LIBELLES = {ABORDEE: "Abordée", A_VERIFIER: "À vérifier", A_COUVRIR: "À couvrir"}
CATEGORIES_CONTENU = ("offre", "criteres_notation")
_EXTRAIT = 160
_TEXTE = 400

# Pièces, formulaires et forme : ce n'est pas le contenu du mémoire.
_PIECE_OU_FORME = re.compile(
    r"\b(?:dc\s?1|dc\s?2|dc\s?4|dume|acte\s+d.?\s?engagement|ae|dpgf|bpu|dqe|kbis|urssaf|attestations?|"
    r"certificats?\s+(?:fiscal|social)|signe[es]?|signature|formats?|police|a4|a3|exemplaires?|cle\s+usb|"
    r"plateforme|profil\s+(?:d.?\s?)?acheteur|plis?|fichiers?|dossiers?\s+electroniques?|nommer|nommage|"
    r"renseignements?\s+complementaires|questions?\s+ecrites?)\b")

# Les règles de la consultation : elles s'appliquent à l'offre, aucun paragraphe n'a à en parler.
_REGLE = re.compile(
    r"\b(?:validite|valables?)\b|\bmaintenir\s+(?:son|l.?\s?|leur)\s?offre|\blangue\s+francaise|\ben\s+francais\b|\bvariantes?\b|"
    r"\b(?:une?\s+)?offre\s+(?:distincte\s+|separee\s+)?(?:par|pour\s+chaque)\s+lot|\bun\s+ou\s+plusieurs\s+lots\b|"
    r"\bvoie\s+(?:electronique|dematerialisee)|\b(?:date|heure)s?\s+limites?\b|\bremise\s+des\s+(?:plis|offres)\b|"
    r"\bvisites?\b.{0,60}\b(?:obligatoire|conseillee|recommandee|preconisee|facultative|avant)\b|"
    r"\bsous[\s-]traitants?\s+(?:connus|proposes)|\bsous[\s-]traitance\s+est\s+envisagee|\bdeclar\w+.{0,40}\bsous[\s-]trait|"
    r"\bgroupements?\b.{0,60}\b(?:solidaires?|conjoints?)\b|\bcotraitan|\b(?:sans|aucune)\s+(?:modification|reserve)s?\b|\baccepte[es]?\b|"
    r"\bnotes?\s+(?:inferieure|superieure|eliminatoire|minimale?)s?\b")

# « … sur le cadre fourni par l'acheteur » : le support à utiliser. « Dans le cadre du chantier » n'en est pas un.
_SUPPORT = re.compile(
    r"(?:\b(?:sur|dans|selon|avec|via|utiliser|utilisant|renseigner|renseignant|completer|completant|respecter|suivre)\s+)?(?:exclusivement\s+)?"
    r"(?:\b(?:le|la|un|une|son|du)\s+|\bl.\s?)?\b(?:cadre|trame|modele|canevas|document)s?\s+(?:de\s+(?:memoire|reponse)|joint|fourni|type|impose|transmis|"
    r"remis|propose|annexe|prevu|ci-joint|du\s+dce|du\s+dossier)[^:;,.()]*")

# « Remplir obligatoirement l'annexe du critère 2 » : le cadre de l'acheteur, que la liste des pièces et l'export suivent déjà
_REMPLIR = re.compile(r"^\W*(?:remplir|completer|renseigner)\b[^:;]{0,40}\b(?:annexe|cadre|trame|grille|fiche)s?\b[^:;]*$"
                      r"|^\W*(?:remettre|joindre|fournir)\b[^:;]{0,20}\b(?:cadre|trame|grille)s?\b[^:;]{0,60}\b(?:complete|rempli|renseigne)e?s?\b[^:;]*$")

# Une consigne qui ne demande aucune pièce ne regarde le mémoire que si elle le nomme : « signaler toute erreur relevée dans le dossier »,
# « utiliser le même mode de transmission ».
_DU_MEMOIRE = re.compile(r"\b(?:memoires?|notes?|notices?|offre\s+technique|valeur\s+technique)\b")

# Une exigence qui fixe une longueur est de pure forme, sauf si elle dit aussi quoi écrire.
_LONGUEUR = _racines(
    "page feuille recto verso format total volume taille nombre maximum maximal maxi limite limiter depasser depassera exceder excedera "
    "annexe sommaire garde couverture matieres hors compris comprise inclus incluse"
)
_DIT_QUOI = re.compile(r"\b(?:decri|detaill|precis|expliqu|expos|developp|justifi|indiqu|mentionn|presente|compren[da]|contien|contenant)")


def _racines_contenu(texte: str) -> frozenset[str]:
    """Les mots précis de l'exigence, ce dont le mémoire doit parler. « Le mémoire ne dépassera pas 20 pages, hors annexes » n'en a aucun."""
    norme = _sans_accents(texte)
    racines = mots_du_sujet(_SUPPORT.sub(" ", norme))
    if not fixe_une_longueur(texte):
        return racines
    return racines - _LONGUEUR if _DIT_QUOI.search(norme) or elements_de_liste(texte) else frozenset()


def est_contenu_technique(e: dict) -> bool:
    """Exigence de contenu de l'offre technique (catégorie, pas de pièce à part, de forme ni de prix), avec une source."""
    texte = str(e.get("texte") or "").strip()
    if not texte or e.get("categorie") not in CATEGORIES_CONTENU or not e.get("source"):
        return False
    norm = _sans_accents(texte)
    piece = (e.get("piece") or {}).get("type")
    if piece not in (None, AUCUNE, "memoire_technique") or (piece == AUCUNE and e["categorie"] == "offre" and not _DU_MEMOIRE.search(norm)):
        return False
    if _est_prix(texte) or _PIECE_OU_FORME.search(norm) or _REGLE.search(norm) or (_REMPLIR.search(norm) and not _DIT_QUOI.search(norm)):
        return False
    return bool(_racines_contenu(texte))


def _extrait(texte: str) -> str:
    texte = en_clair(texte)
    return texte if len(texte) <= _EXTRAIT else texte[:_EXTRAIT].rsplit(" ", 1)[0] + " …"


# Ce qui ouvre un élément sans rien en dire : « et notamment la gestion des déchets », « détaillera le mode opératoire ».
_OUVERTURE = re.compile(r"^(?:et|ainsi que|y compris|notamment|dont|avec|(?:\w+(?:era|eront|ant|er)(?=\s+(?:l[ea]s?|l.|des|du|un|une)\b)))\s+", re.I)
_SEPARATEUR = re.compile(r"[,;]|\s[-–]\s|\n|\s+et\s+(?=(?:l[ea]s?|des|du|un|une|leurs?)\s|l['’])")


def _elements(suite: str) -> list[str]:
    elements = []
    for m in _SEPARATEUR.split(suite):
        m = m.strip(" .-–")
        while (reste := _OUVERTURE.sub("", m)) != m:
            m = reste
        if _racines_contenu(m):
            elements.append(m)
    return elements if len(elements) >= 2 else []


_ANNONCE = re.compile(r"\b(?:comprenant|détaillant|précisant|décrivant|indiquant|présentant|développant|exposant|expliquant|contenant)\s", re.I)


def elements_de_liste(texte: str) -> list[str]:
    """Une exigence qui énumère (« un mémoire comprenant : A, B, C », « sur le cadre fourni (A, B, C) », « en détaillant A, B et le C ») : ses
    éléments, chacun relié à part. Sinon []."""
    if ":" in texte:
        return _elements(texte.split(":", 1)[1])
    if entre_parentheses := re.search(r"\(([^()]*,[^()]*)\)", texte):
        return _elements(entre_parentheses.group(1))
    return _elements(texte[annonce.end():]) if (annonce := _ANNONCE.search(texte)) else []


def _relier(memoire: Memoire, texte: str) -> dict:
    """``{statut, libelle, ancre, section, paragraphe, extrait}`` d'une exigence ou d'un de ses éléments."""
    passage, aborde, proche = memoire.cherche(_racines_contenu(texte))
    statut = A_COUVRIR if passage is None else ABORDEE if aborde else A_VERIFIER
    lien = {"statut": statut, "libelle": _LIBELLES[statut], "ancre": proche, "section": memoire.noms.get(proche or ""), "paragraphe": None, "extrait": None}
    if passage:
        lien.update(ancre=passage.ancre, section=passage.section, paragraphe=passage.rang, extrait=_extrait(passage.texte))
    return lien


def relier_exigences(contenu: Any, exigences: Iterable[dict]) -> list[dict]:
    """``exigences`` : ``[{id, texte, categorie, source, piece}]`` dans l'ordre du règlement. Rend une ligne par exigence de
    contenu technique : ``{id, texte, source, statut, libelle, ancre, section, paragraphe, extrait, elements}``.

    Une exigence qui énumère (« comprenant : A, B, C ») vaut son élément le moins couvert ; ses ``elements`` disent lesquels
    (``{texte, statut, libelle, ancre, section, paragraphe, extrait}``) et la ligne pointe vers celui-là. Une phrase qui cite trois
    sujets sans les annoncer se lit de même quand aucun passage ne les réunit."""
    memoire = Memoire(contenu)
    lignes: list[dict] = []
    vues: set[frozenset[str]] = set()
    for e in exigences:
        if not est_contenu_technique(e):
            continue
        texte = str(e["texte"]).strip()
        cible = _racines_contenu(texte)
        if cible in vues:
            continue
        vues.add(cible)
        elements = elements_de_liste(texte)
        tete = None if elements else _relier(memoire, texte)
        if tete and tete["statut"] != ABORDEE and len(enumeres := _elements(texte)) >= 3:
            elements = enumeres
        reliees = [{"texte": t[:_TEXTE], **_relier(memoire, t)} for t in elements]
        if reliees:
            pire = max(reliees, key=lambda x: _ORDRE.index(x["statut"]))
            tete = {k: v for k, v in pire.items() if k != "texte"}
        lignes.append({"id": e.get("id"), "texte": texte[:_TEXTE], "source": e.get("source"), **tete, "elements": reliees})
    return lignes


_ORDRE = (ABORDEE, A_VERIFIER, A_COUVRIR)


def resume(lignes: list[dict]) -> dict:
    """Le bloc ``exigences`` de la relecture."""
    n = {statut: sum(1 for ligne in lignes if ligne["statut"] == statut) for statut in _ORDRE}
    return {"lignes": lignes, "abordees": n[ABORDEE], "a_verifier": n[A_VERIFIER], "a_couvrir": n[A_COUVRIR]}
