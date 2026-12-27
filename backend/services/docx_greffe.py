"""Écrire dans le Word d'un autre sans toucher à ses styles.

Les blocs s'écrivent d'abord dans un Word à part, avec les styles du mémoire ; ils sont ensuite portés dans le fichier de l'acheteur
avec ce dont ils ont besoin : une copie de leurs styles sous un autre nom (les siens gardent leur aspect), leurs numérotations et
leurs images. Pur : ni base, ni réseau."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.parts.numbering import NumberingPart
from docx.shared import Cm, Length

_VAL = qn("w:val")
_RELATIONS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_STYLES = {qn("w:pStyle"), qn("w:rStyle"), qn("w:tblStyle")}
_ENTRE_STYLES = {qn("w:basedOn"), qn("w:next")}
_CT_NUMEROTATION = "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"
_NOM = "Réponse"                # le nom des styles copiés, dans la liste de Word : « Réponse heading 1 »


class Greffe:
    """D'un Word de travail (`source`), dont le dernier bloc écrit part dans `cible`."""

    def __init__(self, source, cible):
        self.source, self.cible = source, cible
        self._styles: dict[str, str] = {}
        self._numeros: dict[str, str] = {}
        self._abstraits: dict[str, str] = {}
        self._relations: dict[str, str] = {}
        self._dessin = max((int(i) for i in cible.element.body.xpath("//wp:docPr/@id") if i.isdecimal()), default=0)
        self._normal = next(s.get(qn("w:styleId")) for s in source.styles.element.findall(qn("w:style"))
                            if s.get(qn("w:type")) == "paragraph" and s.get(qn("w:default")) in ("1", "true"))
        self._parties = {str(p.partname) for p in cible.part.package.iter_parts()}

    def ecrire(self, rendre: Callable, largeur_cm: float) -> list:
        """Les éléments que `rendre(document)` écrit sur une page de cette largeur, prêts à être placés dans la cible."""
        page = self.source.sections[-1]
        page.left_margin, page.right_margin = Length(0), Length(page.page_width - Cm(largeur_cm))
        corps = self.source.element.body
        deja = len(corps) - 1                           # le dernier élément est la mise en page
        rendre(self.source)
        ecrits = list(corps)[deja:-1]
        for el in ecrits:
            corps.remove(el)
            self._adopter(el)
        return ecrits

    def _adopter(self, el) -> None:
        for p in el.iter(qn("w:p")):
            pr = p.get_or_add_pPr()
            if pr.find(qn("w:pStyle")) is None:         # sans style, il prendrait le « Normal » de la cible
                style = OxmlElement("w:pStyle")
                style.set(_VAL, self._normal)
                pr.insert(0, style)
        for tableau in el.iter(qn("w:tblPr")):
            # Il dit lui-même ses bordures et ses marges. Avec un style en plus, LibreOffice oublie ces marges dès que les valeurs par défaut
            # de la cible portent une bordure ou un cadre de paragraphe (un cadre fait avec Pages) : le texte touchait les traits.
            style = tableau.find(qn("w:tblStyle"))
            if style is not None and None not in (tableau.find(qn("w:tblCellMar")), tableau.find(qn("w:tblBorders"))):
                tableau.remove(style)
        for e in list(el.iter()):
            if e.tag in _STYLES:
                e.set(_VAL, self._style(e.get(_VAL)))
            elif e.tag == qn("w:numId"):
                e.set(_VAL, self._numero(e.get(_VAL)))
            elif e.tag == qn("wp:docPr"):
                self._dessin += 1
                e.set("id", str(self._dessin))
            for attribut in [a for a in e.attrib if a.startswith(_RELATIONS)]:
                e.set(attribut, self._relation(e.get(attribut)))

    # ─── Styles ───────────────────────────────────────────────────────────────

    def _style(self, ident: str) -> str:
        if ident in self._styles:
            return self._styles[ident]
        racine = self.cible.styles.element
        pris = {s.get(qn("w:styleId")) for s in racine.findall(qn("w:style"))}
        original = next((s for s in self.source.styles.element.findall(qn("w:style")) if s.get(qn("w:styleId")) == ident), None)
        if original is None:
            return ident
        copie = deepcopy(original)
        neuf = _libre(f"Reponse{ident}", pris)
        self._styles[ident] = neuf
        copie.set(qn("w:styleId"), neuf)
        copie.set(qn("w:customStyle"), "1")
        copie.attrib.pop(qn("w:default"), None)
        nom = copie.find(qn("w:name"))
        nom.set(_VAL, _libre(f"{_NOM} {nom.get(_VAL)}", {n.get(_VAL) for n in racine.iter(qn("w:name"))}))
        for lien in copie.findall(qn("w:link")) + copie.findall(qn("w:aliases")):
            copie.remove(lien)
        if ident == self._normal:
            self._porter_les_defauts(copie)
        racine.append(copie)
        for e in list(copie.iter(*_ENTRE_STYLES)):
            e.set(_VAL, self._style(e.get(_VAL)))
        for e in copie.iter(qn("w:numId")):
            e.set(_VAL, self._numero(e.get(_VAL)))
        return neuf

    def _porter_les_defauts(self, normal) -> None:
        """Les valeurs par défaut du Word de travail, écrites dans la copie de son style « Normal » : la cible a les siennes."""
        defauts = self.source.styles.element.find(qn("w:docDefaults"))
        for genre in ("pPr", "rPr"):
            siennes = defauts.find(f"{qn(f'w:{genre}Default')}/{qn(f'w:{genre}')}") if defauts is not None else None
            propres = getattr(normal, f"get_or_add_{genre}")()
            for valeur in siennes if siennes is not None else ():
                deja = propres.find(valeur.tag)
                if deja is None:
                    propres.append(deepcopy(valeur))
                else:
                    for attribut, v in valeur.attrib.items():
                        if not attribut.endswith("Theme") and attribut not in deja.attrib:
                            deja.set(attribut, v)
        ecart = normal.pPr.find(qn("w:spacing"))
        for attribut, v in (("w:before", "0"), ("w:after", "0"), ("w:line", "240"), ("w:lineRule", "auto")):
            if ecart.get(qn(attribut)) is None:
                ecart.set(qn(attribut), v)

    # ─── Numérotations ────────────────────────────────────────────────────────

    def _numerotations(self):
        try:
            return self.cible.part.part_related_by(RT.NUMBERING).element
        except KeyError:
            partie = NumberingPart(PackURI(self._partie_libre("/word/numbering", "xml")), _CT_NUMEROTATION,
                                   parse_xml(f"<w:numbering {nsdecls('w')}/>"), self.cible.part.package)
            self.cible.part.relate_to(partie, RT.NUMBERING)
            return partie.element

    def _numero(self, ident: str) -> str:
        if ident == "0" or ident in self._numeros:
            return self._numeros.get(ident, ident)
        siennes, racine = self.source.part.numbering_part.element, self._numerotations()
        original = next((n for n in siennes.findall(qn("w:num")) if n.get(qn("w:numId")) == ident), None)
        if original is None:
            return "0"
        num = deepcopy(original)
        neuf = self._numeros[ident] = _suivant(racine, "w:num", "w:numId")
        num.set(qn("w:numId"), neuf)
        abstrait = num.find(qn("w:abstractNumId"))
        abstrait.set(_VAL, self._abstrait(siennes, racine, abstrait.get(_VAL)))
        fin = racine.find(qn("w:numIdMacAtCleanup"))
        racine.append(num) if fin is None else fin.addprevious(num)
        return neuf

    def _abstrait(self, siennes, racine, ident: str) -> str:
        if ident not in self._abstraits:
            copie = deepcopy(next(a for a in siennes.findall(qn("w:abstractNum")) if a.get(qn("w:abstractNumId")) == ident))
            neuf = self._abstraits[ident] = _suivant(racine, "w:abstractNum", "w:abstractNumId")
            copie.set(qn("w:abstractNumId"), neuf)
            for nom in ("w:nsid", "w:tmpl"):            # Word réunirait deux listes qui portent la même marque
                for e in copie.findall(qn(nom)):
                    copie.remove(e)
            premier = racine.find(qn("w:num"))          # le schéma veut les définitions avant les listes
            racine.append(copie) if premier is None else premier.addprevious(copie)
            for e in list(copie.iter(qn("w:pStyle"))):
                e.set(_VAL, self._style(e.get(_VAL)))
        return self._abstraits[ident]

    # ─── Images ───────────────────────────────────────────────────────────────

    def _relation(self, ident: str) -> str:
        if ident not in self._relations:
            lien = self.source.part.rels[ident]
            if lien.is_external:
                self._relations[ident] = self.cible.part.relate_to(lien.target_ref, lien.reltype, is_external=True)
            else:
                image = lien.target_part
                copie = Part(PackURI(self._partie_libre("/word/media/reponse", image.partname.ext)), image.content_type, image.blob,
                             self.cible.part.package)
                self._relations[ident] = self.cible.part.relate_to(copie, lien.reltype)
        return self._relations[ident]

    def _partie_libre(self, debut: str, extension: str) -> str:
        n = 1
        while f"{debut}{n}.{extension}" in self._parties:
            n += 1
        self._parties.add(f"{debut}{n}.{extension}")
        return f"{debut}{n}.{extension}"


def _suivant(racine, balise: str, attribut: str) -> str:
    return str(max((int(e.get(qn(attribut))) for e in racine.findall(qn(balise))), default=0) + 1)


def _libre(nom: str, pris: set[str]) -> str:
    n = 2
    voulu = nom
    while voulu in pris:
        voulu, n = f"{nom} {n}".replace(" ", "" if " " not in nom else " "), n + 1
    return voulu
