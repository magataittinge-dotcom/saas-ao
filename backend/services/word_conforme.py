"""Un Word se range avant de partir.

Le format fixe la place de chaque propriété dans un paragraphe, une cellule et un tableau. python-docx la respecte pour celles qu'il
écrit ; celles que le produit ajoute lui-même (bordures, fonds, marges) arrivaient en dernier. LibreOffice n'y regarde pas ; Word, qui
ne s'essaie pas ici, peut refuser un fichier mal rangé. Les ordres sont ceux du schéma officiel (ISO/IEC 29500, ``wml.xsd``).
"""
from __future__ import annotations

import io

from docx.oxml.ns import qn

_ORDRES = {
    "w:pPr": """pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs suppressAutoHyphens
        kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd snapToGrid spacing ind contextualSpacing
        mirrorIndents suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange""",
    "w:tblPr": """tblStyle tblpPr tblOverlap bidiVisual tblStyleRowBandSize tblStyleColBandSize tblW jc tblCellSpacing tblInd tblBorders shd
        tblLayout tblCellMar tblLook tblCaption tblDescription tblPrChange""",
    "w:tcPr": """cnfStyle tcW gridSpan hMerge vMerge tcBorders shd noWrap tcMar textDirection tcFitText vAlign hideMark headers cellIns
        cellDel cellMerge tcPrChange""",
    "w:tcMar": "top start left bottom end right",
    "w:tcBorders": "top start left bottom end right insideH insideV tl2br tr2bl",
}
_RANGS = {qn(conteneur): {qn(f"w:{nom}"): k for k, nom in enumerate(ordre.split())} for conteneur, ordre in _ORDRES.items()}


def enregistrer(doc) -> bytes:
    """Les octets du .docx, chaque propriété à sa place (corps, en-têtes, pieds de page et styles)."""
    for partie in doc.part.package.iter_parts():
        racine = getattr(partie, "element", None)
        for element in [] if racine is None else list(racine.iter(*_RANGS)):
            rangs = _RANGS[element.tag]
            element[:] = sorted(element, key=lambda e: rangs.get(e.tag, len(rangs)))
    zoom = doc.settings.element.find(qn("w:zoom"))
    if zoom is not None:
        zoom.set(qn("w:percent"), "100")        # obligatoire, et absent du modèle de python-docx
    octets = io.BytesIO()
    doc.save(octets)
    return octets.getvalue()
