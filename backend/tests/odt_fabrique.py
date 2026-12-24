"""Fabrique un .odt sans LibreOffice : son corps, en XML d'OpenDocument, dans une archive."""
import io
import zipfile

_NOMS = "".join(f' xmlns:{nom}="urn:oasis:names:tc:opendocument:xmlns:{suite}:1.0"' for nom, suite in (
    ("office", "office"), ("text", "text"), ("table", "table"), ("draw", "drawing"), ("svg", "svg-compatible")))


def odt(corps: str, avant: str = "") -> bytes:
    """`avant` : ce qui précède le document dans content.xml (une déclaration de type, un commentaire)."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", zipfile.ZIP_STORED)
        z.writestr("content.xml", f'<?xml version="1.0" encoding="UTF-8"?>\n{avant}<office:document-content{_NOMS}><office:automatic-styles/>'
                                  f"<office:body><office:text>{corps}</office:text></office:body></office:document-content>")
    return archive.getvalue()


def paragraphe(texte: str) -> str:
    return f"<text:p>{texte}</text:p>"


def tableau(*rangees: tuple) -> str:
    """Une cellule : son texte, ou None, recouverte par une fusion."""
    return "<table:table>" + "".join("<table:table-row>" + "".join(
        "<table:covered-table-cell/>" if texte is None else f"<table:table-cell>{texte if texte.startswith('<') else paragraphe(texte)}</table:table-cell>"
        for texte in rangee) + "</table:table-row>" for rangee in rangees) + "</table:table>"
