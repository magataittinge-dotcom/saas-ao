"""Les formulaires que l'acheteur a faits pour ce marché : plan d'action environnemental, engagement d'insertion, attestation à recopier.

Le dossier les donne à remplir, le règlement les demande sous leur nom, et aucun type de pièce ne les reconnaît : ils restent « Autre ».
Celui dont le nom de fichier dit la pièce d'une ligne en devient la trame : la ligne se remplit alors dans l'AO, comme un DC1, au lieu
d'attendre une pièce du coffre-fort. S'il est un cadre que le mémoire remplit, Synorix écrit la pièce : la ligne n'attend rien. Fonction
pure, sans base ; un doute ne rapproche rien."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import PurePath

from services.cahiers_acheteur import CADRE
from services.checklist_typology import DE_L_ACHETEUR, ChecklistLine
from services.document_tagger import get_documents_for_lot
from services.notes_remises import EXTRAIT
from services.sans_accents import sans_accents

_A_REMPLIR = (".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xls", ".xlsm", ".ods")
_FORMULAIRE = re.compile(r"\b(?:formulaires?|modeles?|trames?|cadres?|imprimes?|a (?:completer|remplir)|vierges?|(?:declarations?|attestations?) (?:sur )?(?:l'? ?)?honneur)\b")
_HONNEUR = re.compile(r"\bdeclarations? (?:sur )?(?:l'? ?)?honneur\b")
# Ce qui ne dit pas de quelle pièce il s'agit ; un nombre non plus.
_VAGUES = frozenset("""a au aux avec ce ces d dans de des du en et l la le les ou par pour sa ses son sur un une
    acheteur annexe annexes apres attribution cadre candidat candidature completer consultation contrat cctp ccap dce document entreprise formulaire fourni imprime
    joindre joint lot marche modele notification notifier offre piece post projet rc reglement remettre remplir signe soumissionnaire titulaire trame type vierge""".split())
_SIGLE = re.compile(r"\b[A-Z]{3,8}\b")
# Il nomme la pièce demandée en tête ou entre parenthèses ; dans « Attestation de validité du DUME réutilisé », il n'en est que l'objet.
_SIGLE_DE_LA_PIECE = re.compile(r"(?:^\W*|\([^()]*?\b)([A-Z]{3,8})\b")


def _mots(nom: str) -> list[str]:
    """Ceux qui disent la pièce, dans l'ordre, au singulier."""
    return [m for mot in re.findall(r"[a-z]+", sans_accents(nom).lower()) if (m := mot if len(mot) < 4 else re.sub(r"[sx]$", "", mot)) not in _VAGUES]


def _dits(nom: str, sigle: re.Pattern = _SIGLE) -> tuple[frozenset[str], frozenset[str]]:
    """Les mots de la pièce, et ses sigles : « Plan d'action environnemental (PAE) », ou les initiales de ses mots."""
    mots = _mots(nom)
    sigles = {s.lower() for s in sigle.findall(sans_accents(nom))} | ({"".join(m[0] for m in mots)} if len(mots) > 2 else set())
    return frozenset(mots), frozenset(sigles)


def _accord(ligne: str, fichier: str) -> float:
    """De 0 (rien ne dit que ce fichier est cette pièce) à 1 (le même nom)."""
    demandes, sigles = _dits(ligne, _SIGLE_DE_LA_PIECE)
    nommes, du_fichier = _dits(fichier)
    if not demandes or not nommes:
        return 0
    if len(nommes) == 1 and nommes <= sigles or len(demandes) == 1 and demandes <= du_fichier:
        return 1
    communs = demandes & nommes
    if communs not in (demandes, nommes) or len(communs) < 2:
        return 0
    return len(communs) / len(demandes | nommes)


def _de_candidature(ligne: str, fichier: str) -> bool:
    """« Document unique de candidature » : aucun de ses mots ne dit une pièce à lui seul, le nom entier si."""
    return bool(DE_L_ACHETEUR.match(sans_accents(ligne).lower()) and DE_L_ACHETEUR.search(_nom_lu(fichier)))


def donne_sa_declaration(fichiers: list) -> bool:
    """L'acheteur joint son modèle de déclaration sur l'honneur : c'est lui qu'il attend, le DC1 ne le remplace pas."""
    return any(_HONNEUR.search(_nom_lu(p.file_name)) for p in fichiers)


def _nom_lu(fichier: str) -> str:
    return re.sub(r"[_\s-]+", " ", sans_accents(PurePath(fichier).stem).lower())


def avec_les_formulaires(lignes: list[ChecklistLine], fichiers: list, *, lot_ouvert: str | None, lots_du_rc: list[str]) -> list[ChecklistLine]:
    """Les lignes, celles des pièces propres à ce marché avec le formulaire que l'acheteur en donne parmi ces `fichiers`, « Autre » ou cadres."""
    possibles = [p for p in fichiers if PurePath(p.file_name).suffix.lower() in _A_REMPLIR or _FORMULAIRE.search(_nom_lu(p.file_name))]
    if not possibles:
        return lignes
    communs, paires = [p for p in possibles if p.related_lots == ["info"]], []        # « Note… » : rangée pour information d'après son nom
    for rang, ligne in enumerate(lignes):
        propre = (ligne.group, ligne.canonical_type) in (("fournir", "autre"), ("synorix", EXTRAIT))
        if ligne.trame_id or not propre and ligne.group != "completer":
            continue
        for piece in (*communs, *get_documents_for_lot(possibles, ligne.scope or lot_ouvert, lots_du_rc)):
            accord = 1 if _de_candidature(ligne.label, piece.file_name) else _accord(ligne.label, PurePath(piece.file_name).stem)
            if accord and (propre or piece.type != CADRE):
                paires.append((accord, rang, piece))
    rendues, pris = list(lignes), set()
    for accord, rang, piece in sorted(paires, key=lambda p: (-p[0], p[1], len(p[2].file_name), p[2].file_name)):
        if rang in pris or piece.id in pris:
            continue
        pris |= {rang, piece.id}
        type_ = "autre" if rendues[rang].canonical_type == EXTRAIT else rendues[rang].canonical_type
        rendues[rang] = replace(rendues[rang], canonical_type=type_, **{"group": "synorix"} if piece.type == CADRE else {"group": "completer", "trame_id": piece.id})
    return rendues
