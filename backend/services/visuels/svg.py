"""Primitives SVG des visuels du mémoire.

Unité du viewBox = 1 point typographique : un texte de 9 unités s'imprime à 9 pt
quand l'image est posée à sa largeur nominale (LARGEUR_PORTRAIT = 17 cm,
LARGEUR_PAYSAGE = 25,7 cm).

Seulement des attributs SVG de base, ce que Word et LibreOffice savent lire :
jamais de <pattern> (LibreOffice le transforme en milliers de petites images),
de <foreignObject>, de filtre ni de <style>.
"""
from __future__ import annotations

import html

from .couleurs import Theme
from .texte import largeur, nettoyer

POLICE = "Carlito, Calibri, 'Liberation Sans', Arial, sans-serif"
LARGEUR_PORTRAIT = 482.0   # 17 cm
LARGEUR_PAYSAGE = 728.0    # 25,7 cm
BALISES_INTERDITES = ("<pattern", "<foreignobject", "<filter", "<style", "<image", "<script")


def esc(s) -> str:
    return html.escape(nettoyer(s), quote=True)


def t(x, y, s, taille: float = 9, gras=False, fill="#2B3543", ancre="start", extra=""):
    poids = ' font-weight="bold"' if gras else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{taille}"{poids} fill="{fill}" '
            f'text-anchor="{ancre}"{extra}>{esc(s)}</text>')


def r(x, y, w, h, fill="none", stroke="none", sw=0.75, rx: float = 0, extra=""):
    return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{extra}/>')


def ligne(x1, y1, x2, y2, stroke="#C9D1DB", sw=0.75, extra=""):
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{stroke}" stroke-width="{sw}"{extra}/>')


def chemin(d, stroke="#C9D1DB", sw=0.75, fill="none", extra=""):
    return f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{extra}/>'


def cercle(cx, cy, rr, fill="none", stroke="none", sw=0.75, extra=""):
    return (f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rr:.1f}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}"{extra}/>')


def document_svg(w: float, h: float, corps: str, titre: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" '
            f'width="{w:.0f}pt" height="{h:.0f}pt" font-family="{POLICE}">'
            f'<title>{esc(titre)}</title>'
            f'<rect width="{w:.0f}" height="{h:.0f}" fill="#FFFFFF"/>{corps}</svg>')


def pastille(x, y, s, th: Theme, fond=None, texte=None, taille: float = 7):
    """Petite étiquette arrondie ; renvoie (svg, largeur)."""
    w = largeur(s, taille, True) + 9
    fond = fond or th.accent_clair
    texte = texte or th.accent_fonce
    return (r(x, y, w, taille + 5, fill=fond, rx=(taille + 5) / 2)
            + t(x + w / 2, y + taille + 1.2, s, taille, True, texte, "middle"), w)


def initiales(nom: str) -> str:
    parties = [p for p in nom.replace("-", " ").split() if p[:1].isalpha()]
    if not parties:
        return "?"
    return (parties[0][0] + (parties[-1][0] if len(parties) > 1 else "")).upper()


def svg_conforme(svg: str) -> list[str]:
    """Balises interdites présentes dans le SVG (liste vide = conforme)."""
    bas = svg.lower()
    return [b for b in BALISES_INTERDITES if b in bas]
