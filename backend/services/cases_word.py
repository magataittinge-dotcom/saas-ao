"""Les cases à cocher d'un Word de l'acheteur : celles de ses formulaires, anciennes ou nouvelles, et le signe « ☐ ». Ni base, ni réseau."""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

_T = qn("w:t")
_W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
CASE_2010 = f"{_W14}checkbox"
_LOT = re.compile(r"(?i)^[\s☐☒☑]*lot\s*(?:n\s?[°o]\s*)?0*(\d{1,2})\b")


def cases(p) -> list:
    """Ses cases à cocher : celles des formulaires de Word, anciennes ou nouvelles, sinon le signe « ☐ »."""
    return list(p.iter(qn("w:checkBox"))) or list(p.iter(CASE_2010)) or [t for t in p.iter(_T) if re.search("[☐☒☑]", t.text or "")]


def cochee(case) -> bool:
    if case.tag == _T:
        return "☐" not in case.text
    etats = (case.find(f"{_W14}checked"),) if case.tag == CASE_2010 else (case.find(qn("w:checked")), case.find(qn("w:default")))
    etat = next((e for e in etats if e is not None), None)
    return etat is not None and etat.get(f"{_W14}val" if case.tag == CASE_2010 else qn("w:val"), "1") not in ("0", "false", "off")


def cocher(case, oui: bool = True) -> None:
    if case.tag == _T:
        case.text = case.text.replace("☐", "☒", 1)
    elif case.tag == CASE_2010:
        if (etat := case.find(f"{_W14}checked")) is None:
            case.insert(0, etat := case.makeelement(f"{_W14}checked", {}))
        etat.set(f"{_W14}val", "1" if oui else "0")
        for t in next(case.iterancestors(qn("w:sdt"))).iter(_T):
            t.text = "☒" if oui else "☐"
    else:
        if (etat := case.find(qn("w:checked"))) is None:
            case.append(etat := OxmlElement("w:checked"))
        etat.set(qn("w:val"), "1" if oui else "0")


def cocher_le_lot(paragraphes: Sequence[tuple[object, str]], numero: str, a_l_acheteur: Callable[[str], bool] = lambda _: False) -> bool:
    """« ☐ Lot n° 5 : … », « ☐ Lot n° 6 : … », une case par lot : celle du lot auquel on répond. Une liste déjà cochée, celle où l'acheteur dit
    les lots qu'il attribue, et deux listes du même lot restent comme elles sont."""
    liste = [(i, int(m[1]), siennes[0]) for i, (p, texte) in enumerate(paragraphes)
             if (m := _LOT.match(texte)) and len(siennes := cases(p)) == 1]
    numeros = [n for _, n, _ in liste]
    if len(liste) < 2 or len(set(numeros)) < len(numeros) or not numero.isdigit() or int(numero) not in numeros or any(cochee(case) for *_, case in liste):
        return False
    if any(a_l_acheteur(texte) for _, texte in paragraphes[max(0, liste[0][0] - 8):liste[0][0]]):
        return False
    cocher(liste[numeros.index(int(numero))][2])
    return True
