"""Sommaire du mémoire : champ TOC Word + résultat « en cache » rempli en deux passes.

Pourquoi deux passes : LibreOffice, sans interface, ne met pas à jour un champ
TOC créé par programme ; il imprime le résultat en cache tel quel. Et les
numéros de page ne se connaissent qu'une fois le document mis en page.

  passe 1 : le .docx porte un sommaire complet (titres connus à la
            construction) dont les numéros de page sont vides ; LibreOffice en
            fait un PDF ;
  entre   : on lit dans ce PDF la page de chaque titre (signets du PDF), et les
            titres que LibreOffice a laissés seuls en bas de page (`reprendre`) ;
  passe 2 : on écrit ces numéros dans le .docx et LibreOffice refait le PDF.
            La mise en page ne bouge pas : seul un chiffre s'ajoute à des lignes
            déjà là. Avec un titre laissé seul, il ouvre la page suivante et le
            nouveau PDF est relu : une passe de plus si un numéro a bougé.

Word, lui, recalcule le champ à l'ouverture (`w:updateFields`, champ « dirty »)
et à la touche F9. Le résultat en cache sert surtout au PDF.
"""
from __future__ import annotations

import io
import logging
import re
import unicodedata
import zipfile
from typing import Any, NamedTuple

from docx.document import Document as _Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from lxml import etree

logger = logging.getLogger(__name__)

NIVEAU_MAX = 2                       # le sommaire reprend les titres 1 et 2
INSTRUCTION_TOC = f'TOC \\o "1-{NIVEAU_MAX}" \\h \\z \\u'
_LARGEUR_UTILE_CM = 17.0
ECARTS, SERRES = (6, 2), (2, 0)      # points : au-dessus d'un chapitre, sous chaque ligne
_SIGNET = "_Toc_syn_"           # au début du nom des signets que le sommaire vise
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = f"{{{W_NS}}}"


# ─── Construction (dans le document en cours d'écriture) ───────────────────────

def _style_toc(doc: _Document, niveau: int, ecarts: tuple[int, int], police: str = "Calibri"):
    nom = f"TOC {niveau}"
    try:
        style = doc.styles[nom]
    except KeyError:
        style = doc.styles.add_style(nom, WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = doc.styles["Normal"]
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), police)
    pf = style.paragraph_format
    pf.space_after = Pt(ecarts[1])
    pf.space_before = Pt(ecarts[0] if niveau == 1 else 0)
    pf.left_indent = Cm(0 if niveau == 1 else 0.6)
    # numéro de page collé à droite, avec des points de conduite
    pf.tab_stops.add_tab_stop(Cm(_LARGEUR_UTILE_CM), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    style.font.bold = niveau == 1
    return style


def _titres(doc: _Document, apres) -> list[tuple[int, str, Any]]:
    """(niveau, texte, paragraphe) des titres 1 et 2 placés après `apres`."""
    trouves: list[tuple[int, str, Any]] = []
    vu = False
    for p in doc.paragraphs:
        if p._p is apres:
            vu = True
            continue
        if not vu:
            continue
        nom = p.style.name if p.style is not None else ""
        m = re.fullmatch(r"Heading ([1-9])", nom)
        if m and int(m.group(1)) <= NIVEAU_MAX and p.text.strip():
            trouves.append((int(m.group(1)), p.text.strip(), p))
    return trouves


def _fld(par, type_: str, *, sale: bool = False):
    e = OxmlElement("w:fldChar")
    e.set(qn("w:fldCharType"), type_)
    if sale:
        e.set(qn("w:dirty"), "true")      # Word recalcule ce champ à l'ouverture
    par.add_run()._r.append(e)


def _poser_signet(paragraphe, nom: str, ident: int):
    """Signet Word autour du texte d'un titre (cible du lien du sommaire)."""
    debut = OxmlElement("w:bookmarkStart")
    debut.set(qn("w:id"), str(ident))
    debut.set(qn("w:name"), nom)
    fin = OxmlElement("w:bookmarkEnd")
    fin.set(qn("w:id"), str(ident))
    p = paragraphe._p
    ppr = p.find(qn("w:pPr"))
    if ppr is not None:
        ppr.addnext(debut)
    else:
        p.insert(0, debut)
    p.append(fin)


def inserer_sommaire(doc: _Document, ancre, *, serre: bool = False) -> bool:
    """Remplace le paragraphe `ancre` (posé après la couverture) par le
    sommaire, construit d'après les titres 1 et 2 écrits après lui. Renvoie
    False (et retire l'ancre) s'il n'y a aucun titre. `serre` : ses lignes se
    rapprochent, ce qui épargne une page (`pages_memoire.sommaire_serre`)."""
    titres = _titres(doc, ancre)
    if not titres:
        ancre.getparent().remove(ancre)
        return False
    for niveau in range(1, NIVEAU_MAX + 1):
        _style_toc(doc, niveau, SERRES if serre else ECARTS)

    # La couverture est suivie d'une page de sommaire, puis des parties : un
    # saut de page avant le titre du sommaire et avant le premier titre.
    titre_toc = doc.add_paragraph()
    titre_toc.paragraph_format.page_break_before = True
    titre_toc.paragraph_format.space_after = Pt(12)
    r = titre_toc.add_run("Sommaire")
    r.bold = True
    r.font.size = Pt(18)
    r.font.color.rgb = RGBColor(0x11, 0x18, 0x27)   # encre neutre (mission finale DOCUMENTS)
    titres[0][2].paragraph_format.page_break_before = True

    entrees = []
    for k, (niveau, texte, para_titre) in enumerate(titres):
        signet = f"{_SIGNET}{k + 1:03d}"
        _poser_signet(para_titre, signet, k + 1)
        par = doc.add_paragraph(style=f"TOC {niveau}")
        if k == 0:
            _fld(par, "begin", sale=True)
            instr = OxmlElement("w:instrText")
            instr.set(qn("xml:space"), "preserve")
            instr.text = f" {INSTRUCTION_TOC} "
            par.add_run()._r.append(instr)
            _fld(par, "separate")
        # Mission finale DOCUMENTS : la ligne est un lien interne vers le signet du titre (sommaire
        # cliquable dans le PDF ; Word fait de même en recalculant le champ, interrupteur \h).
        lien = OxmlElement("w:hyperlink")
        lien.set(qn("w:anchor"), signet)
        lien.set(qn("w:history"), "1")
        for morceau in (texte, "\t", ""):    # le dernier : numéro de page, écrit à la passe 2
            run = par.add_run(morceau)
            lien.append(run._r)
        par._p.append(lien)
        if k == len(titres) - 1:
            _fld(par, "end")
        entrees.append(par._p)

    for el in [titre_toc._p, *entrees]:   # ces paragraphes ont été ajoutés en fin de corps
        ancre.addprevious(el)
    ancre.getparent().remove(ancre)

    # Word : mise à jour des champs à l'ouverture (avant <w:compat>, ordre du schéma)
    reglages = doc.settings.element
    if reglages.find(qn("w:updateFields")) is None:
        upd = OxmlElement("w:updateFields")
        upd.set(qn("w:val"), "true")
        for nom in ("w:hdrShapeDefaults", "w:footnotePr", "w:endnotePr", "w:compat", "w:rsids"):
            suivant = reglages.find(qn(nom))
            if suivant is not None:
                suivant.addprevious(upd)
                break
        else:
            reglages.append(upd)
    return True


def sans_sommaire(doc: _Document, ancre, *, apres_la_garde: bool) -> None:
    """Le mémoire très court (``limite_pages.presentation``) : ses titres gardent leurs signets, que `docx_to_pdf` relit."""
    titres = _titres(doc, ancre)
    for k, (_niveau, _texte_du_titre, para) in enumerate(titres):
        _poser_signet(para, f"{_SIGNET}{k + 1:03d}", k + 1)
    if apres_la_garde and titres:
        titres[0][2].paragraph_format.page_break_before = True
    ancre.getparent().remove(ancre)


# ─── Entre deux conversions ────────────────────────────────────────────────────

def _porte(docx_bytes: bytes, signe: str) -> bool:
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as z:
        return signe.encode() in z.read("word/document.xml")


def a_nos_titres(docx_bytes: bytes) -> bool:
    """La mise en page de Synorix, avec ou sans sommaire ; pas le cadre de l'acheteur."""
    return _porte(docx_bytes, _SIGNET)


def a_un_sommaire(docx_bytes: bytes) -> bool:
    """Celui que `inserer_sommaire` écrit ; pas celui d'un cadre de l'acheteur."""
    return _porte(docx_bytes, f'w:anchor="{_SIGNET}')


class _Titre(NamedTuple):
    p: etree._Element
    niveau: int
    texte: str


def _normaliser(texte: str) -> str:
    texte = unicodedata.normalize("NFKC", texte)
    return re.sub(r"\s+", " ", texte).strip().casefold()


def _serre(texte: str) -> str:
    return "".join(unicodedata.normalize("NFKC", texte).split())


def _texte(p: etree._Element) -> str:
    return "".join(t.text or "" for t in p.iter(f"{_W}t"))


def _style_id(p: etree._Element) -> str:
    st = p.find(f"{_W}pPr/{_W}pStyle")
    return st.get(f"{_W}val", "") if st is not None else ""


def _titres_ecrits(racine: etree._Element) -> list[_Titre]:
    """Tous les titres du corps, dans l'ordre."""
    titres = []
    for p in racine.iter(f"{_W}p"):
        m = re.fullmatch(r"Heading([1-9])", _style_id(p))
        if m and _texte(p).strip():
            titres.append(_Titre(p, int(m.group(1)), _texte(p).strip()))
    return titres


def _signets(lecteur) -> list[tuple[str, int]]:
    """(titre, numéro de page à partir de 1) de chaque signet du PDF, à plat, dans l'ordre."""
    resultat: list[tuple[str, int]] = []

    def parcourir(noeuds):
        for n in noeuds:
            if isinstance(n, list):
                parcourir(n)
            else:
                resultat.append((str(n.title), lecteur.get_destination_page_number(n) + 1))

    parcourir(lecteur.outline)
    return resultat


def _pages_des_titres(lecteur, titres: list[_Titre]) -> list[int | None]:
    """La page de chaque titre dans le PDF, par ses signets. Un titre sans signet reçoit None."""
    signets = _signets(lecteur)
    pages: list[int | None] = []
    curseur = 0
    for titre in titres:
        cible = _normaliser(titre.texte)
        trouve = None
        for k in range(curseur, len(signets)):
            if _normaliser(signets[k][0]) == cible:
                trouve = signets[k][1]
                curseur = k + 1
                break
        pages.append(trouve)
    return pages


_HAUT_DE_PAGE = 95                   # points sous le bord : un titre placé là ouvre sa page


def pages_des_parties(pdf_bytes: bytes, titres: list[str]) -> dict[str, tuple[int, int]]:
    """(première, dernière page) de chaque partie du mémoire, par son titre, d'après les signets de son PDF. Un titre qu'il n'a pas n'y
    est pas ; un PDF illisible n'en a aucun."""
    from pypdf import PdfReader

    try:
        lecteur = PdfReader(io.BytesIO(pdf_bytes))
        signets: list[tuple[str, int, int, bool]] = []      # titre, niveau, page, il ouvre cette page

        def parcourir(noeuds, niveau: int) -> None:
            for n in noeuds:
                if isinstance(n, list):
                    parcourir(n, niveau + 1)
                    continue
                page = lecteur.get_destination_page_number(n)
                haut = float(n.top) if n.top is not None else 0.0
                signets.append((_normaliser(str(n.title)), niveau, page + 1, haut >= float(lecteur.pages[page].mediabox.top) - _HAUT_DE_PAGE))

        parcourir(lecteur.outline, 1)
    except Exception as exc:  # noqa: BLE001 — sans les pages, le renvoi nomme encore la partie
        logger.warning("Pages du mémoire non lues dans son PDF (%s)", type(exc).__name__)
        return {}
    pages: dict[str, tuple[int, int]] = {}
    curseur = 0
    for titre in titres:
        k = next((k for k in range(curseur, len(signets)) if signets[k][0] == _normaliser(titre)), None)
        if k is None:
            continue
        curseur = k + 1
        _, niveau, debut, _ = signets[k]
        _, _, suivante, ouvre = next((s for s in signets[k + 1:] if s[1] <= niveau), ("", 0, len(lecteur.pages), False))
        pages[titre] = (debut, max(suivante - ouvre, debut))
    return pages


def _finit_la_page(texte_de_la_page: str, titre: str) -> bool:
    """Le titre occupe-t-il, à lui seul, les dernières lignes de la page (au-dessus de « Page 5 / 8 ») ?"""
    lignes = [ligne for ligne in map(_serre, texte_de_la_page.splitlines()) if ligne]
    if lignes and re.fullmatch(r"Page\d+/\d+", lignes[-1]):
        lignes.pop()
    cible, fin = _serre(titre), ""
    while lignes and len(fin) < len(cible):
        fin = lignes.pop() + fin
    return fin == cible


def _laisses_seuls(lecteur, titres: list[_Titre], pages: list[int | None]) -> list[int]:
    """Les rangs des titres restés au bas d'une page alors que leur texte ouvre la suivante.

    « Solidaire du suivant » l'interdit et Word s'y tient ; LibreOffice l'oublie parfois, selon la façon dont il a d'abord réparti les
    paragraphes. Un titre qui ferme une section (un dessin en paysage le suit) ou le document est à sa place."""
    seuls: list[int] = []
    for k in reversed(range(len(titres))):
        suivant = titres[k].p.getnext()
        if pages[k] is None or suivant is None or suivant.tag == f"{_W}sectPr" or titres[k].p.find(f"{_W}pPr/{_W}sectPr") is not None:
            continue
        if k + 1 < len(titres) and pages[k + 1] == pages[k]:
            seul = suivant is titres[k + 1].p and k + 1 in seuls       # une suite de titres reste ensemble
        else:
            seul = _finit_la_page(lecteur.pages[pages[k] - 1].extract_text(), titres[k].texte)
        if seul:
            seuls.append(k)
    return seuls[::-1]


def _numeroter(racine: etree._Element, numeros: list[int | None]) -> bool:
    """Écrit les numéros de page au bout des lignes du sommaire. False : ils y étaient déjà."""
    lignes = [p for p in racine.iter(f"{_W}p") if re.fullmatch(r"TOC[1-9]", _style_id(p))]
    change = False
    for ligne, numero in zip(lignes, numeros):
        runs = list(ligne.iter(f"{_W}r"))     # les runs d'une ligne sont dans son lien interne
        rang = next((k for k, run in enumerate(runs) if run.find(f"{_W}tab") is not None), len(runs))
        if rang + 1 >= len(runs):
            continue
        case, voulu = runs[rang + 1], "" if numero is None else str(numero)
        if _texte(case) == voulu:
            continue
        for t in case.findall(f"{_W}t"):
            case.remove(t)
        etree.SubElement(case, f"{_W}t").text = voulu
        change = True
    return change


def _ouvrir_une_page(p: etree._Element) -> bool:
    """Le titre en haut de la page suivante, sans l'espace qui le précède : comme s'il y était venu avec son texte.
    False : il ouvre déjà une page."""
    proprietes = p.find(f"{_W}pPr")
    if proprietes.find(f"{_W}pageBreakBefore") is not None:
        return False
    proprietes.insert(1, etree.Element(f"{_W}pageBreakBefore"))
    espace = proprietes.find(f"{_W}spacing")
    if espace is None:
        espace = etree.SubElement(proprietes, f"{_W}spacing")
    espace.set(f"{_W}before", "0")
    return True


def reprendre(docx_bytes: bytes, pdf_bytes: bytes, *, sauts: bool = True) -> bytes | None:
    """Le .docx à convertir de nouveau, d'après son PDF : les numéros de page du sommaire, et un saut de page devant le premier titre
    laissé seul (un seul à la fois : il déplace tout ce qui le suit). None : il n'y a rien à reprendre, ou le PDF ne se lit pas.

    ``sauts=False`` pour le Word remis : lui n'a que les numéros, Word place lui-même un titre avec son texte."""
    from pypdf import PdfReader

    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as z:
            racine = etree.fromstring(z.read("word/document.xml"))
            titres = _titres_ecrits(racine)
            lecteur = PdfReader(io.BytesIO(pdf_bytes))
            pages = _pages_des_titres(lecteur, titres)
            if not any(pages):
                return None
            seuls = _laisses_seuls(lecteur, titres, pages)
            # le sommaire reprend les titres de niveau <= NIVEAU_MAX, dans l'ordre ; un titre laissé seul est attendu à la page suivante
            change = _numeroter(racine, [page and page + (k in seuls) for k, (titre, page) in enumerate(zip(titres, pages))
                                         if titre.niveau <= NIVEAU_MAX])
            if sauts and seuls:
                change |= _ouvrir_une_page(titres[seuls[0]].p)
            if not change:
                return None
            sortie = io.BytesIO()
            with zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED) as out:
                for info in z.infolist():
                    out.writestr(info, etree.tostring(racine, xml_declaration=True, encoding="UTF-8", standalone=True)
                                 if info.filename == "word/document.xml" else z.read(info.filename))
            return sortie.getvalue()
    except Exception:  # noqa: BLE001 — jamais bloquer l'export : le PDF reste valable
        logger.warning("Sommaire : numéros de page non calculés", exc_info=True)
        return None
