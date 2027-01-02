"""Lecture du texte des PDF avec pypdfium2 (PDFium) — plan H : passage de PyMuPDF (AGPL)
à pypdfium2 (Apache-2.0 ou BSD-3-Clause).

SEUL module de l'appli qui importe ``pypdfium2`` (garde : tests/test_pdf_lecture.py ; l'enfant
isolé de ``ocr_local`` et la fabrique de PDF des tests l'importent aussi). Lecteur de l'extraction
au dépôt (``document_processor``) ; l'ancrage, les lots et le CCP lisent encore avec
PyMuPDF (bascule : tranche T7 du plan H).

``lire_document`` / ``lire_pages`` rendent le texte de chaque page dans la forme de
``page.get_text()`` de PyMuPDF (lignes séparées par « \\n », « \\n » final), pour que le
texte stocké et les extraits déjà ancrés restent comparables. Une page passe par :
aplatissement des champs → textpage → filtre du texte masqué → ordre de lecture (``pdf_ordre``) → cases cochées (``cases_dessinees``) → texte
→ normalisation.
Un gros fichier donné par son chemin (plus de ``SEUIL_LECTURE_EN_UNE_FOIS``) est ouvert par
PDFium, qui le lit au fil des pages : il n'est jamais chargé en entier en mémoire (dépôts
de plusieurs centaines de Mo, extraits à 8 en parallèle, serveur de 4 Go).
Une page qui ne se charge pas donne un texte vide et figure dans ``illisibles`` ; le
document n'est déclaré illisible que si aucune page ne se lit.

Threads. Doc pypdfium2 (« Incompatibility with threading ») : « PDFium is inherently not
thread-safe. It is not allowed to call pdfium functions simultaneously across different
threads, not even with different documents. » Et pypdfium2 appelle PDFium par
``ctypes.CDLL``, qui relâche le GIL : deux threads l'exécutent vraiment en même temps
(mesuré par H : sans verrou, le processus meurt 4 fois sur 4 ; avec, 0 erreur). D'où :
- tout appel PDFium du processus se fait sous ``VERROU_PDFIUM``, pris PAGE PAR PAGE : une
  lecture attend au plus une page (2,4 s pour le plus gros plan de Gueux), pas un document ;
- tout objet pdfium (document, page, textpage, annotation) est ouvert ET fermé sous le
  verrou : un objet oublié serait fermé par son finaliseur (``weakref.finalize``), depuis
  n'importe quel thread, hors verrou ;
- seuls des ``str``, des nombres ou des tuples sortent du verrou.
Le verrou vaut pour un processus : chaque processus de travail a son propre PDFium.
"""
from __future__ import annotations

import contextlib
import ctypes
import io
import os
import re
import threading
import unicodedata
from itertools import groupby
from typing import Callable, Iterable, NamedTuple, Optional, TypeVar, Union

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from services import cases_dessinees, pdf_ordre
from services.lettres_perdues import accents_remis, sans_lettres

__all__ = [
    "ERREUR_FORMAT",
    "ERREUR_MOT_DE_PASSE",
    "ERREUR_PAGE",
    "PdfIllisible",
    "PdfLu",
    "SEUIL_OBJETS",
    "VERROU_PDFIUM",
    "Case",
    "Dessin",
    "Mot",
    "dessins",
    "lire_document",
    "page_aplatie",
    "lire_pages",
    "pages_numerisees",
    "lignes_en_ordre",
    "normaliser_texte_pdfium",
]

VERROU_PDFIUM = threading.RLock()

# Au-delà de ce nombre d'objets sur une page, formulaires compris (plans vectoriels : jusqu'à
# 1,3 million sur Gueux), le filtre du texte masqué n'est pas appliqué (trop cher : H §2.3)
# et la mémoire est rendue au système après le document (H §3.3).
SEUIL_OBJETS = 20_000
SEUIL_CARACTERES = 20_000     # d'une page dont on vérifie l'ordre des lignes
SEUIL_FORMULAIRE = 4_000      # objets d'une page où se cherchent des cases à cocher : au-delà, un plan

# Un fichier donné par son chemin est lu d'un seul tenant jusqu'à cette taille ; au-delà,
# PDFium l'ouvre lui-même et le lit au fil des pages, sans jamais le charger en entier.
# Mesuré sur les 86 PDF de Gueux sous WSL (/mnt/c) : PDFium multiplie les petites
# lectures, et chacune y coûte cher — par le chemin seul 93 s, d'un seul tenant 39 s,
# avec ce seuil 45 s (4 fichiers au-delà) ; sur un disque local, les deux modes se valent
# (7,3 s contre 6,7 s pour les pièces analysées). La mémoire tenue par les fichiers reste
# bornée à 16 Mio par lecture en cours (128 Mio pour 8 extractions en parallèle).
SEUIL_LECTURE_EN_UNE_FOIS = 16 * 1024 * 1024

# Codes d'erreur PDFium (FPDF_ERR_* de fpdfview.h), portés par PdfIllisible.code.
ERREUR_FORMAT = pdfium_c.FPDF_ERR_FORMAT            # 3 : corrompu, tronqué, ou pas un PDF
ERREUR_MOT_DE_PASSE = pdfium_c.FPDF_ERR_PASSWORD    # 4 : protégé par un mot de passe d'ouverture
ERREUR_PAGE = pdfium_c.FPDF_ERR_PAGE                # 6 : document sans page, ou page illisible

_CAUSES = {
    pdfium_c.FPDF_ERR_UNKNOWN: "erreur inconnue",
    pdfium_c.FPDF_ERR_FILE: "fichier illisible",
    ERREUR_FORMAT: "format non reconnu ou fichier abîmé",
    ERREUR_MOT_DE_PASSE: "protégé par un mot de passe d'ouverture",
    pdfium_c.FPDF_ERR_SECURITY: "protection non prise en charge",
    ERREUR_PAGE: "document sans page ou page illisible",
}


class PdfIllisible(Exception):
    """PDF que PDFium ne sait pas lire. ``code`` : code d'erreur PDFium (``ERREUR_*``)."""

    def __init__(self, code: Optional[int], detail: str = "") -> None:
        super().__init__(code, detail)
        self.code = code
        self.detail = detail

    def __str__(self) -> str:
        suite = f", {self.detail}" if self.detail else ""
        return f"PDF illisible : {_CAUSES.get(self.code, 'erreur inconnue')} (code PDFium {self.code}{suite})"


# ─── Normalisation (H §2.2) ───────────────────────────────────────────────────

_CESURES = ("\x02", "￾")

# Lettres liées d'un PDF fait avec Word dont la table des caractères est fausse : « prestaƟons », « oƯre », « ceƩe ».
# Aucun mot français n'emploie ces lettres ; un nom étranger ne les porte pas collées à une minuscule. Certains lecteurs rangent la même lettre
# seize plans plus haut, et un copier-coller la porte jusque dans un classeur (« sec\U0010019fon 25 mm² »).
LETTRES_LIEES = {"Ɵ": "ti", "Ʃ": "tt", "ƫ": "tti", "Ư": "ff", "Ō": "ft", "Ň": "fl"}
LETTRES_LIEES |= {chr(0x100000 + ord(lettre)): liees for lettre, liees in LETTRES_LIEES.items()}
_LIEE = re.compile("(?<=[a-zà-öø-ÿœ])[{0}]|[{0}](?=[a-zà-öø-ÿœ])".format("".join(LETTRES_LIEES)))


def delier(texte: str) -> str:
    """Chaque lettre accentuée en un seul signe, aussi : un Mac écrit « é » en deux (« e », puis l'accent), et une citation recopiée ne s'y
    retrouvait pas."""
    return unicodedata.normalize("NFC", _LIEE.sub(lambda m: LETTRES_LIEES[m.group()], texte))


def normaliser_texte_pdfium(texte: str) -> str:
    """Texte d'une page PDFium → même forme que ``page.get_text()`` de PyMuPDF.

    - « \\r\\n » → « \\n » : PDFium sépare les lignes par CRLF ;
    - trait d'union de fin de ligne : PDFium le remplace par U+0002 (U+FFFE avec
      ``get_text_range``) ET supprime le saut de ligne ; on rend « -\\n », exactement comme
      PyMuPDF (« celui-\\nci »), pour que les extraits déjà en base restent retrouvables.
      Suivi d'une fin de ligne : un seul « \\n » ;
    - lettres liées mal codées par le PDF (« prestaƟons ») → « prestations » ;
    - accents rendus dans l'alphabet d'un Mac (« rÈalisÈ ») → « réalisé » ;
    - « \\n » final sur toute page non vide, comme PyMuPDF ; page vide → chaîne vide.
    Les ligatures, que PDFium déplie déjà, ne sont pas recréées."""
    if not texte:
        return ""
    t = texte.replace("\r\n", "\n").replace("\r", "\n")
    for cesure in _CESURES:
        if cesure in t:
            t = t.replace(cesure + "\n", "-\n").replace(cesure, "-\n")
    t = accents_remis(delier(t))
    if not t.endswith("\n"):
        t += "\n"
    return t


# ─── Lecture ──────────────────────────────────────────────────────────────────

Source = Union[bytes, bytearray, memoryview, str, "os.PathLike[str]"]
T = TypeVar("T")


class PdfLu(NamedTuple):
    """Résultat de ``lire_document``."""

    pages: list[str]               # texte des pages lues, pages vides comprises (chaîne vide)
    total: int                     # nombre de pages du document (≥ len(pages) si max_pages)
    illisibles: tuple[int, ...]    # numéros (1 = première) des pages lues qui ne se chargent pas
    sans_lettres: tuple[int, ...] = ()     # celles dont les polices ne disent plus les lettres (`lettres_perdues`) : texte vide


def lire_document(
    source: Source,
    max_pages: Optional[int] = None,
    on_page: Optional[Callable[[int, int], None]] = None,
) -> PdfLu:
    """Texte de chaque page d'un PDF (octets, ou chemin : au-delà de 16 Mio, ouvert par PDFium).

    ``max_pages`` : seulement les N premières pages. ``on_page(pages_lues, pages_a_lire)``
    est appelé après chaque page, hors du verrou (progression de la barre de dépôt).
    Une page qui ne se charge pas donne un texte vide et son numéro dans ``illisibles``.
    Lève ``PdfIllisible`` si PDFium ne sait pas lire le document, ou aucune de ses pages
    (``code`` 3 : corrompu, tronqué ou pas un PDF ; 4 : mot de passe d'ouverture ; 6 : sans
    page lisible), ``OSError`` si le chemin ne désigne pas un fichier.

    Un texte rendu en numéros de glyphe se relit dans une copie dont les polices sont reprises
    (``polices_pdf``), retenue seulement si elle en porte moins."""
    lu = _lire(source, max_pages, on_page)
    copie = copie_lisible(source, lu.pages)
    if copie is None:
        return lu
    try:
        relu = _lire(copie, max_pages)
    except PdfIllisible:
        return lu
    return relu if relu.total == lu.total and _suites_chiffrees(relu.pages) < _suites_chiffrees(lu.pages) else lu


def _lire(source: Source, max_pages: Optional[int], on_page: Optional[Callable[[int, int], None]] = None) -> PdfLu:
    chemin, octets = _source(source)
    with VERROU_PDFIUM:
        pdf, total = _ouvrir(chemin, octets)
    limite = min(max_pages, total) if max_pages else total
    textes: list[str] = []
    illisibles: list[int] = []
    perdues: list[int] = []
    lourd = False
    try:
        for index in range(limite):
            try:
                texte, page_lourde = _avec_page(pdf, index, _texte_visible)
            except PdfIllisible:
                texte, page_lourde = "", False
                illisibles.append(index + 1)
            if sans_lettres(texte):
                texte = ""
                perdues.append(index + 1)
            textes.append(texte)
            lourd = lourd or page_lourde
            if on_page is not None:
                on_page(index + 1, limite)
        if limite and len(illisibles) == limite:
            raise PdfIllisible(ERREUR_PAGE, "aucune page lisible")
    finally:
        with VERROU_PDFIUM:
            pdf.close()
        # `octets` reste référencé jusqu'ici : PDFium lit dans ce tampon jusqu'à la fermeture.
        if lourd:
            _rendre_la_memoire()
    return PdfLu(textes, total, tuple(illisibles), tuple(perdues))


def lire_pages(source: Source, max_pages: Optional[int] = None) -> list[str]:
    """Le texte de chaque page (``lire_document(...).pages``) : une entrée par page, pages
    vides et pages illisibles comprises (chaîne vide)."""
    return lire_document(source, max_pages).pages


# ─── Lettres décalées ─────────────────────────────────────────────────────────

# Les numéros de glyphe des lettres de Calibri, lus comme des lettres, tombent dans le latin étendu. Quatre de suite : aucun nom
# propre n'en porte autant ; moins de trois suites dans un document : un mot d'une autre langue.
_CHIFFRE = re.compile("[\u0100-\u0151\u0154-\u0177\u0179-\u024f]{4,}")
_MIN_SUITES = 3


def _suites_chiffrees(pages: Iterable[str]) -> int:
    return sum(1 for page in pages for _ in _CHIFFRE.finditer(page))


def copie_lisible(source: Source, pages: Iterable[str]) -> Optional[bytes]:
    """Le PDF aux polices reprises, si ces pages, déjà lues, sortent en numéros de glyphe (« 3ŝƐĞgĞŶgƈƵǀƌĞ » : « Mise en œuvre ») et si
    une police jointe au fichier dit ses lettres ; None sinon."""
    if _suites_chiffrees(pages) < _MIN_SUITES:
        return None
    from services.polices_pdf import avec_ses_lettres       # pypdf ne se charge que pour ces PDF-là

    return avec_ses_lettres(source)


# ─── Pages numérisées ─────────────────────────────────────────────────────────

PEU_DE_TEXTE = 200                  # lettres et chiffres d'une page : un en-tête, un numéro, un tampon posés sur une image
_SURFACE_MAX = 1.05 * 842 * 1191    # points PDF au carré : un A3. Au-delà, un plan
_IMAGE_MIN = 0.5                    # part de la page


def pages_numerisees(source: Source) -> list[int]:
    """Numéros (1 = première) des pages dont le texte n'est que sur l'image : presque aucune lettre à lire, et des images sur la
    moitié de la page au moins, ou des polices qui ne disent plus leurs lettres. Quand aucune page du document ne se lit, toute page dessinée en est (une nomenclature aux
    polices sans correspondance se voit et ne se lit pas)."""
    def regarder(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage, _masques: frozenset) -> tuple[int, float, bool]:
        gauche, bas, droite, haut = page.get_bbox()
        surface = max((droite - gauche) * (haut - bas), 1.0)
        texte = textpage.get_text_bounded()
        if surface <= _SURFACE_MAX and sans_lettres(texte):
            return 0, 1.0, True
        lettres = sum(c.isalnum() for c in texte)
        nombre = pdfium_c.FPDFPage_CountObjects(page)
        if lettres >= PEU_DE_TEXTE or surface > _SURFACE_MAX or not 0 < nombre <= SEUIL_OBJETS:
            return lettres, 0.0, False
        couvert = 0.0
        for objet in page.get_objects(max_depth=1):
            if _porte_une_image(objet.raw):
                g, b, d, h = objet.get_bounds()
                couvert += max(0.0, min(d, droite) - max(g, gauche)) * max(0.0, min(h, haut) - max(b, bas))
        return lettres, couvert / surface, True

    chemin, octets = _source(source)
    with VERROU_PDFIUM:
        pdf, total = _ouvrir(chemin, octets)
    en_image, muettes, se_lit = [], [], False
    try:
        for numero in range(1, total + 1):
            try:
                (lettres, part, dessinee), _lourde = _avec_page(pdf, numero - 1, regarder)
            except PdfIllisible:
                continue
            se_lit = se_lit or lettres >= PEU_DE_TEXTE
            if part >= _IMAGE_MIN:
                en_image.append(numero)
            if dessinee:
                muettes.append(numero)
    finally:
        with VERROU_PDFIUM:
            pdf.close()      # `octets` reste référencé jusqu'ici
    return en_image if se_lit else muettes


def _porte_une_image(objet, profondeur: int = 0) -> bool:
    genre = pdfium_c.FPDFPageObj_GetType(objet)
    if genre == pdfium_c.FPDF_PAGEOBJ_FORM and profondeur < _PROFONDEUR_MAX:
        return any(_porte_une_image(pdfium_c.FPDFFormObj_GetObject(objet, k), profondeur + 1)
                   for k in range(min(pdfium_c.FPDFFormObj_CountObjects(objet), SEUIL_OBJETS)))
    return genre == pdfium_c.FPDF_PAGEOBJ_IMAGE


# ─── Le dessin d'une page (services/planning_dessine.py) ─────────────────────

_BLANC = 250                     # une case plus claire n'est pas coloriée


class Mot(NamedTuple):
    """Sa place sur la page affichée, en points, origine en haut à gauche ; `haut` est au-dessus de `bas`."""
    gauche: float
    haut: float
    droite: float
    bas: float
    texte: str

    @property
    def milieu(self) -> float:
        return (self.haut + self.bas) / 2

    @property
    def centre(self) -> float:
        return (self.gauche + self.droite) / 2


class Case(NamedTuple):
    gauche: float
    haut: float
    droite: float
    bas: float
    couleur: tuple = ()


class Dessin(NamedTuple):
    mots: list[Mot]
    cases: list[Case]            # coloriées, sans les blanches
    traits: list[Case]           # bordures


def dessins(source: Source, pages_max: int, trait: float) -> list[Dessin]:
    """Les mots, les cases coloriées et les traits (plus fins que ``trait``, en points) de chaque page telle qu'elle s'affiche. Aucune pour un
    document de plus de ``pages_max`` pages ou illisible ; une page aux trop nombreux objets est passée."""
    chemin, octets = _source(source)
    lus = []
    with VERROU_PDFIUM:
        try:
            pdf, total = _ouvrir(chemin, octets)
        except PdfIllisible:
            return []
        try:
            for index in range(total if total <= pages_max else 0):
                try:
                    dessin, _lourde = _avec_page(pdf, index, lambda page, textpage, masques: _dessin(page, textpage, masques, trait))
                except PdfIllisible:
                    continue
                lus += [dessin] if dessin else []
        finally:
            pdf.close()      # `octets` reste référencé jusqu'ici
    return lus


def _dessin(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage, masques: frozenset, trait: float) -> Optional[Dessin]:
    if textpage.count_chars() > SEUIL_CARACTERES or pdfium_c.FPDFPage_CountObjects(page) > SEUIL_OBJETS:
        return None
    rotation, (gauche, bas, droite, haut) = page.get_rotation(), page.get_cropbox()
    largeur, hauteur = droite - gauche, haut - bas

    def affichee(g: float, b: float, d: float, h: float) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = g - gauche, haut - h, d - gauche, haut - b
        return {90: (hauteur - y1, x0, hauteur - y0, x1), 180: (largeur - x1, hauteur - y1, largeur - x0, hauteur - y0),
                270: (y0, largeur - x1, y1, largeur - x0)}.get(rotation, (x0, y0, x1, y1))

    mots: list[Mot] = []
    suite = False
    for i in range(textpage.count_chars()):
        code = pdfium_c.FPDFText_GetUnicode(textpage, i)
        if code in _BLANCS or i in masques:
            suite = False
            continue
        lettre = Mot(*affichee(*textpage.get_charbox(i, loose=True)), chr(code))
        taille, dernier = lettre.bas - lettre.haut, mots[-1] if suite else None
        if dernier and dernier.gauche - 1 <= lettre.gauche < dernier.droite + 0.35 * taille and abs(lettre.haut - dernier.haut) < 0.5 * taille:
            mots[-1] = Mot(dernier.gauche, min(dernier.haut, lettre.haut), max(dernier.droite, lettre.droite), max(dernier.bas, lettre.bas),
                           dernier.texte + lettre.texte)
        else:
            mots.append(lettre)
        suite = True

    cases, traits = [], []
    rempli, trace, teinte = ctypes.c_int(), ctypes.c_int(), [ctypes.c_uint() for _ in range(4)]
    for objet in page.get_objects(max_depth=1):
        if objet.type != pdfium_c.FPDF_PAGEOBJ_PATH:
            continue
        case = Case(*affichee(*objet.get_bounds()))
        pdfium_c.FPDFPath_GetDrawMode(objet, rempli, trace)
        if min(case.droite - case.gauche, case.bas - case.haut) < trait:
            traits.append(case)
        elif (rempli.value and pdfium_c.FPDFPageObj_GetFillColor(objet, *teinte)
                and teinte[3].value and min(t.value for t in teinte[:3]) <= _BLANC):      # Pages remplit ses cases vides d'une teinte transparente
            cases.append(case._replace(couleur=tuple(t.value for t in teinte[:3])))
    return Dessin(mots, cases, traits)


@contextlib.contextmanager
def page_aplatie(source: Source, index: int):
    """``(page, total)`` pour la page ``index`` (0 = première), sous ``VERROU_PDFIUM`` pendant
    tout le bloc ``with``. MÊME ouverture et MÊME aplatissement des champs que la lecture du
    texte (``lire_document``), pour que le rendu des aperçus montre la page que l'IA a lue.
    ``IndexError`` si la page n'existe pas ; ``PdfIllisible`` si le document ou la page ne se
    charge pas. Le bloc ne doit rien garder d'un objet pdfium. Après une page lourde, la
    mémoire est rendue au système."""
    chemin, octets = _source(source)
    lourd = False
    with VERROU_PDFIUM:
        pdf, total = _ouvrir(chemin, octets)
        page = None
        try:
            if not 0 <= index < total:
                raise IndexError(f"page {index + 1} sur {total}")
            try:
                page = _charger_page(pdf, index)
            except pdfium.PdfiumError as e:
                raise PdfIllisible(ERREUR_PAGE, f"page {index + 1}") from e
            lourd = pdfium_c.FPDFPage_CountObjects(page) > SEUIL_OBJETS
            yield page, total
        finally:
            if page is not None:
                page.close()
            pdf.close()      # `octets` reste référencé jusqu'ici
    if lourd:
        _rendre_la_memoire()


def extraire_pages(source: Source, indices: list[int]) -> bytes:
    """Un PDF qui ne porte que ces pages (0 = première), telles qu'elles sont dans le document. ``IndexError`` si l'une n'existe pas."""
    chemin, octets = _source(source)
    with VERROU_PDFIUM:
        pdf, total = _ouvrir(chemin, octets)
        gardees = pdfium.PdfDocument.new()
        try:
            if not all(0 <= index < total for index in indices):
                raise IndexError(f"une page au-delà des {total}")
            gardees.import_pages(pdf, indices)
            ecrit = io.BytesIO()
            gardees.save(ecrit)
            return ecrit.getvalue()
        finally:
            gardees.close()
            pdf.close()      # `octets` reste référencé jusqu'ici


def _source(source: Source) -> tuple[Optional[bytes], Optional[bytes]]:
    """(chemin encodé pour PDFium, None) pour un gros fichier ; (None, octets) sinon."""
    if isinstance(source, bytes):
        return None, source
    if isinstance(source, (bytearray, memoryview)):
        return None, bytes(source)
    if isinstance(source, (str, os.PathLike)):
        chemin = os.fspath(source)
        if not os.path.isfile(chemin):
            raise FileNotFoundError(chemin)
        if os.path.getsize(chemin) <= SEUIL_LECTURE_EN_UNE_FOIS:
            with open(chemin, "rb") as fichier:
                return None, fichier.read()
        return os.fsencode(chemin) + b"\x00", None
    raise TypeError(f"source PDF non prise en charge : {type(source).__name__}")


def _ouvrir(chemin: Optional[bytes], octets: Optional[bytes]) -> tuple[pdfium.PdfDocument, int]:
    """(document, nombre de pages), sous VERROU_PDFIUM.

    Un chemin est ouvert par ``FPDF_LoadDocument`` : PDFium lit le fichier au fil des
    pages, sans le charger en entier. Chargement brut, pour un code d'erreur exact :
    ``pdfium.PdfDocument(…)`` lit ``FPDF_GetLastError()`` aussi quand le chargement a RÉUSSI
    sur un PDF sans page, et rend alors l'erreur précédente du processus (constaté : 4,
    « mot de passe »). Le document ne garde pas ``octets`` : l'appelant le garde jusqu'à
    la fermeture."""
    if chemin is not None:
        brut = pdfium_c.FPDF_LoadDocument(chemin, None)
    else:
        brut = pdfium_c.FPDF_LoadMemDocument64(octets, len(octets), None)
    if not brut:
        raise PdfIllisible(pdfium_c.FPDF_GetLastError())
    total = pdfium_c.FPDF_GetPageCount(brut)
    if total < 1:
        pdfium_c.FPDF_CloseDocument(brut)
        raise PdfIllisible(ERREUR_PAGE, "aucune page")
    return pdfium.PdfDocument(brut), total


def _avec_page(
    pdf: pdfium.PdfDocument,
    index: int,
    traitement: Callable[[pdfium.PdfPage, pdfium.PdfTextPage, frozenset], T],
) -> tuple[T, bool]:
    """``(traitement(page, textpage, masques), page lourde)`` pour la page ``index``, sous
    ``VERROU_PDFIUM``.

    Seule porte d'accès aux pages : le texte envoyé à l'IA et, plus tard, les positions du
    surligneur (sujet A : texte indexé par caractère, boîtes des caractères) passent par la
    MÊME lecture de la page — champs aplatis, même textpage, même filtre du texte masqué.
    ``masques`` : indices (dans l'ordre de ``FPDFText_CountChars``, celui de
    ``get_charbox``) des caractères cachés par un détourage. ``traitement`` est appelé sous
    le verrou et ne rend que des ``str``, des nombres ou des tuples, jamais un objet pdfium.
    Page lourde : plus de ``SEUIL_OBJETS`` objets, formulaires compris (filtre non appliqué).
    Tout est fermé ici."""
    with VERROU_PDFIUM:
        page = textpage = None
        try:
            page = _charger_page(pdf, index)
            detourages = (_detourages(page)
                          if pdfium_c.FPDFPage_CountObjects(page) <= SEUIL_OBJETS else None)
            textpage = page.get_textpage()
            masques = _caracteres_masques(page, textpage, detourages) if detourages else frozenset()
            return traitement(page, textpage, masques), detourages is None
        except pdfium.PdfiumError as e:
            raise PdfIllisible(ERREUR_PAGE, f"page {index + 1}") from e
        finally:
            if textpage is not None:
                textpage.close()
            if page is not None:
                page.close()


def _texte_visible(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage, masques: frozenset) -> str:
    """Texte de la page dans l'ordre de lecture, sans les caractères masqués, normalisé (H §2.3 et §2.2)."""
    rangees = lignes_en_ordre(page, textpage, masques)
    cases = _cases_a_cocher(page, textpage, masques)
    if not masques and rangees is None and cases is cases_dessinees.AUCUNE:
        return normaliser_texte_pdfium(textpage.get_text_bounded())
    morceaux = []
    for depart, fin in ((x.debut, x.fin) for x in rangees) if rangees else ((0, textpage.count_chars()),):
        debut = None
        for i in range(depart, fin + 1):
            visible = i < fin and i not in masques
            if visible and debut is None:
                debut = i
            elif not visible and debut is not None:
                morceaux.append(_avec_ses_cases(textpage, debut, i, cases).removesuffix("\r\n"))
                debut = None
    return normaliser_texte_pdfium("\r\n".join(m for m in morceaux if m.strip()))


def _avec_ses_cases(textpage: pdfium.PdfTextPage, debut: int, fin: int, cases: cases_dessinees.Marques) -> str:
    """Les caractères de ``debut`` à ``fin`` (exclue), chaque case à cocher écrite à côté de ce qu'elle coche."""
    if cases is cases_dessinees.AUCUNE:
        return textpage.get_text_range(debut, fin - debut)
    texte, depuis = "", debut
    for i in sorted({*cases.devant, *cases.apres, *cases.remplaces}):
        if debut <= i < fin:
            texte += textpage.get_text_range(depuis, i - depuis) if i > depuis else ""
            texte += cases.devant.get(i, "") + ("" if i in cases.remplaces else textpage.get_text_range(i, 1)) + cases.apres.get(i, "")
            depuis = i + 1
    return cases_dessinees.serrer(texte + (textpage.get_text_range(depuis, fin - depuis) if fin > depuis else ""))


def _cases_a_cocher(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage, masques: frozenset) -> cases_dessinees.Marques:
    """Une page tournée, ou trop chargée pour un formulaire, n'en a pas."""
    n = textpage.count_chars()
    if not 0 < n <= SEUIL_CARACTERES or not 0 < pdfium_c.FPDFPage_CountObjects(page) <= SEUIL_FORMULAIRE or page.get_rotation():
        return cases_dessinees.AUCUNE
    glyphes = {i: case for i in range(n) if i not in masques
               if (case := cases_dessinees.glyphe(pdfium_c.FPDFText_GetUnicode(textpage, i), lambda i=i: _police(textpage, i)))
               } if cases_dessinees.porte_des_symboles(textpage.get_text_bounded()) else {}
    traces = _petites_formes(page)
    if not glyphes and not any(t.carre for t in traces):
        return cases_dessinees.AUCUNE
    lettres = (cases_dessinees.Lettre(i, *textpage.get_charbox(i, loose=True), chr(code)) for i in range(n)
               if i not in masques and i not in glyphes and (code := pdfium_c.FPDFText_GetUnicode(textpage, i)) not in _BLANCS)
    return cases_dessinees.marques(traces, lettres, glyphes)


def _police(textpage: pdfium.PdfTextPage, i: int) -> str:
    nom = ctypes.create_string_buffer(128)
    pdfium_c.FPDFText_GetFontInfo(textpage, i, nom, len(nom), None)
    return nom.value.decode("utf-8", "replace")


def _petites_formes(page: pdfium.PdfPage) -> list[cases_dessinees.Trace]:
    """Les tracés de la page qui ont la taille d'une case, ou de ce qui la coche."""
    trouvees = []
    g, b, d, h = (ctypes.c_float() for _ in range(4))
    rempli, trace = ctypes.c_int(), ctypes.c_int()
    for k in range(pdfium_c.FPDFPage_CountObjects(page)):
        objet = pdfium_c.FPDFPage_GetObject(page, k)
        if (pdfium_c.FPDFPageObj_GetType(objet) != pdfium_c.FPDF_PAGEOBJ_PATH or not pdfium_c.FPDFPageObj_GetBounds(objet, g, b, d, h)
                or not cases_dessinees.possible(d.value - g.value, h.value - b.value)):
            continue
        pdfium_c.FPDFPath_GetDrawMode(objet, rempli, trace)
        cadre = pdfium_c.FPDFPath_CountSegments(objet) in (4, 5, 6)
        if trace.value or not cadre:                                   # un rectangle rempli sans trait : un fond
            trouvees.append(cases_dessinees.Trace(g.value, b.value, d.value, h.value, cadre))
    return trouvees


def lignes_en_ordre(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage, masques: frozenset) -> Optional[list[pdf_ordre.Ligne]]:
    """Sous le verrou : les lignes de la page dans l'ordre de lecture, ou None quand celui du fichier convient. Une page tournée garde le sien."""
    n = textpage.count_chars()
    if n > SEUIL_CARACTERES or page.get_rotation():
        return None
    lignes, debut, bouts = [], 0, []
    for i in range(n + 1):
        code = pdfium_c.FPDFText_GetUnicode(textpage, i) if i < n else 10
        if code == 10:
            if boites := [textpage.get_charbox(k, loose=True) for k in bouts]:
                g, b, d, h = zip(*boites)
                lignes.append(pdf_ordre.Ligne(debut, min(i + 1, n), min(g), min(b), max(d), max(h)))
            debut, bouts = i + 1, []
        elif code > 32 and code != 160 and i not in masques:
            bouts = [bouts[0], i] if bouts else [i]
    return pdf_ordre.ranger(lignes)


# ─── Champs de formulaire et annotations (H §2.4) ─────────────────────────────

def _charger_page(pdf: pdfium.PdfDocument, index: int) -> pdfium.PdfPage:
    """La page ``index``, champs de formulaire et annotations aplatis.

    PDFium ne lit pas le texte des champs (DT, CERFA remplis : annotations « Widget ») tant
    qu'il n'est pas dans le contenu de la page ; PyMuPDF, si (DT ORANGE p. 1 : 6 000 → 6 538
    caractères, PyMuPDF 6 670). ``FPDFPage_Flatten`` modifie la page EN MÉMOIRE (rien
    n'est écrit), puis la page est rechargée. Appel brut : ``page.flatten()`` exige
    ``init_forms()``, qui ne fait rien sans formulaire AcroForm. Une page qui n'a que des
    liens n'est pas aplatie : sans effet sur le texte (l'AE de Gueux a 19 liens par page)."""
    page = pdf[index]
    if not _annotations_hors_liens(page):
        return page
    if pdfium_c.FPDFPage_Flatten(page, pdfium_c.FLAT_NORMALDISPLAY) != pdfium_c.FLATTEN_SUCCESS:
        return page
    page.close()
    return pdf[index]


def _annotations_hors_liens(page: pdfium.PdfPage) -> bool:
    for k in range(pdfium_c.FPDFPage_GetAnnotCount(page)):
        annotation = pdfium_c.FPDFPage_GetAnnot(page, k)
        if not annotation:
            continue
        try:
            if pdfium_c.FPDFAnnot_GetSubtype(annotation) != pdfium_c.FPDF_ANNOT_LINK:
                return True
        finally:
            pdfium_c.FPDFPage_CloseAnnot(annotation)
    return False


# ─── Texte masqué par un détourage (H §2.3, filtre v2) ────────────────────────
# Une figure embarque la page d'un autre PDF (guide RAGE, fiche produit) et n'en montre
# qu'une partie : le reste est caché par un détourage (clip path). PDFium extrait ce texte
# invisible, PyMuPDF non (CCTP lot 02 de Gueux p. 9 : 508 mots chez PyMuPDF, 721 chez
# PDFium, 508 après le filtre). Un caractère dont le centre sort de la boîte de détourage
# EFFECTIVE de son objet texte (en coordonnées de page, formulaires imbriqués compris,
# matrices cumulées) est caché ; un mot ne s'écarte que caché en entier.

_TOLERANCE = 1.0              # point PDF autour de la boîte de détourage
_MARGE_PAGE = 2.0             # un détourage qui couvre toute la page ne masque rien
_PROFONDEUR_MAX = 15          # formulaires imbriqués
_BLANCS = frozenset({0, 9, 10, 13, 32, 160})
_IDENTITE = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

Boite = tuple[float, float, float, float]   # gauche, bas, droite, haut


def _composer(m1: tuple, m2: tuple) -> tuple:
    """m1 puis m2 (matrices PDF a b c d e f)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def _appliquer(m: tuple, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _intersection(a: Optional[Boite], b: Optional[Boite]) -> Optional[Boite]:
    if a is None:
        return b
    if b is None:
        return a
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _boite_detourage(objet, matrice: tuple) -> Optional[Boite]:
    """Boîte du détourage de ``objet``, ramenée en coordonnées de page par ``matrice``."""
    detourage = pdfium_c.FPDFPageObj_GetClipPath(objet)
    if not detourage:
        return None
    xs, ys = [], []
    x, y = ctypes.c_float(), ctypes.c_float()
    for p in range(pdfium_c.FPDFClipPath_CountPaths(detourage)):
        for s in range(pdfium_c.FPDFClipPath_CountPathSegments(detourage, p)):
            segment = pdfium_c.FPDFClipPath_GetPathSegment(detourage, p, s)
            if segment and pdfium_c.FPDFPathSegment_GetPoint(segment, x, y):
                px, py = _appliquer(matrice, x.value, y.value)
                xs.append(px)
                ys.append(py)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _adresse(objet) -> int:
    return ctypes.cast(objet, ctypes.c_void_p).value


def _detourages(page: pdfium.PdfPage) -> Optional[dict[int, Boite]]:
    """{adresse d'un objet texte détouré : boîte de détourage effective, en coordonnées de
    page}. None si la page compte plus de ``SEUIL_OBJETS`` objets, formulaires compris : le
    parcours coûterait trop cher."""
    boites: dict[int, Boite] = {}
    reste = SEUIL_OBJETS

    def parcourir(conteneur, est_page: bool, matrice: tuple, detourage: Optional[Boite], profondeur: int) -> bool:
        nonlocal reste
        if est_page:
            n = pdfium_c.FPDFPage_CountObjects(conteneur)
        else:
            n = pdfium_c.FPDFFormObj_CountObjects(conteneur)
        reste -= max(n, 0)
        if reste < 0:
            return False
        for k in range(n):
            if est_page:
                objet = pdfium_c.FPDFPage_GetObject(conteneur, k)
            else:
                objet = pdfium_c.FPDFFormObj_GetObject(conteneur, k)
            if not objet:
                continue
            genre = pdfium_c.FPDFPageObj_GetType(objet)
            if genre == pdfium_c.FPDF_PAGEOBJ_TEXT:
                boite = _intersection(detourage, _boite_detourage(objet, matrice))
                if boite is not None:
                    boites[_adresse(objet)] = boite
            elif genre == pdfium_c.FPDF_PAGEOBJ_FORM and profondeur < _PROFONDEUR_MAX:
                fm = pdfium_c.FS_MATRIX()
                pdfium_c.FPDFPageObj_GetMatrix(objet, fm)
                matrice_forme = _composer((fm.a, fm.b, fm.c, fm.d, fm.e, fm.f), matrice)
                detourage_forme = _intersection(detourage, _boite_detourage(objet, matrice))
                if not parcourir(objet, False, matrice_forme, detourage_forme, profondeur + 1):
                    return False
        return True

    return boites if parcourir(page.raw, True, _IDENTITE, None, 0) else None


def _caracteres_masques(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage,
                        detourages: dict[int, Boite]) -> frozenset:
    """Indices des mots dont chaque caractère a son centre hors de la boîte de détourage de son objet.

    Un mot à moitié caché reste entier : un tableau de Microsoft Project détoure chaque case au plus juste, et « 23/03/27 » y perdait
    son dernier chiffre, donc sa date (vu sur le planning d'un vrai dossier)."""
    g0, b0, d0, h0 = page.get_bbox()
    serrees = {cle: bb for cle, bb in detourages.items()
               if not (bb[0] <= g0 + _MARGE_PAGE and bb[1] <= b0 + _MARGE_PAGE
                       and bb[2] >= d0 - _MARGE_PAGE and bb[3] >= h0 - _MARGE_PAGE)}
    if not serrees:
        return frozenset()
    g, d, b, h = ctypes.c_double(), ctypes.c_double(), ctypes.c_double(), ctypes.c_double()

    def boite(i: int) -> tuple[Optional[Boite], bool]:
        objet = None if pdfium_c.FPDFText_IsGenerated(textpage, i) == 1 else pdfium_c.FPDFText_GetTextObject(textpage, i)
        return (serrees.get(_adresse(objet)) if objet else None), pdfium_c.FPDFText_GetUnicode(textpage, i) in _BLANCS

    def dehors(i: int, bb: Boite) -> bool:
        if not pdfium_c.FPDFText_GetCharBox(textpage, i, g, d, b, h):
            return False
        cx, cy = (g.value + d.value) / 2, (b.value + h.value) / 2
        return not (bb[0] - _TOLERANCE <= cx <= bb[2] + _TOLERANCE and bb[1] - _TOLERANCE <= cy <= bb[3] + _TOLERANCE)

    masques: set[int] = set()
    for (bb, _blanc), suite in groupby(range(textpage.count_chars()), key=boite):
        mot = list(suite)
        if bb is not None and all(dehors(i, bb) for i in mot):
            masques.update(mot)
    return frozenset(masques)


# ─── Mémoire (H §3.3) ─────────────────────────────────────────────────────────

_LIBC: Optional[ctypes.CDLL] = None


def _rendre_la_memoire() -> None:
    """Rend au système la mémoire libérée par PDFium. Après un plan vectoriel lourd, glibc
    la garde : 585 Mo mesurés sur Gueux (sans fuite) ; ``malloc_trim(0)`` la rend (43 Mo).
    Sans glibc (macOS, musl) : rien."""
    global _LIBC
    try:
        if _LIBC is None:
            _LIBC = ctypes.CDLL("libc.so.6")
        _LIBC.malloc_trim(0)
    except (OSError, AttributeError):
        pass
