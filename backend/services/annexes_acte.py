"""Les annexes de l'acte d'engagement que le règlement nomme une à une : « annexe 1 : clause de confidentialité ; annexe 3 : livret de sécurité ».

Chacune est déjà dans le dossier. Écrite à la suite de l'acte, elle part avec lui : sa ligne ne demanderait qu'un fichier de plus. Donnée à part
sous son numéro (« Annexe 3 AE - Livret.pdf »), elle part telle quelle, comme un CCAP demandé avec l'offre, ou se remplit si elle a de quoi
l'être. Fonctions pures, sans base ; un doute laisse la ligne comme elle est."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import PurePath
from typing import Iterable, Optional

from services.accords import enumerer
from services.cahiers_acheteur import CAHIER
from services.checklist_typology import ChecklistLine
from services.sans_accents import sans_accents

ACTE = "acte_engagement"
_DE_L_ACTE = r"(?:(?:a|de)\s+l\W?\s*)?(?:ae|acte\s+d\W?\s*engagement)\b"
_DEMANDEE = re.compile(rf"\bannexe\s+(?:n\s?\W?\s?)?(\d{{1,2}})\s+{_DE_L_ACTE}")
_EN_TETE = re.compile(r"^\W*annexe\s+(?:n\s?\W?\s?)?(\d{1,2})\b(?!\s*[.,]\d)(.*)$", re.M)
_AU_SOMMAIRE = re.compile(r"(?:\.{3,}|\t)\s*\d+\s*$")
_A_REMPLIR = re.compile(r"\b(?:signature|cachet)\b|(?:[._]{6,}|\bfait a\b.*)\s*$", re.M)
_LIBRES = (".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xls", ".xlsm", ".ods")
_ECRITE = 200           # moins que ça sous le titre : un renvoi (« voir document joint »), pas l'annexe


def _plat(texte: Optional[str]) -> str:
    return sans_accents(texte or "").lower()


def numero_demande(ligne: ChecklistLine) -> Optional[str]:
    """Le numéro de l'annexe de l'acte que demande cette ligne."""
    lu = _DEMANDEE.search(_plat(ligne.label)) if ligne.canonical_type == "autre" and not ligne.trame_id else None
    return lu and lu[1]


def _mots(texte: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", texte)) - {"annexe", "acte", "engagement", "clause", "clauses"}


def _ecrites(acte: str) -> dict[str, set[str]]:
    """Les annexes écrites à la suite de cet acte : leur numéro, les mots de leur titre."""
    texte = _plat(acte)
    titres = [t for t in _EN_TETE.finditer(texte) if not _AU_SOMMAIRE.search(t[0])]
    fins = [*(t.start() for t in titres[1:]), len(texte)]
    return {t[1]: _mots(t[2]) for t, fin in zip(titres, fins) if len(texte[t.end():fin].strip()) >= _ECRITE}


def numero_du_fichier(nom: str) -> Optional[str]:
    """« Annexe 3 AE - Livret de sécurité.pdf » : 3."""
    lu = _DEMANDEE.search(re.sub(r"[\W_]+", " ", _plat(PurePath(nom).stem)))
    return lu and lu[1]


def avec_les_annexes(lignes: list[ChecklistLine], pieces: Iterable) -> list[ChecklistLine]:
    """Les lignes, sans celles des annexes que chaque acte d'engagement à remplir porte déjà ; les autres, avec leur fichier s'il est parmi les
    `pieces` du dossier."""
    pieces, actes = list(pieces), {l.trame_id for l in lignes if l.canonical_type == ACTE}
    dans_les_actes = [_ecrites(p.extracted_text) for p in pieces if p.id in actes]
    a_part: dict[str, list] = {}
    for piece in pieces:
        if piece.id not in actes and (lu := numero_du_fichier(piece.file_name)):
            a_part.setdefault(lu, []).append(piece)
    rendues, comprises = [], []
    for ligne in lignes:
        numero = numero_demande(ligne)
        mots = _mots(_plat(ligne.label))
        if numero and dans_les_actes and all(numero in e and (mots & e[numero] or not mots) for e in dans_les_actes):
            comprises.append(numero)
        elif numero and len(donnees := a_part.get(numero, [])) == 1:
            remplir = PurePath(donnees[0].file_name).suffix.lower() in _LIBRES or _A_REMPLIR.search(_plat(donnees[0].extracted_text))
            rendues.append(replace(ligne, group="completer", canonical_type="autre" if remplir else CAHIER, trame_id=donnees[0].id))
        else:
            rendues.append(ligne)
    if comprises:
        numeros = sorted(set(comprises), key=int)
        dites = f"annexe{'s' if len(numeros) > 1 else ''} {enumerer(numeros)} comprise{'s' if len(numeros) > 1 else ''}"
        rendues = [replace(l, label=f"{l.label}, {dites}") if l.canonical_type == ACTE else l for l in rendues]
    return rendues
