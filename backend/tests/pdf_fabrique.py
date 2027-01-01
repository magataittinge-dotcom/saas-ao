"""Fabrique de PDF de test sans PyMuPDF (pypdfium2 seul) — plan H, §4.2.

Remplace, dans les tests, ``fitz.open()`` + ``new_page()`` + ``insert_text`` /
``insert_textbox`` + ``save`` / ``tobytes`` :
- police standard Helvetica (aucun fichier de police) ;
- une ligne de texte = un objet texte ; « \\n » = ligne suivante ;
- retour à la ligne automatique à ``largeur_car`` caractères (80 par défaut) :
  au-delà, une ligne sort de la page A4 et les lecteurs la coupent ;
  ``largeur_car=None`` garde chaque ligne entière, comme ``insert_text`` ;
- ``""`` = page vide (cas du « PDF scanné »).

Aller-retour exact, vérifié : PyMuPDF (``page.get_text()``) relit le texte écrit,
lignes repliées comprises, suivi d'un « \\n » final ; accents, « — », « ’ », « œ »,
« « » » et « % » compris.

PDFium n'est pas thread-safe : la fabrique travaille sous ``VERROU_PDFIUM``, comme
``services/pdf_lecture.py``, et ne rend que des octets.
"""
from __future__ import annotations

import ctypes
import io
import re
import struct
import textwrap
from pathlib import Path
from typing import Optional

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from services.pdf_lecture import VERROU_PDFIUM

A4 = (595.0, 842.0)   # points PDF


def _objet_texte(pdf, police, ligne: str, x: float, y: float, taille: float = 11.0):
    obj = pdfium_c.FPDFPageObj_CreateTextObj(pdf, police, taille)
    tampon = (ligne + "\x00").encode("utf-16-le")
    pdfium_c.FPDFText_SetText(obj, ctypes.cast(tampon, ctypes.POINTER(ctypes.c_ushort)))
    pdfium_c.FPDFPageObj_Transform(obj, 1, 0, 0, 1, x, y)
    return obj


def _enregistrer(pdf) -> bytes:
    sortie = io.BytesIO()
    pdf.save(sortie)
    return sortie.getvalue()


def pdf_texte(
    pages: list[str],
    taille: float = 11.0,
    x: float = 72.0,
    y_haut: float = 100.0,
    largeur_car: Optional[int] = 80,
) -> bytes:
    """Les octets d'un PDF dont la page i porte le texte ``pages[i]`` (``""`` = page vide)."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            for texte in pages:
                page = pdf.new_page(*A4)
                lignes: list[str] = []
                for ligne in texte.split("\n"):
                    lignes += textwrap.wrap(ligne, largeur_car) if (largeur_car and ligne) else [ligne]
                for k, ligne in enumerate(lignes):
                    if ligne:
                        # origine PDF en bas à gauche : la ligne k descend de 1,25 × la taille
                        y = A4[1] - y_haut - k * taille * 1.25
                        pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, ligne, x, y, taille))
                page.gen_content()
                page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_lignes(*lignes: tuple[str, float, float]) -> bytes:
    """Une page dont les lignes ``(texte, x, y)`` s'écrivent dans le fichier dans l'ordre donné, où qu'elles soient sur la page."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            page = pdf.new_page(*A4)
            for texte, x, y in lignes:
                pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, texte, x, y))
            page.gen_content()
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_dessin(textes: list[tuple], cases: list[tuple] = (), traits: list[tuple] = (), rotation: int = 0, pages: int = 1) -> bytes:
    """Des pages en paysage (842 × 595) qui montrent ce dessin, origine en haut à gauche : ``(texte, x, y de la ligne)``, cases coloriées
    ``(gauche, haut, droite, bas, (r, v, b))``, une quatrième teinte à 0 les rend transparentes, et traits noirs ``(gauche, haut, droite, bas)``. ``rotation`` 90 : la page est en portrait
    dans le fichier, tournée à l'affichage, comme en sortent des tableurs."""
    def rectangle(page, gauche, haut, droite, bas, couleur):
        x, y, l, h = (haut, gauche, bas - haut, droite - gauche) if rotation else (gauche, 595 - bas, droite - gauche, bas - haut)
        objet = pdfium_c.FPDFPageObj_CreateNewRect(x, y, l, h)
        pdfium_c.FPDFPageObj_SetFillColor(objet, *(*couleur, 255)[:4])
        pdfium_c.FPDFPath_SetDrawMode(objet, pdfium_c.FPDF_FILLMODE_WINDING, False)
        pdfium_c.FPDFPage_InsertObject(page, objet)

    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            for _ in range(pages):
                page = pdf.new_page(*((595, 842) if rotation else (842, 595)))
                for case in cases:
                    rectangle(page, *case)
                for trait in traits:
                    rectangle(page, *trait, (0, 0, 0))
                for texte, x, y in textes:
                    objet = _objet_texte(pdf, police, texte, 0, 0, 8.0)
                    pdfium_c.FPDFPageObj_Transform(objet, *((0, 1, -1, 0, y, x) if rotation else (1, 0, 0, 1, x, 595 - y)))
                    pdfium_c.FPDFPage_InsertObject(page, objet)
                page.set_rotation(rotation)
                page.gen_content()
                page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_formulaire(textes: list[tuple], cases: list[tuple], pages: int = 1) -> bytes:
    """Des pages A4 comme Word les enregistre depuis un formulaire : ``(texte, x, y de la ligne)``, origine en haut à gauche, et une case
    ``(gauche, bas, côté, cochée)`` en carré tracé, deux traits en croix quand elle est cochée."""
    def chemin(page, *points, ferme=False):
        objet = pdfium_c.FPDFPageObj_CreateNewPath(*points[0])
        for x, y in points[1:]:
            pdfium_c.FPDFPath_LineTo(objet, x, y)
        if ferme:
            pdfium_c.FPDFPath_Close(objet)
        pdfium_c.FPDFPath_SetDrawMode(objet, pdfium_c.FPDF_FILLMODE_NONE, True)
        pdfium_c.FPDFPage_InsertObject(page, objet)

    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            for _ in range(pages):
                page = pdf.new_page(*A4)
                for texte, x, y in textes:
                    pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, texte, x, A4[1] - y, 10.0))
                for x, y, cote, cochee in cases:
                    b = A4[1] - y - 1
                    coins = (x, b), (x + cote, b), (x + cote, b + cote), (x, b + cote)
                    chemin(page, *coins, ferme=True)
                    if cochee:
                        chemin(page, coins[0], coins[2])
                        chemin(page, coins[1], coins[3])
                page.gen_content()
                page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def ecrire_pdf(chemin: Path, pages: list[str], **options) -> Path:
    """Écrit le PDF de ``pdf_texte(pages, **options)`` dans ``chemin`` et le rend."""
    chemin = Path(chemin)
    chemin.write_bytes(pdf_texte(pages, **options))
    return chemin


def pdf_avec_page_illisible(pages: list[str], numero: int) -> bytes:
    """Le PDF de ``pdf_texte(pages)`` dont la page ``numero`` (1 = première) ne se charge
    plus : son entrée de l'arbre des pages (``/Kids``) devient ``null``, de même longueur
    (la table des positions reste juste) ; ``/Count`` garde le nombre de pages. PDFium
    compte toutes les pages et refuse de charger celle-là ; PyMuPDF refuse le document."""
    octets = pdf_texte(pages)
    debut = octets.index(b"/Kids[")
    fin = octets.index(b"]", debut)
    entree = list(re.finditer(rb"\d+ 0 R", octets[debut:fin]))[numero - 1]
    a, b = debut + entree.start(), debut + entree.end()
    return octets[:a] + b"null".ljust(b - a) + octets[b:]


def images_par_page(octets: bytes) -> list[int]:
    """Relevé pour les tests : le nombre d'images de chaque page d'un PDF (formulaires
    compris), lu sous ``VERROU_PDFIUM`` (remplace ``page.get_images()`` de PyMuPDF)."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument(octets)
        try:
            nombres = []
            for index in range(len(pdf)):
                page = pdf[index]
                try:
                    nombres.append(sum(1 for _ in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE])))
                finally:
                    page.close()
            return nombres
        finally:
            pdf.close()


def pdf_texte_masque(visible: str, masque: str) -> bytes:
    """Une page : ``visible`` en haut, ``masque`` en bas, et un détourage qui ne garde que
    la moitié haute de la page. Le texte du bas est dans le PDF mais invisible : le cas des
    figures qui embarquent la page d'un autre PDF (plan H, §2.3)."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            page = pdf.new_page(*A4)
            pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, visible, 72, 742))
            pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, masque, 72, 200))
            page.gen_content()
            detourage = pdfium_c.FPDF_CreateClipPath(0, A4[1] / 2, A4[0], A4[1])
            pdfium_c.FPDFPage_InsertClipPath(page, detourage)
            pdfium_c.FPDF_DestroyClipPath(detourage)
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_case_etroite(texte: str, rogne: float, suite: str = "") -> bytes:
    """Une page : la case d'un tableau, détourée ``rogne`` points avant la fin de son ``texte``, et une ``suite`` tout à fait dehors."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            page = pdf.new_page(*A4)
            objet = _objet_texte(pdf, police, texte, 72, 742)
            bords = [ctypes.c_float() for _ in range(4)]
            pdfium_c.FPDFPageObj_GetBounds(objet, *bords)
            pdfium_c.FPDFPage_InsertObject(page, objet)
            if suite:
                pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, suite, bords[2].value + 60, 742))
            page.gen_content()
            detourage = pdfium_c.FPDF_CreateClipPath(0, A4[1] / 2, bords[2].value - rogne, A4[1])
            pdfium_c.FPDFPage_InsertClipPath(page, detourage)
            pdfium_c.FPDF_DestroyClipPath(detourage)
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_avec_annotation(texte_page: str, texte_annotation: Optional[str] = None,
                        lien: bool = False) -> bytes:
    """Une page de texte, avec un lien et/ou une annotation (tampon) qui porte
    ``texte_annotation`` HORS du contenu de la page, comme un champ de formulaire rempli
    (plan H, §2.4)."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            page = pdf.new_page(*A4)
            pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, texte_page, 72, 742))
            page.gen_content()
            if lien:
                annotation = pdfium_c.FPDFPage_CreateAnnot(page, pdfium_c.FPDF_ANNOT_LINK)
                pdfium_c.FPDFAnnot_SetRect(annotation, pdfium_c.FS_RECTF(72, 735, 200, 755))
                pdfium_c.FPDFAnnot_SetURI(annotation, b"https://exemple.fr\x00")
                pdfium_c.FPDFPage_CloseAnnot(annotation)
            if texte_annotation:
                annotation = pdfium_c.FPDFPage_CreateAnnot(page, pdfium_c.FPDF_ANNOT_STAMP)
                pdfium_c.FPDFAnnot_SetRect(annotation, pdfium_c.FS_RECTF(60, 580, 400, 640))
                pdfium_c.FPDFAnnot_AppendObject(annotation, _objet_texte(pdf, police, texte_annotation, 72, 600))
                pdfium_c.FPDFPage_CloseAnnot(annotation)
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_piege(mo: int) -> bytes:
    """PDF « bombe » : un flux de contenu Flate qui se décompresse en ``mo`` Mo de blancs
    (quelques centaines de Ko sur le disque). Sans plafond, PDFium alloue tout au chargement
    de la page. Fabriqué à la main : aucune donnée de DCE."""
    import zlib
    c = zlib.compressobj(9)
    bloc = b" " * (1 << 20)
    flux = b"".join([c.compress(bloc) for _ in range(mo)] + [c.flush()])
    objets = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R>>",
        b"<</Length %d/Filter/FlateDecode>>\nstream\n" % len(flux) + flux + b"\nendstream",
    ]
    sortie, positions = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objets, 1):
        positions.append(len(sortie))
        sortie += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(sortie)
    sortie += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objets) + 1)
    for p in positions:
        sortie += b"%010d 00000 n \n" % p
    sortie += b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objets) + 1, xref)
    return bytes(sortie)


def pdf_pivote(octets: bytes, angle: int, taille_page: Optional[tuple[float, float]] = None) -> bytes:
    """Le même PDF dont la première page porte /Rotate ``angle`` (90, 180, 270) ; si
    ``taille_page`` est donnée, sa MediaBox devient (largeur, hauteur) en points."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument(octets)
        try:
            page = pdf[0]
            page.set_rotation(angle)
            if taille_page is not None:
                page.set_mediabox(0, 0, *taille_page)
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_regle(octets: bytes, rotation: int = 0, cadre: Optional[tuple] = None) -> bytes:
    """Le PDF ``octets`` avec la page 1 tournée de ``rotation`` degrés (``/Rotate``) et/ou
    un cadre visible (cropbox ``(gauche, bas, droite, haut)``, en points) : les pages
    tournées ou rognées des plans (sujet A, positions des passages)."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument(octets)
        try:
            page = pdf[0]
            if rotation:
                page.set_rotation(rotation)
            if cadre:
                page.set_cropbox(*cadre)
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_texte_vertical(horizontal: str, vertical: str) -> bytes:
    """Une page : ``horizontal`` en haut, ``vertical`` écrit de bas en haut (rotation de
    90°, les étiquettes verticales des plans) en bas à gauche."""
    with VERROU_PDFIUM:
        pdf = pdfium.PdfDocument.new()
        try:
            police = pdfium_c.FPDFText_LoadStandardFont(pdf, b"Helvetica")
            page = pdf.new_page(*A4)
            pdfium_c.FPDFPage_InsertObject(page, _objet_texte(pdf, police, horizontal, 72, 742))
            etiquette = pdfium_c.FPDFPageObj_CreateTextObj(pdf, police, 11.0)
            tampon = (vertical + "\x00").encode("utf-16-le")
            pdfium_c.FPDFText_SetText(etiquette, ctypes.cast(tampon, ctypes.POINTER(ctypes.c_ushort)))
            pdfium_c.FPDFPageObj_Transform(etiquette, 0, 1, -1, 0, 100, 200)
            pdfium_c.FPDFPage_InsertObject(page, etiquette)
            page.gen_content()
            page.close()
            return _enregistrer(pdf)
        finally:
            pdf.close()


def pdf_numerise(pages: list[str], natives: tuple[int, ...] = (), couchees: tuple[int, ...] = (), resolution: int = 200,
                 taille: float = 11.0) -> bytes:
    """``pdf_texte(pages)`` imprimé puis numérisé : chaque page n'est plus que son image, sauf celles de ``natives`` (1 = première) ;
    celles de ``couchees`` sont passées de travers, un quart de tour à gauche."""
    from PIL import Image

    with VERROU_PDFIUM:
        source, copie = pdfium.PdfDocument(pdf_texte(pages, taille=taille)), pdfium.PdfDocument.new()
        try:
            for index in range(len(pages)):
                if index + 1 in natives:
                    copie.import_pages(source, pages=[index])
                    continue
                page = source[index]
                image = page.render(scale=resolution / 72, grayscale=True).to_pil().convert("L")
                page.close()
                if index + 1 in couchees:
                    image = image.transpose(Image.Transpose.ROTATE_90)
                tampon = io.BytesIO()
                image.save(tampon, "PDF", resolution=resolution)
                scan = pdfium.PdfDocument(tampon.getvalue())
                copie.import_pages(scan)
                scan.close()
            return _enregistrer(copie)
        finally:
            copie.close()
            source.close()


def photographie(page: str, format_: str = "JPEG", couchee: bool = True, resolution: int = 220) -> bytes:
    """``page`` imprimée puis prise au téléphone : posée sur une table sombre, un peu de biais, une ombre sur le haut ; l'appareil était tenu
    de côté (``couchee``), et ne le dit que dans l'EXIF."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    with VERROU_PDFIUM:
        source = pdfium.PdfDocument(pdf_texte([page]))
        feuille = source[0].render(scale=resolution / 72, grayscale=True).to_pil().convert("L")
        source.close()
    image = feuille.rotate(1.5, Image.Resampling.BICUBIC, expand=True, fillcolor=70)
    ombre = Image.new("L", image.size, 245)
    ImageDraw.Draw(ombre).polygon([(0, 0), (image.width, 0), (image.width, image.height // 2), (0, image.height * 2 // 3)], fill=80)
    image = ImageChops.multiply(image, ombre.filter(ImageFilter.GaussianBlur(25)))
    exif = Image.Exif()
    if couchee:
        image, exif[0x0112] = image.transpose(Image.Transpose.ROTATE_90), 6
    tampon = io.BytesIO()
    image.save(tampon, format_, exif=exif)
    return tampon.getvalue()


def police_jointe(numeros: dict[str, int], format_: int = 4) -> bytes:
    """Un programme TrueType réduit à sa table Unicode (``cmap``) : lettre → numéro de glyphe."""
    lettres = sorted((ord(lettre), numero) for lettre, numero in numeros.items())
    if format_ == 12:
        table = struct.pack(">HHIII", 12, 0, 16 + 12 * len(lettres), 0, len(lettres)) + b"".join(struct.pack(">III", c, c, n) for c, n in lettres)
    else:
        # un segment par lettre (écart), sauf la dernière, lue par renvoi ; puis le segment de fin
        segments = len(lettres) + 1
        fins = [c for c, _ in lettres] + [0xFFFF]
        ecarts = [(n - c) & 0xFFFF for c, n in lettres[:-1]] + [0, 1]
        renvois = [0] * (segments - 2) + [4, 0]            # du renvoi lui-même à la première place de la table des glyphes
        corps = (struct.pack(f">{segments}H", *fins) + b"\0\0" + b"".join(struct.pack(f">{segments}H", *colonne) for colonne in (fins, ecarts, renvois))
                 + struct.pack(">H", lettres[-1][1]))
        table = struct.pack(">7H", 4, 14 + len(corps), 0, 2 * segments, 0, 0, 0) + corps
    index = struct.pack(">HHHHI", 0, 1, 3, 10 if format_ == 12 else 1, 12)
    return struct.pack(">IHHHH", 0x00010000, 1, 0, 0, 0) + b"cmap" + struct.pack(">III", 0, 28, len(index + table)) + index + table


def pdf_lettres_decalees(pages: list[list[str]], dit_ses_lettres: bool = True, format_: int = 4) -> bytes:
    """Un PDF comme en écrit un Word pour Mac : texte rangé par numéro de glyphe, table des caractères (``/ToUnicode``) vide. L'œil lit le
    texte, un programme lit les numéros. ``dit_ses_lettres`` : la police jointe garde sa table Unicode, d'où les lettres se retrouvent."""
    numeros = {lettre: 0x100 + rang for rang, lettre in enumerate(sorted(set("".join(ligne for page in pages for ligne in page))))}
    objets = [b"<</Type/Catalog/Pages 2 0 R>>",
              b"<</Type/Pages/Count %d/Kids[%s]>>" % (len(pages), b" ".join(b"%d 0 R" % (8 + 2 * n) for n in range(len(pages)))),
              b"<</Type/Font/Subtype/Type0/BaseFont/AAAAAA+Calibri/Encoding/Identity-H/DescendantFonts[4 0 R]/ToUnicode 7 0 R>>",
              b"<</Type/Font/Subtype/CIDFontType2/BaseFont/AAAAAA+Calibri/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>"
              b"/FontDescriptor 5 0 R/DW 500/CIDToGIDMap/Identity>>",
              b"<</Type/FontDescriptor/FontName/AAAAAA+Calibri/Flags 4/FontBBox[0 -250 1000 750]/ItalicAngle 0/Ascent 750/Descent -250"
              b"/CapHeight 640/StemV 80/FontFile2 6 0 R>>",
              _flux(police_jointe(numeros, format_) if dit_ses_lettres else b"rien"), _flux(b"")]
    for n, lignes in enumerate(pages):
        ecrit = "".join(f"<{''.join(f'{numeros[c]:04x}' for c in ligne)}> Tj 0 -16 Td " for ligne in lignes)
        objets += [b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 3 0 R>>>>/Contents %d 0 R>>" % (9 + 2 * n),
                   _flux(f"BT /F1 11 Tf 60 780 Td {ecrit}ET".encode("ascii"))]
    return _assembler(objets)


def _flux(contenu: bytes) -> bytes:
    return b"<</Length %d>>stream\n" % len(contenu) + contenu + b"\nendstream"


def _assembler(objets: list[bytes]) -> bytes:
    """Un PDF fait de ces objets, numérotés dans l'ordre ; le premier est le catalogue."""
    sortie, places = bytearray(b"%PDF-1.4\n"), []
    for n, objet in enumerate(objets, 1):
        places.append(len(sortie))
        sortie += b"%d 0 obj" % n + objet + b"\nendobj\n"
    debut = len(sortie)
    sortie += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objets) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return bytes(sortie + b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(objets) + 1, debut))
