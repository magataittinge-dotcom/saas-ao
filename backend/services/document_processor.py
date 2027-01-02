import io
import logging
import os
import posixpath
import zipfile
from pathlib import Path
from typing import Iterator, List, Optional, Tuple, Union

from services import cases_dessinees
from services.journaux import motif
from services.mots_coupes import recoller
from services.piece_scannee import en_partie
from services.pdf_lecture import ERREUR_MOT_DE_PASSE, PdfIllisible, delier, lire_document

from services.garde_archives import controler_archive_office, controler_tableur
from services.lecture_doc import texte_doc
from services.lecture_rtf import est_un_rtf, texte_rtf
from services.lecture_odt import lignes_odt, rangee
from services.lecture_ods import texte_cellule
from services.lecture_xls import feuilles_xls, ouvrir_xls
from services.lecture_xlsx import ouvrir_xlsx
from services.numeros_word import Numeros
from services.tableau_en_image import Images
from services.ole2 import SIGNATURE as SIGNATURE_OLE2
from services.tableur_formules import avertissement_formules, compter_formules_sans_valeur

logger = logging.getLogger(__name__)

# Une pièce : ses octets, ou le chemin du fichier déposé. Par le chemin, un gros PDF (au-delà
# de 16 Mio, voir pdf_lecture), un .docx ou un .xlsx est lu au fil de l'eau, sans être chargé
# en entier (dépôts de plusieurs centaines de Mo, extraits à 8 en parallèle, serveur de 4 Go).
Source = Union[bytes, str, "os.PathLike[str]"]

# Seuil « document scanné » : moins de N caractères par page lue en moyenne
# = pas de couche texte exploitable (PDF image). Déterministe, testé.
_SCANNED_AVG_CHARS_PER_PAGE = 15

SANS_TEXTE = (
    "Document scanné (aucune couche texte lisible) — "
    "exigences non extraites de ce fichier"
)
_WARN_UNREADABLE = (
    "Document non lisible (fichier corrompu ou format non reconnu) — "
    "texte non extrait de ce fichier"
)
_WARN_TABLEUR_ILLISIBLE = (
    "Tableur non lisible en l'état (classeur abîmé, protégé ou démesuré) — "
    "ouvrez-le dans votre tableur, enregistrez-le au format .xlsx puis redéposez-le"
)
_EXTENSIONS_TABLEUR = (".xlsx", ".xlsm", ".xls", ".ods")
# Texte d'un .ods envoyé à l'analyse, tous onglets confondus (revue de sécurité D1) : une DPGF de
# 20 000 lignes pèse ≈ 2 Mo de texte ; au-delà, la lecture s'arrête et le dépôt le dit.
_MAX_CARACTERES_TABLEUR = 5_000_000
EXTENSIONS_TEXTE = (".docx", ".doc", ".odt", ".rtf")
_MAX_DOC = 64 * 1024 * 1024        # un ancien Word se lit en entier
_WARN_TEXTE_ILLISIBLE = (
    "Document non lisible en l'état (fichier abîmé, protégé ou d'avant 1997) — "
    "ouvrez-le dans votre traitement de texte, enregistrez-le au format .docx ou PDF puis redéposez-le"
)
_WARN_PDF_PROTEGE = (
    "PDF protégé par un mot de passe — texte non extrait : "
    "déposez une version sans mot de passe"
)
_PAGES_ILLISIBLES_CITEES = 8


def _warn_pages_illisibles(numeros: Tuple[int, ...]) -> str:
    """« Page 12 illisible — … » : les pages lues qui ne se chargent pas, nommées."""
    suite = " — le texte des autres pages est extrait"
    if len(numeros) == 1:
        return f"Page {numeros[0]} illisible{suite}"
    if len(numeros) <= _PAGES_ILLISIBLES_CITEES:
        liste = ", ".join(str(n) for n in numeros[:-1]) + f" et {numeros[-1]}"
        return f"Pages {liste} illisibles{suite}"
    liste = ", ".join(str(n) for n in numeros[:_PAGES_ILLISIBLES_CITEES])
    return f"Pages {liste}… illisibles ({len(numeros)} pages){suite}"


class DocumentProcessor:
    """Extract text from PDF, DOCX, XLSX/XLS (BIFF inclus) files."""

    def extract(
        self,
        content: Source,
        filename: str,
        max_pages: Optional[int] = None,
        on_page=None,
    ) -> Tuple[str, Optional[int]]:
        """Contrat historique : (extracted_text, page_count).

        Always returns a string (never None) — empty string on failure."""
        text, pages, _warning = self.extract_ex(content, filename, max_pages, on_page)
        return text, pages

    def extract_ex(
        self,
        content: Source,
        filename: str,
        max_pages: Optional[int] = None,
        on_page=None,
        on_pages=None,
    ) -> Tuple[str, Optional[int], Optional[str]]:
        """(texte, pages, warning) — plus AUCUN échec d'extraction silencieux.

        content: les octets de la pièce, ou le chemin du fichier (préféré : lu au fil de
        l'eau, jamais chargé en entier).
        Le warning est un message UI PAR FICHIER (audit écart #3) : renseigné
        dès qu'un format censé porter du texte n'en a pas livré (scanné,
        corrompu, protégé par un mot de passe, pages illisibles).
        None = extraction saine. Ne lève jamais.

        max_pages: if set, only extract text from the first N pages (PDF only).
        on_page: optional callback (pages_done, total_pages) — progression
        RÉELLE intra-document pour les gros PDFs (barre d'upload).
        on_pages: optional callback (textes de TOUTES les pages, vides comprises)
        appelé quand un PDF a été lu en entier — l'ancrage des sources les
        reprend au lieu de relire le fichier."""
        lower = filename.lower()

        # Types jamais porteurs de texte (images, plans…) → pas de warning.
        if not lower.endswith((".pdf", ".txt") + EXTENSIONS_TEXTE + _EXTENSIONS_TABLEUR):
            return "", None, None

        try:
            text, pages, illisibles, avertissement = self._do_extract(
                content, lower, max_pages, on_page, on_pages)
        except PdfIllisible as e:
            logger.warning("Texte d'un PDF non extrait : %s", e.code)
            return "", None, _WARN_PDF_PROTEGE if e.code == ERREUR_MOT_DE_PASSE else _WARN_UNREADABLE
        except Exception as e:
            logger.warning("Texte d'une pièce %s non extrait : %s", Path(lower).suffix, motif(e))
            return "", None, (_WARN_TABLEUR_ILLISIBLE if lower.endswith(_EXTENSIONS_TABLEUR)
                              else _WARN_TEXTE_ILLISIBLE if lower.endswith(EXTENSIONS_TEXTE) else _WARN_UNREADABLE)

        # Un Word qui ne porte que des pages numérisées, collées en images
        if lower.endswith(EXTENSIONS_TEXTE) and not text.strip():
            return "", None, SANS_TEXTE

        if lower.endswith(".pdf"):
            # Un PDF sans aucune page n'a rien livré : non lisible (plan H §6, n° 1 —
            # PyMuPDF rendait 0 page sans avertissement pour un PDF tronqué).
            if not pages:
                return "", None, _WARN_UNREADABLE
            # PDF « scanné » : des pages mais quasi aucun texte → warning explicite.
            pages_read = min(max_pages, pages) if max_pages else pages
            if len(text.strip()) < _SCANNED_AVG_CHARS_PER_PAGE * max(pages_read, 1):
                return text, pages, SANS_TEXTE
            if illisibles:
                return text, pages, _warn_pages_illisibles(illisibles)

        return text, pages, avertissement

    def _do_extract(
        self, content: Source, lower: str, max_pages: Optional[int], on_page=None, on_pages=None
    ) -> Tuple[str, Optional[int], Tuple[int, ...], Optional[str]]:
        """(texte, pages, numéros des pages illisibles, avertissement d'un tableur, ou d'un PDF aux lettres perdues)."""
        if lower.endswith(".pdf"):
            return self._extract_pdf(content, max_pages, on_page, on_pages)
        elif lower.endswith(EXTENSIONS_TEXTE):
            return texte_word(content), None, (), None
        elif lower.endswith(".xls"):
            texte, avertissement = self._extract_xls_biff(content)
            return texte, None, (), avertissement
        elif lower.endswith((".xlsx", ".xlsm")):
            texte, avertissement = self._extract_xlsx(content)
            return texte, None, (), avertissement
        elif lower.endswith(".ods"):
            texte, avertissement = self._extract_ods(content)
            return texte, None, (), avertissement
        elif lower.endswith(".txt"):
            return _octets(content).decode("utf-8", errors="replace"), None, (), None
        return "", None, (), None

    def _extract_pdf(
        self, content: Source, max_pages: Optional[int] = None, on_page=None, on_pages=None
    ) -> Tuple[str, int, Tuple[int, ...], Optional[str]]:
        """PDFium (services/pdf_lecture) : texte au format de PyMuPDF, page par page."""
        def progression(fait: int, a_lire: int) -> None:
            try:
                on_page(fait, a_lire)
            except Exception:
                pass  # la progression ne casse jamais l'extraction

        lu = lire_document(content, max_pages=max_pages,
                           on_page=progression if on_page is not None else None)
        if on_pages is not None and len(lu.pages) == lu.total:
            try:
                on_pages(lu.pages)   # une entrée par page, vides comprises (numéros exacts)
            except Exception:
                pass  # le cache de l'ancrage ne casse jamais l'extraction
        return recoller("\n\n".join(t for t in lu.pages if t)), lu.total, lu.illisibles, en_partie(len(lu.pages), list(lu.sans_lettres))

    def _extract_xls_biff(self, content: Source) -> Tuple[str, Optional[str]]:
        """Vieux format Excel (BIFF, avant 2007) — xlrd (audit risque #1 :
        openpyxl le rejetait en silence). Fallback openpyxl pour les .xls
        qui sont en réalité des xlsx renommés."""
        controler_tableur(content)   # bombe de décompression : jamais ouverte
        try:
            lines = []
            for sheet in feuilles_xls(ouvrir_xls(content)):
                for rx in range(sheet.nrows):
                    row_text = "\t".join(
                        _texte_cellule_xls(c) for c in sheet.row(rx)
                        if c.value not in (None, "")
                    )
                    if row_text.strip():
                        lines.append(row_text)
            # BIFF enregistre toujours le résultat d'une formule : xlrd rend la valeur calculée.
            return "\n".join(lines), None
        except Exception:
            return self._extract_xlsx(content)

    def _extract_ods(self, content: Source) -> Tuple[str, Optional[str]]:
        """Tableur OpenDocument (.ods) lu comme un .xlsx : une ligne = les cellules non vides,
        séparées par une tabulation, feuilles à la suite. Sans odfpy (services/lecture_ods)."""
        from services.lecture_ods import _MAX_LIGNES_ODS, onglets_ods

        controler_tableur(content)   # bombe de décompression : jamais ouverte
        fichier = io.BytesIO(content) if isinstance(content, (bytes, bytearray)) else str(content)
        lines: List[str] = []
        coupe = False
        trop_long = False
        total = 0
        sans_valeur: list = []
        for _nom, rangees in onglets_ods(fichier, formules_sans_valeur=sans_valeur, lignes_repetees=False):
            lues = 0
            for row in rangees:
                lues += 1
                row_text = "\t".join(texte_cellule(c) for c in row if c not in (None, ""))
                if row_text.strip():
                    lines.append(row_text)
                    total += len(row_text) + 1
                    if total >= _MAX_CARACTERES_TABLEUR:
                        trop_long = True
                        break
            coupe = coupe or lues >= _MAX_LIGNES_ODS
            if trop_long:
                break
        avertissements = []
        if sans_valeur:
            avertissements.append(avertissement_formules(len(sans_valeur)))
        if coupe:
            avertissements.append(
                f"Tableur très long : les {_MAX_LIGNES_ODS:,} premières lignes de chaque feuille sont lues"
                .replace(",", " "))
        if trop_long:
            avertissements.append(
                f"Tableur très volumineux : les {_MAX_CARACTERES_TABLEUR // 1_000_000} premiers millions "
                "de caractères sont lus")
        return "\n".join(lines), (" — ".join(avertissements) or None)

    def _extract_xlsx(self, content: Source) -> Tuple[str, Optional[str]]:
        """(texte, avertissement). Les VALEURS calculées partent à l'analyse, jamais une formule
        (« =SOMME(B2:B9) ») : une cellule à formule sans valeur enregistrée est laissée de côté et
        comptée dans l'avertissement (D2)."""
        controler_tableur(content)   # bombe de décompression : jamais ouverte (garde W, bloc 1)
        # Un objet fichier, jamais un nom : openpyxl refuse un nom en .xls (le repli des
        # .xls qui sont des .xlsx renommés). read_only : lu au fil de l'eau.
        if isinstance(content, (bytes, bytearray)):
            fichier = io.BytesIO(content)
        else:
            fichier = open(content, "rb")
        try:
            wb = ouvrir_xlsx(fichier, data_only=True)
            try:
                lines = []
                for sheet in wb.worksheets:
                    for row in sheet.iter_rows(values_only=True):
                        row_text = "\t".join(texte_cellule(c) for c in row if c is not None)
                        if row_text.strip():
                            lines.append(row_text)
            finally:
                wb.close()
            fichier.seek(0)
            sans_valeur = compter_formules_sans_valeur(fichier)
        finally:
            fichier.close()
        return delier("\n".join(lines)), (avertissement_formules(sans_valeur) if sans_valeur else None)


def _texte_cellule_xls(cellule) -> str:
    """Une cellule .xls en texte : une erreur de calcul (#DIV/0!…) est un code chez xlrd, on rend
    son libellé ; le reste est la valeur calculée."""
    import xlrd

    if cellule.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(cellule.value, str(cellule.value))
    return texte_cellule(cellule.value)


def _octets(content: Source) -> bytes:
    """Les octets d'une pièce (formats lus en entier : .xls, .txt)."""
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    return Path(content).read_bytes()


# ─── Word (.docx) : le corps dans l'ordre, tableaux compris (B3) ────────────────
#
# python-docx ne lisait que `doc.paragraphs` : ni les tableaux (critères pondérés,
# liste des pièces, tableau des lots, cellules d'un cadre de réponse), ni les
# contrôles de contenu, ni les insertions suivies, ni les zones de texte. Il
# charge aussi toutes les parties du paquet en mémoire, images comprises.
#
# Ici, seule la partie principale est lue, directement dans l'archive, bloc par
# bloc (lxml.iterparse) : la mémoire reste celle d'un paragraphe ou d'un
# tableau, quelle que soit la taille du fichier.
#
# Forme du texte (la même pour l'extraction au dépôt et pour lot_detector) :
#   - un paragraphe = une ligne ; les paragraphes vides sont sautés ;
#   - une ligne de tableau = une ligne, cellules séparées par une tabulation
#     (comme les tableurs ci-dessus) ; une cellule fusionnée n'est lue qu'une
#     fois ; une ligne à une seule cellule (encadré de formulaire) garde ses
#     paragraphes, un par ligne ;
#   - un tableau imbriqué ou une zone de texte suit la ligne qui le porte.

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_CORPS = _W + "body"
_PARAGRAPHE = _W + "p"
_TABLEAU = _W + "tbl"
_LIGNE = _W + "tr"
_CELLULE = _W + "tc"
_PROPRIETES_CELLULE = _W + "tcPr"
_FUSION_VERTICALE = _W + "vMerge"
_FUSION_HORIZONTALE = _W + "hMerge"
_CONTROLE = _W + "sdt"
_CONTENU_CONTROLE = _W + "sdtContent"
_XML_PERSO = _W + "customXml"
_ZONE_DE_TEXTE = _W + "txbxContent"
_TEXTE = _W + "t"
_TABULATIONS = frozenset({_W + "tab", _W + "ptab"})
_SAUT = _W + "br"
_RETOUR = _W + "cr"
_TRAIT_INSECABLE = _W + "noBreakHyphen"
_VAL = _W + "val"
_TYPE = _W + "type"
_CASE, _COCHEE, _COCHEE_D_ORIGINE = _W + "checkBox", _W + "checked", _W + "default"
_SYMBOLE, _POLICE, _LETTRE = _W + "sym", _W + "font", _W + "char"
_VALEUR = _W + "val"

# Sous-arbres sans texte affiché : propriétés (dont les taquets de tabulation de
# w:pPr), texte supprimé ou déplacé ailleurs (révisions suivies), codes de
# champ, et la copie de repli d'un objet (mc:Fallback répète la zone de texte
# déjà lue dans mc:Choice).
_SANS_TEXTE = frozenset({
    _W + "pPr", _W + "rPr", _W + "sdtPr", _W + "sdtEndPr",
    _W + "del", _W + "moveFrom", _W + "instrText", _W + "delText",
    "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback",
})

_RELATION_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)

# Taille décompressée maximale de la partie principale. Mesuré sur de vrais
# formulaires Word : 11 à 26 octets de XML par caractère de texte ; un CCTP de
# 500 pages (≈ 1,5 million de caractères) ferait donc ≈ 25 Mo. Au-delà de
# 128 Mo, c'est une bombe de décompression (quelques Mo dans l'archive, des Go
# une fois ouverts) : le fichier est signalé non lisible.
_DOCX_PARTIE_MAX = 128 * 1024 * 1024
_DOCX_RELATIONS_MAX = 1024 * 1024


def texte_word(source: Source) -> str:
    """Le texte d'un .docx, d'un .doc, d'un .odt ou d'un .rtf, d'après ce que le fichier est : un .docx enregistré « .doc » se lit quand même."""
    tete, taille = (source[:8], len(source)) if isinstance(source, (bytes, bytearray)) else _tete(source)
    if tete == SIGNATURE_OLE2 or est_un_rtf(tete):
        if taille > _MAX_DOC:
            raise ValueError(f"ancien Word de {taille // (1024 * 1024)} Mo (max {_MAX_DOC // (1024 * 1024)} Mo)")
        return (texte_rtf if est_un_rtf(tete) else texte_doc)(_octets(source))
    controler_archive_office(source)
    with zipfile.ZipFile(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source) as archive:
        if "content.xml" in archive.namelist():
            with archive.open("content.xml") as flux:
                return "\n".join(lignes_odt(flux))
    return texte_docx(source)


def _tete(chemin) -> Tuple[bytes, int]:
    with open(chemin, "rb") as f:
        return f.read(8), os.fstat(f.fileno()).st_size


def texte_docx(source) -> str:
    """Texte du corps d'un .docx, dans l'ordre du document (B3).

    `source` : octets, chemin ou fichier binaire. Lève une exception si le
    fichier n'est pas un .docx lisible : l'appelant la transforme en
    avertissement (`extract_ex`) ou en texte vide (`lot_detector`)."""
    return "\n".join(ligne for bloc, numeros in corps_docx(source) for ligne in _lignes_bloc(bloc, numeros))


def corps_docx(source) -> Iterator[tuple]:
    """(bloc, numéros du document) de chaque paragraphe, tableau ou contrôle du corps, à lire avant de demander le suivant :
    il est libéré ensuite."""
    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    controler_archive_office(source)   # répertoire et parties XML jaugés avant ouverture
    with zipfile.ZipFile(source) as archive:
        principale = _partie_principale(archive)
        info = archive.getinfo(principale)
        if info.file_size > _DOCX_PARTIE_MAX:
            raise ValueError(
                f"partie principale de {info.file_size // (1024 * 1024)} Mo une fois "
                f"décompressée (max {_DOCX_PARTIE_MAX // (1024 * 1024)} Mo)"
            )
        # zipfile s'arrête à la taille annoncée : un en-tête falsifié ne fait
        # pas lire davantage, il rend le flux illisible.
        with archive.open(info) as flux:
            numeros = Numeros.lire(archive, principale, _parseur())
            images = Images(archive, principale, _parseur())
            for bloc in _blocs_du_corps(flux):
                images.en_tableaux(bloc)
                yield bloc, numeros


def _parseur():
    from lxml import etree

    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)


def _partie_principale(archive: zipfile.ZipFile) -> str:
    """Nom de la partie principale, d'après _rels/.rels (repli : word/document.xml)."""
    from lxml import etree

    try:
        info = archive.getinfo("_rels/.rels")
    except KeyError:
        return "word/document.xml"
    if info.file_size > _DOCX_RELATIONS_MAX:
        return "word/document.xml"
    for relation in etree.fromstring(archive.read(info), parser=_parseur()):
        cible = relation.get("Target")
        if relation.get("Type") == _RELATION_DOCUMENT and cible:
            return posixpath.normpath(cible.lstrip("/"))
    return "word/document.xml"


def _blocs_du_corps(flux) -> Iterator:
    from lxml import etree

    blocs = etree.iterparse(
        flux, events=("end",), tag=(_PARAGRAPHE, _TABLEAU, _CONTROLE, _XML_PERSO),
        resolve_entities=False, no_network=True, load_dtd=False,
    )
    for _evenement, bloc in blocs:
        parent = bloc.getparent()
        if parent is None or parent.tag != _CORPS:
            continue  # bloc imbriqué : lu avec le bloc du corps qui le contient
        yield bloc
        # Bloc lu : libéré, avec tout ce qui le précède dans le corps.
        bloc.clear()
        while bloc.getprevious() is not None:
            del parent[0]


def _contenu(element) -> Iterator:
    """Enfants de `element`, enveloppes transparentes ouvertes (contrôle de
    contenu w:sdt → w:sdtContent, w:customXml)."""
    for enfant in element:
        if enfant.tag == _CONTROLE:
            corps = enfant.find(_CONTENU_CONTROLE)
            if corps is not None:
                yield from _contenu(corps)
        elif enfant.tag == _XML_PERSO:
            yield from _contenu(enfant)
        else:
            yield enfant


def _lignes_conteneur(conteneur, numeros: Numeros) -> Iterator[str]:
    """Lignes d'une cellule, d'une zone de texte ou d'un contenu de contrôle."""
    for bloc in _contenu(conteneur):
        yield from _lignes_bloc(bloc, numeros)


def _lignes_bloc(bloc, numeros: Numeros) -> Iterator[str]:
    if bloc.tag == _PARAGRAPHE:
        numero, texte, zones = _paragraphe(bloc, numeros)
        if texte.strip():
            yield f"{numero} {texte.lstrip()}" if numero else texte
        for zone in zones:
            yield from _lignes_conteneur(zone, numeros)
    elif bloc.tag == _TABLEAU:
        yield from _lignes_tableau(bloc, numeros)
    elif bloc.tag == _CONTROLE:
        corps = bloc.find(_CONTENU_CONTROLE)
        if corps is not None:
            yield from _lignes_conteneur(corps, numeros)
    elif bloc.tag == _XML_PERSO:
        yield from _lignes_conteneur(bloc, numeros)


def _paragraphe(paragraphe, numeros: Numeros) -> Tuple[str, str, list]:
    """(son numéro ou sa puce, son texte affiché, les zones de texte qu'il porte)."""
    morceaux: List[str] = []
    zones: list = []
    _parcourir(paragraphe, morceaux, zones)
    return numeros.devant(paragraphe), cases_dessinees.serrer("".join(morceaux)), zones


def _parcourir(element, morceaux: List[str], zones: list) -> None:
    # Mêmes équivalences que python-docx pour les éléments d'un passage de texte.
    for enfant in element:
        balise = enfant.tag
        if balise == _TEXTE:
            if enfant.text:
                morceaux.append(enfant.text)
        elif balise in _TABULATIONS:
            morceaux.append("\t")
        elif balise == _SAUT:
            # saut de ligne ; un saut de page ou de colonne ne donne rien
            if enfant.get(_TYPE, "textWrapping") == "textWrapping":
                morceaux.append("\n")
        elif balise == _RETOUR:
            morceaux.append("\n")
        elif balise == _TRAIT_INSECABLE:
            morceaux.append("-")
        elif balise == _CASE:
            morceaux.append(cases_dessinees.COCHEE if _cochee(enfant) else cases_dessinees.VIDE)
        elif balise == _SYMBOLE:
            morceaux.append(_symbole(enfant))
        elif balise == _ZONE_DE_TEXTE:
            zones.append(enfant)
        elif not isinstance(balise, str) or balise in _SANS_TEXTE:
            continue  # commentaire XML, propriétés, texte supprimé…
        else:
            _parcourir(enfant, morceaux, zones)  # passage, lien, contrôle, insertion…


def _cochee(case) -> bool:
    """Une case de formulaire : ce que l'on y a fait, sinon son état d'origine."""
    etat = case.find(_COCHEE)
    etat = case.find(_COCHEE_D_ORIGINE) if etat is None else etat
    return etat is not None and etat.get(_VALEUR, "1") not in ("0", "false", "off")


def _symbole(signe) -> str:
    """La case que dessine une lettre de « Wingdings » ; rien pour un autre symbole."""
    try:
        code = int(signe.get(_LETTRE) or "", 16)
    except ValueError:
        return ""
    return cases_dessinees.glyphe(code if code >= 0xF000 else 0xF000 + code, lambda: signe.get(_POLICE) or "") or ""


def _lignes_tableau(tableau, numeros: Numeros) -> Iterator[str]:
    for ligne in _contenu(tableau):
        if ligne.tag != _LIGNE:
            continue
        cellules: List[List[str]] = []
        a_la_suite: List[str] = []  # tableaux imbriqués et zones de texte de la ligne
        for cellule in _contenu(ligne):
            if cellule.tag != _CELLULE or _suite_de_fusion(cellule):
                continue
            paragraphes: List[str] = []
            for bloc in _contenu(cellule):
                if bloc.tag == _PARAGRAPHE:
                    numero, texte, zones = _paragraphe(bloc, numeros)
                    if texte.strip() or numero not in ("", "-"):        # une case où Word n'écrit qu'un numéro : « 1 | Gros œuvre »
                        paragraphes.append(f"{numero} {texte.strip()}".strip())
                    for zone in zones:
                        a_la_suite.extend(_lignes_conteneur(zone, numeros))
                elif bloc.tag == _TABLEAU:
                    a_la_suite.extend(_lignes_tableau(bloc, numeros))
            if paragraphes:
                cellules.append(paragraphes)
        yield from rangee(cellules)
        yield from a_la_suite


def _suite_de_fusion(cellule) -> bool:
    """Cellule qui prolonge une fusion : son texte est dans la première cellule."""
    proprietes = cellule.find(_PROPRIETES_CELLULE)
    if proprietes is None:
        return False
    for balise in (_FUSION_VERTICALE, _FUSION_HORIZONTALE):
        fusion = proprietes.find(balise)
        if fusion is not None and fusion.get(_VAL, "continue") == "continue":
            return True
    return False
