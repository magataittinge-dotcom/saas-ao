"""Une attestation prise en photo part en PDF dans le dossier de réponse.

Des règlements n'admettent que Word, Excel et PDF (« toute offre dans un autre format sera déclarée irrecevable ») ; aucun ne refuse le PDF.
Une photo JPEG y entre telle quelle, sans être recompressée ; un PNG, ou une photo en miroir, est redessiné. Une page A4, dans le sens de
l'image. Le fichier déposé n'est jamais modifié."""
from __future__ import annotations

import io
import zlib
from pathlib import Path

from PIL import Image, ImageOps

EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
PIXELS_MAX = 40_000_000            # redessinés en mémoire ; une photo JPEG droite n'est, elle, jamais décodée
_A4, _MARGE = (595, 842), 18       # en points
_ORIENTATION = 0x0112              # EXIF : comment l'appareil était tenu
_ROTATIONS = {1: 0, 3: 180, 6: 90, 8: 270}


class ImageIllisible(ValueError):
    """L'image ne s'ouvre pas, ou se redessinerait en trop de mémoire : elle part telle quelle."""


def est_une_image(chemin: Path) -> bool:
    return chemin.suffix.lower() in EXTENSIONS


def en_pdf(chemin: Path) -> bytes:
    try:
        with Image.open(chemin, formats=("JPEG", "PNG")) as image:
            tournee = _ROTATIONS.get(image.getexif().get(_ORIENTATION, 1))
            if image.format == "JPEG" and image.mode in ("L", "RGB") and tournee is not None:
                return _page(chemin.read_bytes(), "DCTDecode", image.size, image.mode, tournee)
            if image.width * image.height > PIXELS_MAX:
                raise ImageIllisible("trop de pixels à redessiner")
            droite = _sur_fond_blanc(ImageOps.exif_transpose(image))
            return _page(zlib.compress(droite.tobytes(), 6), "FlateDecode", droite.size, droite.mode, 0)
    except ImageIllisible:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageIllisible(type(exc).__name__) from exc


def _sur_fond_blanc(image: Image.Image) -> Image.Image:
    if image.mode in ("L", "RGB"):
        return image
    if image.mode in ("1", "CMYK", "I;16", "I"):
        return image.convert("L" if image.mode != "CMYK" else "RGB")
    couleurs = image.convert("RGBA")
    fond = Image.new("RGB", image.size, "white")
    fond.paste(couleurs, mask=couleurs.getchannel("A"))
    return fond


def _page(flux: bytes, filtre: str, taille: tuple[int, int], mode: str, tournee: int) -> bytes:
    """Un PDF d'une page : l'image, centrée, à la plus grande taille que la feuille permet."""
    page = _A4 if taille[1] >= taille[0] else _A4[::-1]
    echelle = min((cote - 2 * _MARGE) / pixels for cote, pixels in zip(page, taille))
    large, haut = (pixels * echelle for pixels in taille)
    dessin = f"q {large:.2f} 0 0 {haut:.2f} {(page[0] - large) / 2:.2f} {(page[1] - haut) / 2:.2f} cm /I Do Q".encode()
    objets = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page[0]} {page[1]}] /Rotate {tournee} "
         "/Resources << /XObject << /I 5 0 R >> >> /Contents 4 0 R >>").encode(),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(dessin), dessin),
        (f"<< /Type /XObject /Subtype /Image /Width {taille[0]} /Height {taille[1]} /BitsPerComponent 8 "
         f"/ColorSpace /Device{'Gray' if mode == 'L' else 'RGB'} /Filter /{filtre} /Length {len(flux)} >>\nstream\n").encode() + flux + b"\nendstream",
    ]
    sortie, places = io.BytesIO(), []
    sortie.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    for numero, objet in enumerate(objets, 1):
        places.append(sortie.tell())
        sortie.write(b"%d 0 obj\n%s\nendobj\n" % (numero, objet))
    table = sortie.tell()
    sortie.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objets) + 1))
    sortie.write(b"".join(b"%010d 00000 n \n" % place for place in places))
    sortie.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objets) + 1, table))
    return sortie.getvalue()
