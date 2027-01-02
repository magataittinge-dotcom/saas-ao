"""Insertion des visuels dans un .docx : SVG vectoriel + PNG de repli + texte alternatif.

Word 365, 2019, 2021 et LibreOffice lisent le SVG (extension `asvg:svgBlip`,
Microsoft « Edit SVG images in Microsoft Office ») ; les versions plus anciennes
prennent le PNG de repli. Le texte alternatif (`descr`) sert l'accessibilité.
"""
from __future__ import annotations

import io

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm

from .texte import nettoyer

SVG_EXT_URI = "{96DAC541-7B7A-43D3-8B79-37D633B846F1}"
NS_ASVG = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"


def poser_image(run, octets: bytes, **cotes):
    """Une image dans la ligne, sans la marge que LibreOffice prête à celle qui n'en dit rien : 9 pt de chaque côté. Aussi large que le
    texte, l'image sortait d'autant à droite dans le PDF ; une image à gauche était décalée d'autant."""
    forme = run.add_picture(io.BytesIO(octets), **cotes)
    for cote in ("distT", "distB", "distL", "distR"):
        forme._inline.set(cote, "0")
    return forme


def inserer_svg_png(paragraphe, svg: str | bytes, png: bytes, largeur_cm: float,
                    texte_alt: str = ""):
    """Ajoute au paragraphe une image PNG portant le SVG en extension. Retourne la forme."""
    if isinstance(svg, str):
        svg = svg.encode("utf-8")
    run = paragraphe.add_run()
    forme = poser_image(run, png, width=Cm(largeur_cm))
    package = run.part.package
    n = sum(1 for p in package.iter_parts() if str(p.partname).endswith(".svg")) + 1
    partie = Part(PackURI(f"/word/media/visuel{n}.svg"), "image/svg+xml", svg, package)
    rid = run.part.relate_to(partie, RT.IMAGE)
    blip = forme._inline.graphic.graphicData.pic.blipFill.blip
    ext_lst = OxmlElement("a:extLst")
    ext = OxmlElement("a:ext")
    ext.set("uri", SVG_EXT_URI)
    ext.append(parse_xml(f'<asvg:svgBlip xmlns:asvg="{NS_ASVG}" {nsdecls("r")} r:embed="{rid}"/>'))
    ext_lst.append(ext)
    blip.append(ext_lst)
    texte_alt = nettoyer(texte_alt)
    if texte_alt:
        forme._inline.docPr.set("descr", texte_alt)
        forme._inline.graphic.graphicData.pic.nvPicPr.cNvPr.set("descr", texte_alt)
    return forme


def corps_de_la_marque(p, taille: float):
    """La marque de fin de paragraphe d'une cellule, au corps de son texte. À celui du document, elle rehausse dans Word la
    dernière ligne de la cellule, et fait toute la hauteur d'une cellule vide."""
    v = round(taille * 2)
    p._p.get_or_add_pPr().append(parse_xml(f'<w:rPr {nsdecls("w")}><w:sz w:val="{v}"/><w:szCs w:val="{v}"/></w:rPr>'))


RANGEES_SOLIDAIRES = 2      # au bas d'une page comme en haut de la suivante, un tableau n'a jamais une rangée toute seule


def tenir_les_rangees(table):
    """L'en-tête se répète en haut de chaque page, une page ne coupe pas une rangée et n'en laisse pas une seule d'un côté : un tableau de
    trois rangées ou moins reste entier. ``services/pages_memoire.py`` compte de même.

    LibreOffice, qui fait le PDF, perdait toute la suite du tableau quand l'en-tête insécable, ou la dernière des rangées tenues ensemble
    sous lui, entrait au bas d'une page sans son filet du bas mais pas avec. L'en-tête n'est donc pas dit insécable (ses paragraphes le
    sont, pour Word), et le filet sous cette rangée est celui du haut de la suivante : `tests/test_tableaux_dans_le_pdf.py`."""
    entete, *rangees = table.rows
    entete._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cellule in entete.cells:
        for p in cellule.paragraphs:
            p.paragraph_format.keep_with_next = p.paragraph_format.keep_together = True
    liees = {*range(RANGEES_SOLIDAIRES - 1), *range(len(rangees) - RANGEES_SOLIDAIRES, len(rangees) - 1)}
    for k, rangee in enumerate(rangees):
        rangee._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        if k in liees and k < len(rangees) - 1:
            for cellule in rangee.cells:
                for p in cellule.paragraphs:
                    p.paragraph_format.keep_with_next = True
    if len(rangees) > RANGEES_SOLIDAIRES:
        derniere, suivante = rangees[RANGEES_SOLIDAIRES - 1:RANGEES_SOLIDAIRES + 1]
        filet = table._tbl.tblPr.find(qn("w:tblBorders")).find(qn("w:insideH"))
        for tc in derniere._tr.tc_lst:
            _filet(tc, "bottom", {qn("w:val"): "nil"})
        for tc in suivante._tr.tc_lst:
            _filet(tc, "top", filet.attrib)


def _filet(tc, cote: str, traits) -> None:
    """Le filet d'un côté d'une cellule, sauf si elle a déjà le sien."""
    pr = tc.get_or_add_tcPr()
    bords = pr.find(qn("w:tcBorders"))
    if bords is None:
        bords = OxmlElement("w:tcBorders")
        pr.append(bords)
    if bords.find(qn(f"w:{cote}")) is None:
        filet = OxmlElement(f"w:{cote}")
        filet.attrib.update(traits)
        bords.append(filet)


def ajouter_tableau(doc, tab: dict, legende: str | None = None):
    """Tableau Word natif : en-tête colorée répétée d'une page à l'autre.
    Le texte est celui des données saisies ; une seconde ligne (après « \\n ») est en gris."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    entetes, lignes, largeurs = tab["entetes"], tab["lignes"], tab["largeurs_cm"]
    couleur = tab.get("couleur", "#1E40AF").lstrip("#")
    table = doc.add_table(rows=1, cols=len(entetes))
    table.autofit = False
    tbl = table._tbl
    bordures = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>' + "".join(
            f'<w:{c} w:val="single" w:sz="4" w:space="0" w:color="C9D1DB"/>'
            for c in ("top", "left", "bottom", "right", "insideH", "insideV")) + "</w:tblBorders>")
    marges = parse_xml(
        f'<w:tblCellMar {nsdecls("w")}><w:top w:w="50" w:type="dxa"/><w:left w:w="100" w:type="dxa"/>'
        f'<w:bottom w:w="50" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>')
    tbl.tblPr.extend((bordures, marges))

    def remplir(cellule, texte, *, entete=False, largeur_cm=None):
        if largeur_cm:
            cellule.width = Cm(largeur_cm)
        p = cellule.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        corps_de_la_marque(p, 9)
        for i, morceau in enumerate(str(texte).split("\n")):
            if i:
                p.add_run().add_break()
            run = p.add_run(morceau)
            run.font.name = "Calibri"
            run.font.size = Pt(9 if i == 0 else 8.5)
            if entete:
                run.bold = True
                run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
            elif i:
                run.font.color.rgb = RGBColor(0x5D, 0x6A, 0x79)
        if entete:
            # Mission finale DOCUMENTS : fond clair et texte foncé (lisible imprimé en noir et blanc) ; la
            # couleur de l'entreprise devient le trait sous l'en-tête.
            tc_pr = cellule._tc.get_or_add_tcPr()
            tc_pr.append(parse_xml(
                f'<w:tcBorders {nsdecls("w")}><w:bottom w:val="single" w:sz="12" w:space="0" '
                f'w:color="{couleur}"/></w:tcBorders>'))
            tc_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="E5E7EB"/>'))

    for i, e in enumerate(entetes):
        remplir(table.rows[0].cells[i], e, entete=True, largeur_cm=largeurs[i])
    for ligne in lignes:
        cells = table.add_row().cells
        for i, v in enumerate(ligne):
            remplir(cells[i], v, largeur_cm=largeurs[i])
    for i, w in enumerate(largeurs):      # grille du tableau (LibreOffice lit tblGrid, pas les cellules)
        table.columns[i].width = Cm(w)
    tenir_les_rangees(table)
    if legende:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after = Pt(12)
        r = p.add_run(legende)
        r.font.name = "Calibri"
        r.font.size = Pt(9)
        r.font.italic = True
        r.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
    else:
        doc.add_paragraph().paragraph_format.space_after = Pt(2)     # la respiration de `docx_exporter` sous ses tableaux
    return table
