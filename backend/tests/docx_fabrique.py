"""Fabrique un .docx sans Word : son corps, ses listes et ses styles, en WordprocessingML, dans une archive."""
import io
import zipfile

_NOM = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_LIEN = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def docx(corps: str, listes: str = "", styles: str = "", numerotation: str = "word/numbering.xml", lien: str = "") -> bytes:
    """`numerotation` : la partie qui porte les listes ; `lien` : comment le document la désigne, s'il le fait."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for partie, racine, contenu in (("word/document.xml", "document", f"<w:body>{corps}<w:sectPr/></w:body>"),
                                        (numerotation, "numbering", listes), ("word/styles.xml", "styles", styles)):
            z.writestr(partie, f'<?xml version="1.0" encoding="UTF-8"?><w:{racine} xmlns:w="{_NOM}">{contenu}</w:{racine}>')
        if lien:
            z.writestr("word/_rels/document.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       f'<Relationship Id="rId9" Type="{_LIEN}/numbering" Target="{lien}"/></Relationships>')
    return archive.getvalue()


def _balise(nom: str, valeur) -> str:
    return "" if valeur is None else f'<w:{nom} w:val="{valeur}"/>'


def _rang(liste, niveau) -> str:
    return "" if liste is None and niveau is None else f"<w:numPr>{_balise('ilvl', niveau)}{_balise('numId', liste)}</w:numPr>"


def paragraphe(texte: str = "", liste=None, niveau=None, style=None, plus: str = "") -> str:
    ecrit = f'<w:r><w:t xml:space="preserve">{texte}</w:t></w:r>' if texte else ""
    return f"<w:p><w:pPr>{_balise('pStyle', style)}{_rang(liste, niveau)}{plus}</w:pPr>{ecrit}</w:p>"


def tableau(*rangees: tuple) -> str:
    """Une cellule : son texte, ou son paragraphe déjà écrit."""
    return "<w:tbl>" + "".join("<w:tr>" + "".join(
        f"<w:tc>{cellule if cellule.startswith('<') else paragraphe(cellule)}</w:tc>" for cellule in rangee) + "</w:tr>" for rangee in rangees) + "</w:tbl>"


def niveau(rang: int, modele: str, format_: str = "decimal", *, depart: int = 1, style=None, reprise=None, plus: str = "") -> str:
    return (f'<w:lvl w:ilvl="{rang}">{_balise("start", depart)}{_balise("numFmt", format_)}{_balise("lvlRestart", reprise)}'
            f'{_balise("pStyle", style)}{plus}{_balise("lvlText", modele)}</w:lvl>')


def modele(ident: int, *niveaux: str) -> str:
    return f'<w:abstractNum w:abstractNumId="{ident}">{"".join(niveaux)}</w:abstractNum>'


def liste(ident: int, modele_: int, **departs: int) -> str:
    """`n0=5` : cette liste repart à 5 au niveau 0."""
    return f'<w:num w:numId="{ident}">{_balise("abstractNumId", modele_)}' + "".join(
        f'<w:lvlOverride w:ilvl="{rang[1:]}">{_balise("startOverride", depart)}</w:lvlOverride>' for rang, depart in departs.items()) + "</w:num>"


def style(ident: str, liste=None, niveau=None, herite=None) -> str:
    return f'<w:style w:type="paragraph" w:styleId="{ident}">{_balise("basedOn", herite)}<w:pPr>{_rang(liste, niveau)}</w:pPr></w:style>'
