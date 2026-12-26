"""La marque « contient du texte rédigé par une IA » du mémoire remis (règlement UE 2024/1689, article 50, § 2).

Qui vend un outil de rédaction doit marquer ce qu'il produit dans un format lisible par une machine, et donner à chacun le moyen
de le vérifier : la page publique `/verifier-un-document` (`frontend/src/lib/marqueIA.ts`). La marque est un terme du vocabulaire
public de l'IPTC, celui que lisent déjà les outils de contrôle. Elle ne nomme ni l'entreprise ni l'outil (décision du 2/11).

Des propriétés de fichier ne suivent pas un texte recopié : le filigrane que le fournisseur du modèle met dans les mots, à la
rédaction, est la seconde couche. Pas de signature C2PA : elle nommerait le signataire et casserait à la première retouche.

Le mémoire est marqué, le planning qui en est tiré, et le cadre Excel qui en cite les titres. Dans les fiches de « Mon entreprise », l'IA n'a fait que relire les mots du client (exception de
l'article 50 : assistance à la mise en forme) ; l'analyse reste à l'écran.
"""
import io
import logging
from xml.sax.saxutils import escape

from docx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from lxml import etree

from services.journaux import motif

logger = logging.getLogger(__name__)

PROPRIETE = "DigitalSourceType"
# « Composite including generative AI elements » : l'IA rédige ; les faits, les visuels et les retouches sont de l'entreprise.
VALEUR = "http://cv.iptc.org/newscodes/digitalsourcetype/compositeSynthetic"

_WORD = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" \
xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">\
<property fmtid="{{D5CDD505-2E9C-101B-9397-08002B2CF9AE}}" pid="2" name="{PROPRIETE}"><vt:lpwstr>{VALEUR}</vt:lpwstr></property>\
</Properties>"""

_XMP = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" \
xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{titre}</rdf:li></rdf:Alt></dc:title>
<dc:creator><rdf:Seq><rdf:li>{auteur}</rdf:li></rdf:Seq></dc:creator>
<Iptc4xmpExt:{propriete}>{valeur}</Iptc4xmpExt:{propriete}>
</rdf:Description></rdf:RDF></x:xmpmeta>
<?xpacket end="w"?>"""


def marquer_word(doc) -> None:
    """Une propriété personnalisée : dans Word, Fichier > Informations > Propriétés > Propriétés avancées, dernier onglet."""
    paquet = doc.part.package
    for ident in [i for i, lien in paquet.rels.items() if lien.reltype == RELATIONSHIP_TYPE.CUSTOM_PROPERTIES]:
        del paquet.rels[ident]          # celles du fichier de l'acheteur : une seule partie peut porter ce nom
    partie = Part(PackURI("/docProps/custom.xml"), CONTENT_TYPE.OFC_CUSTOM_PROPERTIES, _WORD.encode(), paquet)
    paquet.relate_to(partie, RELATIONSHIP_TYPE.CUSTOM_PROPERTIES)


def marquer_classeur(parties: dict[str, bytes]) -> dict[str, bytes]:
    """De même dans un classeur, donné partie par partie : la propriété, son type et son lien. Celles du fichier de l'acheteur s'en vont."""
    types, liens = etree.fromstring(parties["[Content_Types].xml"]), etree.fromstring(parties["_rels/.rels"])
    for el in [*types, *liens]:
        if el.get("PartName") == "/docProps/custom.xml" or el.get("Type") == RELATIONSHIP_TYPE.CUSTOM_PROPERTIES:
            el.getparent().remove(el)
    etree.SubElement(types, f"{{{types.nsmap[None]}}}Override", PartName="/docProps/custom.xml", ContentType=CONTENT_TYPE.OFC_CUSTOM_PROPERTIES)
    pris = {el.get("Id") for el in liens}
    ident = next(i for i in (f"rId{n}" for n in range(1, len(pris) + 2)) if i not in pris)
    etree.SubElement(liens, f"{{{liens.nsmap[None]}}}Relationship", Id=ident, Type=RELATIONSHIP_TYPE.CUSTOM_PROPERTIES, Target="docProps/custom.xml")
    return {**parties, "docProps/custom.xml": _WORD.encode(),
            **{nom: etree.tostring(racine, xml_declaration=True, encoding="UTF-8", standalone=True)
               for nom, racine in (("[Content_Types].xml", types), ("_rels/.rels", liens))}}


def marquer_pdf(pdf: bytes) -> bytes:
    """Les métadonnées XMP du PDF, que LibreOffice n'écrit pas : la marque, et le titre et l'auteur du fichier, qu'un lecteur y
    cherche d'abord. Le reste (pages, signets, structure, langue) est recopié tel quel.

    Un PDF que l'on ne sait pas marquer part sans marque : un dépôt n'attend pas, et le texte garde le filigrane."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject

    try:
        lecteur = PdfReader(io.BytesIO(pdf))
        infos = lecteur.metadata
        copie = PdfWriter(clone_from=lecteur)
        copie.pdf_header = lecteur.pdf_header
        copie.xmp_metadata = _XMP.format(titre=escape(infos.title or ""), auteur=escape(infos.author or ""),
                                         propriete=PROPRIETE, valeur=VALEUR).encode()
        copie.root_object["/Metadata"].get_object().update(
            {NameObject("/Type"): NameObject("/Metadata"), NameObject("/Subtype"): NameObject("/XML")})
        sortie = io.BytesIO()
        copie.write(sortie)
        return sortie.getvalue()
    except Exception as exc:  # noqa: BLE001
        logger.error("PDF du mémoire remis sans la marque IA (%s)", motif(exc))
        return pdf
