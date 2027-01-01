"""Les annexes de l'acte d'engagement que le règlement nomme une à une : « annexe 1 : clause de confidentialité ; annexe 3 : livret de sécurité ».

Chacune est déjà dans le dossier. Écrite à la suite de l'acte, elle part avec lui : sa ligne ne demanderait qu'un fichier de plus. Le tableau
des prix aussi (« Le DPGF est en annexe 1 du CCAP »). Donnée à part sous son numéro (« Annexe 3 AE - Livret.pdf »), elle part telle quelle,
comme un CCAP demandé avec l'offre, ou se remplit si elle a de quoi l'être. Fonctions pures, sans base ; un doute laisse la ligne comme elle est."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import PurePath
from typing import Iterable, NamedTuple, Optional

from models.project import TYPE_AE
from services.accords import enumerer
from services.cahiers_acheteur import CAHIER
from services.checklist_typology import ChecklistLine
from services.sans_accents import sans_accents

ACTE = "acte_engagement"
_DE_L_ACTE = r"(?:(?:a|de)\s+l\W?\s*)?(?:ae|acte\s+d\W?\s*engagement)\b"
_DU_CAHIER = r"(?:(?:a|de|du|au)\s+)?(?:present\s+)?(?:c\W?c\W?a?\W?p|cahier\s+des\s+clauses\s+(?:administratives|particulieres))\b"
_NUMERO = r"\bannexe\s+(?:n\s?\W?\s?)?(\d{1,2})\b"
_DEMANDEE = re.compile(rf"{_NUMERO}\s+{_DE_L_ACTE}")
_DU_CCAP = re.compile(rf"{_NUMERO}\s+{_DU_CAHIER}")          # quand le CCAP est l'acte d'engagement
_CHEZ_ELLE = re.compile(rf"^\W*{_NUMERO}")                   # « Annexe 1 : bordereau des prix et délais », écrit dans l'acte
_EN_TETE = re.compile(r"^\W*annexe\s+(?:n\s?\W?\s?)?(\d{1,2})\b(?!\s*[.,]\d)(\W*\n.*|.*)$", re.M)
_DES_PRIX = re.compile(r"\b(?:prix|dpgf|bpu|dqe|tarif\w*|estimati\w+|financiere?)\b")
# « l'annexe insertion « Action d'insertion professionnelle » », « l'Annexe à l'acte d'engagement intitulée « … » » : par son titre, sans numéro
_NOMMEE = re.compile(r"\bannexe\b(?P<avant>[^«\"“]{0,80})[«\"“]\s*(?P<titre>[^»\"”]{6,})")
_DE_PLUS = 1            # mot que la demande ajoute au titre : « Action d'insertion professionnelle obligatoire »
_COLONNES = re.compile(r"\bprix\s+(?:unitaire|total)|\b(?:montant|total)\s+(?:total\s+)?(?:ht|h\.t|hors)\b|\bp\.?u\.?\s*(?:ht|h\.t)")
_AU_SOMMAIRE = re.compile(r"(?:\.{3,}|\t)\s*\d+\s*$")
_A_REMPLIR = re.compile(r"\b(?:signature|cachet)\b|(?:[._]{6,}|\bfait a\b.*)\s*$", re.M)
_LIBRES = (".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xls", ".xlsm", ".ods")
_ECRITE = 200           # moins que ça sous le titre : un renvoi (« voir document joint »), pas l'annexe
_TABLEAUX = ("bpu", "dqe", "dpgf")


class Annexe(NamedTuple):
    """Une annexe écrite à la suite de l'acte : les mots de son titre, et son texte sans accents, d'un seul tenant."""
    mots: set[str]
    des_prix: bool
    texte: str


def _plat(texte: Optional[str]) -> str:
    return sans_accents(texte or "").lower()


def numero_demande(ligne: ChecklistLine, acte: Optional[str] = None, cahier: bool = False) -> Optional[str]:
    """Le numéro de l'annexe de l'acte que demande cette ligne. Celle d'un tableau de prix ne le dit que dans son extrait. `acte` : le nom de
    l'acte à remplir ; `cahier` : c'est le CCAP."""
    if ligne.trame_id or ligne.canonical_type not in ("autre", *_TABLEAUX):
        return None
    dit = _plat(ligne.source_excerpt if ligne.canonical_type in _TABLEAUX else ligne.label)
    lu = _DEMANDEE.search(dit) or cahier and _DU_CCAP.search(dit) or (
        ligne.canonical_type in _TABLEAUX and acte and ligne.source_document == acte and _CHEZ_ELLE.search(dit))
    return lu[1] if lu else None


def _mots(texte: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", texte)) - {"annexe", "acte", "engagement", "clause", "clauses"}


def _ecrites(acte: str) -> dict[str, Annexe]:
    """Les annexes écrites à la suite de cet acte, par leur numéro."""
    texte = sans_accents(acte or "")
    plat = texte.lower()
    titres = [t for t in _EN_TETE.finditer(plat) if not _AU_SOMMAIRE.search(t[0])]
    fins = [*(t.start() for t in titres[1:]), len(plat)]
    return {t[1]: Annexe(_mots(t[2]), bool(_DES_PRIX.search(t[2]) and _COLONNES.search(plat, t.end(), fin)), " ".join(texte[t.start():fin].split()))
            for t, fin in zip(titres, fins) if len(plat[t.end():fin].strip()) >= _ECRITE}


def _portee_par(ligne: ChecklistLine, piece, annexes: dict[str, Annexe]) -> Optional[str]:
    """Le numéro de l'annexe de cet acte que la ligne demande : son numéro et un mot de son titre, ou son titre en capitales."""
    numero = numero_demande(ligne, piece.file_name, piece.type != TYPE_AE)
    if annexe := annexes.get(numero or ""):
        mots = _mots(_plat(ligne.label))
        return numero if (annexe.des_prix if ligne.canonical_type in _TABLEAUX else mots & annexe.mots or not mots) else None
    if numero or ligne.trame_id or ligne.canonical_type != "autre":
        return None
    if (dite := _NOMMEE.search((ligne.label or "").lower())) and not re.search(_DU_CAHIER, _plat(dite["avant"])):
        mots = _mots(_plat(dite["titre"]))
        if nommees := [n for n, annexe in annexes.items() if len(annexe.mots) > 1 and annexe.mots <= mots and len(mots - annexe.mots) <= _DE_PLUS]:
            return nommees[0] if len(nommees) == 1 else None
    if ligne.source_document != piece.file_name:
        return None
    titre = " ".join(sans_accents(ligne.label).upper().split())
    return next((n for n, annexe in annexes.items() if len(titre) >= 12 and titre in annexe.texte), None)


def numero_du_fichier(nom: str) -> Optional[str]:
    """« Annexe 3 AE - Livret de sécurité.pdf » : 3."""
    lu = _DEMANDEE.search(re.sub(r"[\W_]+", " ", _plat(PurePath(nom).stem)))
    return lu and lu[1]


def avec_les_annexes(lignes: list[ChecklistLine], pieces: Iterable) -> list[ChecklistLine]:
    """Les lignes, sans celles des annexes que chaque acte d'engagement à remplir porte déjà ; les autres, avec leur fichier s'il est parmi les
    `pieces` du dossier."""
    pieces, actes = list(pieces), {l.trame_id for l in lignes if l.canonical_type == ACTE}
    dans_les_actes = [(p, _ecrites(p.extracted_text)) for p in pieces if p.id in actes]
    a_part: dict[str, list] = {}
    for piece in pieces:
        if piece.id not in actes and (lu := numero_du_fichier(piece.file_name)):
            a_part.setdefault(lu, []).append(piece)
    rendues, comprises = [], {}
    for ligne in lignes:
        numero = numero_demande(ligne)
        portees = [_portee_par(ligne, piece, annexes) for piece, annexes in dans_les_actes]
        if portees and all(portees):
            comprises[portees[0]] = comprises.get(portees[0]) or ligne.canonical_type in _TABLEAUX
        elif numero and ligne.canonical_type == "autre" and len(donnees := a_part.get(numero, [])) == 1:
            remplir = PurePath(donnees[0].file_name).suffix.lower() in _LIBRES or _A_REMPLIR.search(_plat(donnees[0].extracted_text))
            rendues.append(replace(ligne, group="completer", canonical_type="autre" if remplir else CAHIER, trame_id=donnees[0].id))
        else:
            rendues.append(ligne)
    if comprises:
        numeros = [f"{n} (tableau des prix)" if comprises[n] else n for n in sorted(comprises, key=int)]
        dites = f"annexe{'s' if len(numeros) > 1 else ''} {enumerer(numeros)} comprise{'s' if len(numeros) > 1 else ''}"
        rendues = [replace(l, label=f"{l.label}, {dites}") if l.canonical_type == ACTE else l for l in rendues]
    return rendues
