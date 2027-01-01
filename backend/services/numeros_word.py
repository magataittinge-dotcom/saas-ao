"""Les numéros et les puces des listes automatiques d'un Word : ceux d'un .docx ; ceux d'un .doc se lisent dans `numeros_doc.py`.

Word ne les écrit nulle part : l'article « 3.2 Délais » n'a dans le fichier que « Délais » et son rang dans une liste. Sans eux,
l'analyse ne pouvait citer aucun article d'un règlement en Word, une liste à puces se confondait avec le paragraphe qui la suit, et la
première colonne d'un tableau de lots arrivait vide.

Ce que Word calcule à l'affichage (ECMA-376, § 17.9) l'est ici, dans l'ordre du document : un compteur par niveau de chaque liste, remis
au départ par les niveaux au-dessus. Une puce s'écrit « - », quel que soit son dessin."""
from __future__ import annotations

import posixpath
import re
import zipfile
from typing import NamedTuple, Optional

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_VAL = _W + "val"
_PROPRIETES, _STYLE, _LISTE = _W + "pPr", _W + "pStyle", _W + "numPr"
_NUMERO, _NIVEAU, _MODELE = _W + "numId", _W + "ilvl", _W + "abstractNumId"
_MARQUE = _W + "rPr"
_RETIREE = (_W + "del", _W + "moveFrom")

_NIVEAUX = 9
_PARTIE_MAX = 16 * 1024 * 1024      # numérotation ou styles, décompressés ; ceux d'un vrai document font moins de 1 Mo
_LETTRES_MAX = 60                   # d'un numéro (« Article 12 - ») : un modèle forgé en écrirait des milliers par paragraphe
_NOMBRE_MAX = 99_999
_HERITAGE_MAX = 20                  # styles remontés pour trouver la liste d'un titre


class Niveau(NamedTuple):
    depart: int
    format: str
    modele: str                     # « %1.%2 »
    style: Optional[str]            # le style de paragraphe qui prend ce niveau (« Titre 2 »)
    reprise: Optional[int]          # ne repart qu'après ce niveau, compté à partir de 1 ; 0 : jamais
    en_chiffres: bool               # « Article II » puis « 2.1 », et non « II.1 »


def _val(parent, balise: str) -> Optional[str]:
    enfant = None if parent is None else parent.find(balise)
    return None if enfant is None else enfant.get(_VAL)


def _entier(brut: Optional[str]) -> Optional[int]:
    try:
        return max(0, min(int(brut or ""), _NOMBRE_MAX))
    except ValueError:
        return None


def _niveau(element) -> Niveau:
    chiffres = element.find(_W + "isLgl")
    return Niveau(_entier(_val(element, _W + "start")) or 0, _val(element, _W + "numFmt") or "decimal",
                  (_val(element, _W + "lvlText") or "")[:_LETTRES_MAX], _val(element, _STYLE), _entier(_val(element, _W + "lvlRestart")),
                  chiffres is not None and chiffres.get(_VAL, "1") not in ("0", "false", "off"))


def _niveaux(element) -> dict[int, Niveau]:
    lus = {_entier(n.get(_NIVEAU)): _niveau(n) for n in element.findall(_W + "lvl")}
    return {rang: niveau for rang, niveau in lus.items() if rang is not None and rang < _NIVEAUX}


_ROMAINS = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
            (5, "v"), (4, "iv"), (1, "i"))


def _ecrire(n: int, format_: str) -> str:
    if format_ in ("none", "bullet"):
        return ""
    if format_ in ("lowerLetter", "upperLetter") and 0 < n <= 26 * 4:
        ecrit = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)            # … y, z, aa, bb
    elif format_ in ("lowerRoman", "upperRoman") and 0 < n < 4000:
        ecrit = ""
        for valeur, signe in _ROMAINS:
            ecrit += signe * (n // valeur)
            n %= valeur
    elif format_ == "decimalZero":
        ecrit = f"{n:02d}"
    elif format_ == "ordinal":
        ecrit = f"{n}{'er' if n == 1 else 'e'}"
    else:
        ecrit = str(n)
    return ecrit.upper() if format_.startswith("upper") else ecrit


class Numeros:
    """Le numéro ou la puce de chaque paragraphe, demandés dans l'ordre du document."""

    def __init__(self, listes: Optional[dict] = None, departs: Optional[dict] = None, styles: Optional[dict] = None) -> None:
        self._listes: dict[str, tuple[str, dict[int, Niveau]]] = listes or {}       # modèle dont la liste vient, ses niveaux
        self._departs: dict[str, set[int]] = departs or {}                  # les niveaux où une liste repart, à leur première ligne
        self._styles: dict[str, tuple[Optional[str], Optional[int], Optional[str]]] = styles or {}      # liste, niveau, style dont il hérite
        self._compteurs: dict[str, dict[int, int]] = {}                     # par modèle : ses listes se suivent

    def __bool__(self) -> bool:
        return bool(self._listes)

    @classmethod
    def lire(cls, archive: zipfile.ZipFile, principale: str, parseur) -> Numeros:
        """Ceux d'un .docx ouvert. Une numérotation abîmée n'est pas suivie : le texte compte plus que ses numéros."""
        numeros = cls()
        try:
            liees = _parties_liees(archive, principale, parseur)
            if (listes := _racine(archive, liees["numbering"], parseur)) is not None:
                numeros._lire_listes(listes)
                if (styles := _racine(archive, liees["styles"], parseur)) is not None:
                    numeros._lire_styles(styles)
        except Exception:                   # les erreurs de lxml, de zlib et de zipfile n'ont pas de base commune
            return cls()
        return numeros

    def _lire_listes(self, racine) -> None:
        modeles, renvois, titulaires = {}, {}, {}
        for modele in racine.findall(_W + "abstractNum"):
            ident = modele.get(_MODELE)
            modeles[ident] = _niveaux(modele)
            if lien := _val(modele, _W + "numStyleLink"):
                renvois[ident] = lien
            if lien := _val(modele, _W + "styleLink"):
                titulaires[lien] = ident
        for liste in racine.findall(_W + "num"):
            ident, modele = liste.get(_NUMERO), _val(liste, _MODELE)
            modele = titulaires.get(renvois.get(modele), modele)
            if modele not in modeles:
                continue
            niveaux = modeles[modele]
            for change in liste.findall(_W + "lvlOverride"):
                rang, nouveau = _entier(change.get(_NIVEAU)), change.find(_W + "lvl")
                depart = _entier(_val(change, _W + "startOverride"))
                if rang not in niveaux:
                    continue
                niveau = niveaux[rang] if nouveau is None else _niveau(nouveau)
                if depart is not None:
                    niveau = niveau._replace(depart=depart)
                    self._departs.setdefault(ident, set()).add(rang)
                niveaux = {**niveaux, rang: niveau}
            self._listes[ident] = modele, niveaux

    def _lire_styles(self, racine) -> None:
        for style in racine.findall(_W + "style"):
            liste = style.find(f"{_PROPRIETES}/{_LISTE}")
            self._styles[style.get(_W + "styleId")] = _val(liste, _NUMERO), _entier(_val(liste, _NIVEAU)), _val(style, _W + "basedOn")

    def _place(self, ident: Optional[str], rang: Optional[int], style: Optional[str]) -> tuple[Optional[str], int]:
        """(liste, niveau) d'un paragraphe : les siens, sinon ceux de son style ou d'un style dont celui-ci hérite."""
        portes = []
        while style in self._styles and len(portes) < _HERITAGE_MAX and (ident is None or rang is None):
            portes.append(style)
            du_style, rang_du_style, style = self._styles[style]
            ident, rang = du_style if ident is None else ident, rang_du_style if rang is None else rang
        if rang is None and ident in self._listes:          # un titre dont seule la liste dit le niveau
            rang = next((r for r, niveau in self._listes[ident][1].items() if niveau.style in portes), None)
        return ident, rang or 0

    def devant(self, paragraphe) -> str:
        """« 3.2 », « b) » ou « - » ; vide hors d'une liste. Un paragraphe vide compte aussi : Word le numérote."""
        proprietes = paragraphe.find(_PROPRIETES) if self._listes else None
        if proprietes is None:
            return ""
        marque = proprietes.find(_MARQUE)
        if marque is not None and any(marque.find(balise) is not None for balise in _RETIREE):
            return ""                       # une ligne que le suivi des modifications a retirée ne compte pas
        propre = proprietes.find(_LISTE)
        return self.suivant(_val(propre, _NUMERO), _entier(_val(propre, _NIVEAU)), _val(proprietes, _STYLE))

    def suivant(self, ident: Optional[str], rang: Optional[int], style: Optional[str]) -> str:
        """Celui du paragraphe qui suit, d'après sa liste, son niveau et son style."""
        ident, rang = self._place(ident, rang, style)
        modele, niveaux = self._listes.get(ident, ("", {}))
        if rang not in niveaux:
            return ""
        compteurs = self._compteurs.setdefault(modele, {})
        if rang in self._departs.get(ident, ()):        # seul son niveau repart : « D.1 », et non « A.1 », sous la quatrième partie
            self._departs[ident].remove(rang)
            compteurs.pop(rang, None)
        for r in range(rang + 1):           # « 1.1 » sans ligne « 1 » avant elle : la suivante sera « 2 »
            if r in niveaux and (r not in compteurs or r == rang):
                compteurs[r] = compteurs[r] + 1 if r in compteurs else niveaux[r].depart
        for plus_bas in range(rang + 1, _NIVEAUX):
            if plus_bas in compteurs and ((reprise := niveaux[plus_bas].reprise) is None or rang < reprise):
                del compteurs[plus_bas]
        niveau = niveaux[rang]

        def valeur(trouve: re.Match) -> str:
            cible = int(trouve[1]) - 1
            return "" if cible > rang or cible not in niveaux else _ecrire(
                compteurs[cible], "decimal" if niveau.en_chiffres else niveaux[cible].format)

        ecrit = re.sub(r"%([1-9])", valeur, niveau.modele).strip()[:_LETTRES_MAX]
        if niveau.format == "bullet" or not any(c.isalnum() for c in ecrit):
            return "-" if ecrit else ""
        return ecrit


def _parties_liees(archive: zipfile.ZipFile, principale: str, parseur) -> dict[str, str]:
    """La numérotation et les styles du document, par les liens de sa partie principale ; à défaut, leur place habituelle."""
    dossier, nom = posixpath.split(principale)
    liees = {genre: posixpath.join(dossier, f"{genre}.xml") for genre in ("numbering", "styles")}
    liens = _racine(archive, posixpath.join(dossier, "_rels", f"{nom}.rels"), parseur)
    for lien in () if liens is None else liens:
        genre, cible = posixpath.basename(lien.get("Type") or ""), lien.get("Target")
        if genre in liees and cible:
            liees[genre] = posixpath.normpath(posixpath.join("/", dossier, cible)).lstrip("/")
    return liees


def _racine(archive: zipfile.ZipFile, nom: str, parseur):
    from lxml import etree

    try:
        partie = archive.getinfo(nom)
    except KeyError:
        return None
    return None if partie.file_size > _PARTIE_MAX else etree.fromstring(archive.read(partie), parser=parseur)
