"""La police et la taille que l'acheteur impose au mémoire (« 20 pages, police Arial, taille 9 ou 10 »), lues SANS IA dans son règlement.

Le Word les suit (`docx_exporter`), et le compte des pages aussi (`pages_memoire`) : un mémoire remis en d'autres lettres se fait reprocher
d'avoir gagné de la place. Seules se suivent les polices que LibreOffice sait dessiner aux mêmes largeurs ; d'une autre, la taille seule.
Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from services.listes_texte import FIN_FORTE, Texte, debut_de_phrase

CORPS = 11.0                    # celui du texte, dans la mise en page habituelle : les autres tailles en suivent la proportion


class Caracteres(NamedTuple):
    police: str = "Calibri"
    corps: float = CORPS
    mini: float = 0.0           # rien n'est écrit plus petit
    source: dict | None = None  # le passage qui le demande

    def taille(self, habituelle: float) -> float:
        """Celle que prend ici un texte de cette taille dans la mise en page habituelle, au demi-point."""
        return habituelle if self[1:3] == HABITUELS[1:3] else max(self.mini, round(2 * habituelle * self.corps / CORPS) / 2)

    def etirement(self, habituelle: float) -> float:
        """De combien s'élargit ici un texte de cette taille."""
        return _LARGEUR[self.police] * self.taille(habituelle) / habituelle


HABITUELS = Caracteres()

_LARGEUR = {"Calibri": 1.0, "Arial": 1.12, "Times New Roman": 1.0}         # de ses lettres, celles de Calibri valant 1 ; relevé sur un règlement
_CORPS_PAR_POLICE = {"Calibri": CORPS, "Arial": 10.0, "Times New Roman": 11.0}      # de même encombrement que l'habituel
_NOMS = {"calibri": "Calibri", "arial": "Arial", "helvetica": "Arial", "times": "Times New Roman"}
_POLICE = re.compile(r"\b(calibri|arial(?! narrow| black)|helvetica|times)\b")
_ANCRE = re.compile(r"\b(?:calibri|arial|helvetica|times new roman|polices?(?! d'? ?assurance)|(?:taille|corps|caracteres?)(?=[^.;\n]{0,40}\b\d{1,2}\b))\b")
_MEMOIRE = re.compile(r"\b(?:memoires?|notes?|notices?|offre technique|dossier technique|pages?)\b")
_AUTRE_PIECE = re.compile(r"\b(?:plannings?|plans?|panneaux?|etiquettes?|signaletique|fichiers? (?:dwg|autocad)|cartouches?|planches?)\b")
_N = r"(\d{1,2}(?:[.,]5)?)(?![\d.,]*\d)"
_PT = r"\s*(?:pts?|points?)?"
_PUIS = r"(?=\s*(?:$|[\n().,;:–—-]|(?:minimum|minimale?|mini?|maximum|maximale?|maxi?|au (?:moins|plus)|interligne|simple|sans|avec|pour|recto|et|ou|en|sur)\b))"
# « taille 10 », « Arial 11 », « corps 9,5 », « caractères d'au moins 11 points » : le nombre suit de près ce qu'il mesure.
_TAILLE = re.compile(rf"\b(?:taille|corps|police|caracteres?|calibri|arial|helvetica|roman|times)\b[^\d\n.;]{{0,45}}\n?[^\d\n.;]{{0,30}}?{_N}{_PT}"
                     rf"(?:\s*(?:ou|a|et|-)\s*{_N}{_PT})?{_PUIS}")
_AU_MOINS = re.compile(r"\b(?:min(?:i|imum|imale?)?|au moins|superieure? ou egale|inferieure? a|plus petite?|en dessous)\b")
_AU_PLUS = re.compile(r"^\W*(?:max(?:i|imum|imale?)?|au plus)\b")
_TAILLES = (8, 14)
_AVANT, _APRES = 400, 160       # en signes, autour du mot « police » : la phrase qui nomme le mémoire, et la taille à la ligne suivante


def caracteres_imposes(textes: Iterable[dict]) -> Caracteres:
    """Ceux que demande le premier des ``textes`` (``[{texte, source}]``, du plus fort au moins fort) qui en dit quelque chose ; à défaut les
    habituels."""
    for entree in textes:
        if lus := _lire(Texte(entree["texte"] or "")):
            caracteres, extrait = lus
            source = entree.get("source")
            return caracteres._replace(source={**source, "extrait": source.get("extrait") or extrait} if source else None)
    return HABITUELS


def _lire(t: Texte) -> tuple[Caracteres, str] | None:
    for ancre in _ANCRE.finditer(t.plie):
        debut = max(debut_de_phrase(t, ancre.start(), FIN_FORTE), ancre.start() - _AVANT)
        devant, ici = t.plie[debut:ancre.start()], t.plie[ancre.start():ancre.end() + _APRES]
        ici = ici[:fin.start()] if (fin := FIN_FORTE.search(ici)) else ici
        if not _MEMOIRE.search(devant + ici) or _AUTRE_PIECE.search(devant):
            continue
        police = _la_police(ici)
        tailles = police and _les_tailles(ici, police.start()) or _les_tailles(ici, 0)        # « Arial 10 ou Calibri 11 » : la sienne
        if police or tailles:
            fin = ancre.start() + max(police.end() if police else 0, tailles[2] if tailles else 0)
            return _choisir(police and _NOMS[police[1]], tailles), " ".join(t.brut[debut:fin].split())[-300:]
    return None


def _la_police(ici: str) -> re.Match[str] | None:
    """« Arial ou Calibri » : l'habituelle si l'acheteur l'admet, à défaut la première qu'il nomme."""
    noms = list(_POLICE.finditer(ici))
    return next((m for m in noms if _NOMS[m[1]] == HABITUELS.police), noms[0] if noms else None)


def _les_tailles(ici: str, debut: int) -> tuple[float, float | None, int] | None:
    """(la plus petite admise, la plus grande ou None, où elles finissent de s'écrire)."""
    m = _TAILLE.search(ici, debut)
    if not m:
        return None
    dites = sorted(float(n.replace(",", ".")) for n in m.groups() if n)
    if not _TAILLES[0] <= dites[0] <= dites[-1] <= _TAILLES[1]:
        return None
    if len(dites) == 1 and _AU_PLUS.search(ici[m.end():]):
        return 0.0, dites[0], m.end()
    au_moins = _AU_MOINS.search(m[0]) or _AU_MOINS.match(ici[m.end():].lstrip(" (,"))
    return dites[0], None if au_moins else dites[-1], m.end()


def _choisir(police: str | None, tailles: tuple[float, float | None, int] | None) -> Caracteres:
    police = police or HABITUELS.police
    corps, (mini, maxi, _) = _CORPS_PAR_POLICE[police], tailles or (0.0, None, 0)
    corps = max(corps, mini)
    return Caracteres(police, min(corps, maxi) if maxi else corps, mini)
