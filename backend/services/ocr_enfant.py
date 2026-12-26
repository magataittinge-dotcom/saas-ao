"""Rend lisible un PDF numérisé : chaque page en image est remplacée par la même image, sous laquelle Tesseract a posé le texte
qu'il y reconnaît, invisible et à sa place. Les autres pages sont recopiées telles quelles : mêmes pages, mêmes numéros.

Lancé seul et isolé par ``services/ocr_local.py`` (dossier jetable, ni réseau, ni ``.env``, ni ``uploads/``) ; jamais importé par
l'API. Entrée : ``entree.pdf``, ou ``entree.image`` (la photo d'une page). Sorties : ``avance.txt`` (pages faites), ``bilan.json`` (numéros des pages reconnues, et des pages
blanches), ``copie.pdf`` si une page au moins est reconnue."""
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageOps

DPI_MIN, DPI_MAX = 200, 300     # la résolution de la numérisation, entre ces bornes : l'agrandir n'apprend rien
PIXELS_MAX = 9_000_000          # un A4 à 300 points par pouce, un A3 à 200
COTE_MAX = 3508                 # la hauteur d'un A4 à 300 points par pouce
PHOTO_MAX = 75_000_000          # octets d'une photo une fois ouverte ; un JPEG s'ouvre déjà réduit, et en gris
QUALITE_JPEG = 70
DELAI_PAGE_S = 90
ENCRE_MIN = 0.0005              # part des points sombres : en dessous, le verso blanc d'une feuille
# La confiance que Tesseract donne à un mot, sur 100. Les mots sûrs se comptent, sans moyenne sur la page : les pointillés d'un
# sommaire donnent beaucoup de faux mots à côté des bons, une photo n'en donne aucun de sûr.
SUR = 75
SURS_MIN = 3
DE_TRAVERS = 15                 # moins de mots sûrs que cela : la page est peut-être couchée ou à l'envers
_MOT = re.compile(r"[^\W_]{2,}")


class Bilan(NamedTuple):
    reconnue: bool
    blanche: bool = False


def _tesseract(programme: str, *arguments: str) -> str:
    """Un seul fil : le serveur a deux cœurs, et l'API en a besoin d'un."""
    fini = subprocess.run([programme, *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=DELAI_PAGE_S, env={**os.environ, "OMP_THREAD_LIMIT": "1"}, check=False)
    return fini.stdout.decode("utf-8", errors="replace")


def _resolution(page: pdfium.PdfPage) -> int:
    largeur, hauteur = (cote / 72 for cote in page.get_size())
    pixels = max((max(image.get_px_size()) for image in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3)), default=0)
    dpi = min(DPI_MAX, max(DPI_MIN, round(pixels / max(largeur, hauteur))))
    return min(dpi, int(math.sqrt(PIXELS_MAX / (largeur * hauteur))))


def _imprimer(page: pdfium.PdfPage, dpi: int, nom: str) -> list[int]:
    """Écrit ``<nom>.jpg`` et rend l'histogramme de ses gris. L'image quitte la mémoire avant que Tesseract n'y charge la sienne :
    le serveur est petit (budget dans deploy/systemd/synorix-api.service)."""
    rendu = page.render(scale=dpi / 72, grayscale=True)
    image = rendu.to_pil()
    image.save(f"{nom}.jpg", quality=QUALITE_JPEG, dpi=(dpi, dpi))
    points = image.histogram()
    image.close()
    rendu.close()
    return points


def _redresser(angle: int, dpi: int, nom: str) -> None:
    with Image.open(f"{nom}.jpg") as image:
        droite = image.rotate(-angle, expand=True)
    droite.save(f"{nom}.jpg", quality=QUALITE_JPEG, dpi=(dpi, dpi))


def _reconnaitre(dpi: int, nom: str, programme: str) -> int:
    """Écrit ``<nom>.pdf`` depuis ``<nom>.jpg`` et compte ses mots sûrs. ``--psm 4`` : une colonne de lignes de toutes tailles, la
    seule lecture qui garde ensemble les cases d'une même ligne de tableau (« Effectif | 5 personnes minimum »).
    ``thresholding_method=2`` : le noir se juge d'après ses voisins, et l'ombre d'une photo n'efface plus le texte."""
    _tesseract(programme, f"{nom}.jpg", nom, "-l", "fra", "--psm", "4", "--dpi", str(dpi), "-c", "thresholding_method=2", "pdf", "tsv")
    mots = (ligne.split("\t") for ligne in Path(f"{nom}.tsv").read_text(encoding="utf-8", errors="replace").splitlines()[1:])
    return sum(len(mot) == 12 and mot[0] == "5" and float(mot[10]) >= SUR and bool(_MOT.search(mot[11])) for mot in mots)


def _de_travers(nom: str, programme: str) -> int:
    """De combien tourner l'image, dans le sens des aiguilles d'une montre, pour la remettre à l'endroit."""
    trouve = re.search(r"Rotate:\s*(90|180|270)\b", _tesseract(programme, f"{nom}.jpg", "stdout", "--psm", "0"))
    return int(trouve.group(1)) if trouve else 0


def lire_page(pdf: pdfium.PdfDocument, numero: int, programme: str) -> Bilan:
    """Reconnue : ``p<numero>.pdf`` remplace cette page. Une page qui portait déjà l'essentiel de son texte garde le sien."""
    page, nom = pdf[numero - 1], f"p{numero}"
    dpi = _resolution(page)
    points = _imprimer(page, dpi, nom)
    deja = len(_MOT.findall(page.get_textpage().get_text_bounded()))
    page.close()
    if sum(points[:128]) < ENCRE_MIN * sum(points):
        return Bilan(False, blanche=True)
    surs = _reconnaitre(dpi, nom, programme)
    if surs < DE_TRAVERS and (angle := _de_travers(nom, programme)):
        _redresser(angle, dpi, nom)
        surs = _reconnaitre(dpi, nom, programme)
    return Bilan(surs >= max(SURS_MIN, 1.5 * deja))


def feuille(photo: str) -> None:
    """La photo d'une page, à l'endroit, devient la page d'un ``entree.pdf``."""
    with Image.open(photo, formats=("JPEG", "PNG")) as image:
        image.draft("L", tuple(cote * COTE_MAX // max(image.size) for cote in image.size))
        if image.width * image.height * len(image.getbands()) > PHOTO_MAX:
            raise ValueError("image trop grande")
        droite = ImageOps.exif_transpose(image.convert("L"))
    droite.thumbnail((COTE_MAX, COTE_MAX))
    droite.save("entree.pdf", resolution=max(droite.size) * DPI_MAX / COTE_MAX, quality=QUALITE_JPEG)


def composer(pdf: pdfium.PdfDocument, lues: list[int]) -> None:
    copie = pdfium.PdfDocument.new()
    attente: list[int] = []         # pages voisines recopiées d'un coup : leurs polices ne sont pas répétées

    def recopier() -> None:
        if attente:
            copie.import_pages(pdf, pages=list(attente))
            attente.clear()

    for numero in range(1, len(pdf) + 1):
        if numero not in lues:
            attente.append(numero - 1)
            continue
        recopier()
        page = pdfium.PdfDocument(f"p{numero}.pdf")
        copie.import_pages(page)
        page.close()
    recopier()
    copie.save("copie.pdf")


def main() -> None:
    demande = json.loads(sys.argv[1])
    os.nice(10)
    if os.path.exists("entree.image"):
        feuille("entree.image")
    pdf = pdfium.PdfDocument("entree.pdf")
    lues, blanches = [], []
    for faites, numero in enumerate(demande["pages"], start=1):
        try:
            bilan = lire_page(pdf, numero, demande["tesseract"])
        except (OSError, ValueError, subprocess.SubprocessError, pdfium.PdfiumError):
            continue                # cette page reste une image, les autres se lisent
        finally:
            Path("avance.txt").write_text(str(faites), encoding="ascii")
        if bilan.reconnue:
            lues.append(numero)
        elif bilan.blanche:
            blanches.append(numero)
    if lues:
        composer(pdf, lues)
    Path("bilan.json").write_text(json.dumps({"lues": lues, "blanches": blanches}), encoding="ascii")


if __name__ == "__main__":
    main()
