"""Planning prévisionnel (Gantt v2) : SVG lisible une fois imprimé, 0 € d'API.

Données : les phases saisies à l'étape « Rédiger », [{nom, duree_semaines, debut_semaine}] ; sans semaine de début, une phase suit la
précédente. Elles se chevauchent comme sur un vrai chantier.
Aucune date n'est inventée : l'axe est en semaines (S1 = première semaine du planning) et
en « mois » relatifs (1 mois = 4,3 semaines) ; aucun jour de calendrier.

Lisibilité imprimée : le viewBox est en points et le visuel est posé à sa largeur nominale
(17 cm portrait, 25,7 cm paysage), donc tout texte y est >= 8 pt. Page A4 paysage dès que
le planning dépasse 26 semaines, sauf là où elle coûterait trop : debout, il reste lisible.
Libellés entiers (retour à la ligne, jamais coupés).
Contraste : texte sombre sur fond blanc, jamais de texte clair sur la barre (la durée est
écrite à côté) ; barre en couleur foncée, lisible en noir et blanc.
"""
from __future__ import annotations

import math

from services.accords import accord

from .couleurs import Theme
from .limites import GANTT_DUREE_MAX, GANTT_MAX_PHASES, GANTT_TOTAL_MAX
from .modele import Visuel
from .svg import LARGEUR_PAYSAGE, LARGEUR_PORTRAIT, document_svg, ligne, r, t
from .texte import couper, largeur, nettoyer

SEUIL_PAYSAGE = 26          # semaines au-delà desquelles on passe en A4 paysage
HAUTEUR_MAX_PAYSAGE = 400.0  # points : A4 paysage moins marges, titre et légende
HAUTEUR_MAX_PORTRAIT = 600.0
SEMAINES_PAR_MOIS = 52 / 12


def _entier(phase: dict, cle: str) -> int:
    try:
        return int(phase.get(cle) or 0)
    except (TypeError, ValueError):
        return 0


def total(propres: list[dict]) -> int:
    """La dernière semaine du planning."""
    return max(p["fin"] for p in propres)


def phases_valides(phases) -> list[dict] | None:
    """[{nom, duree, debut, fin}] nettoyées et bornées, ou None si rien d'exploitable ou hors bornes. ``debut`` et ``fin`` sont les
    numéros de leurs semaines, la première étant S1."""
    propres, fin = [], 0
    for p in phases or []:
        if not isinstance(p, dict):
            continue
        nom, duree, debut = " ".join(nettoyer(p.get("nom") or "").split()), _entier(p, "duree_semaines"), _entier(p, "debut_semaine")
        if nom and duree > 0:
            debut = debut if debut > 0 else fin + 1
            propres.append({"nom": nom, "duree": duree, "debut": debut, "fin": (fin := debut + duree - 1)})
    if not propres:
        return None
    if (len(propres) > GANTT_MAX_PHASES or any(p["duree"] > GANTT_DUREE_MAX for p in propres)
            or total(propres) > GANTT_TOTAL_MAX):
        return None
    return propres


def semaines(phase: dict) -> str:
    """« S3 », « S1 à S2 »."""
    return f"S{phase['debut']}" if phase["debut"] == phase["fin"] else f"S{phase['debut']} à S{phase['fin']}"


def _pas_etiquettes(largeur_semaine: float) -> int:
    for k in (1, 2, 4, 5, 10, 13, 26, 52):
        if k * largeur_semaine >= 15:
            return k
    return 104


def _mois(nombre: int, un_mois: float, taille: float) -> tuple[int, list[tuple[str, ...]]]:
    """(mois par case, les noms de chaque case, le plus long d'abord) : « Mois 3 », « M3 », et « M10-M12 » sur un long chantier, pour que les
    derniers mois se lisent comme les premiers."""
    for par in (1, 2, 3, 6, 12, 24):
        cases = [(m, min(m + par - 1, nombre)) for m in range(1, nombre + 1, par)]
        longs = [f"Mois {debut}" if debut == fin else f"Mois {debut} à {fin}" for debut, fin in cases]
        courts = [f"M{debut}" if debut == fin else f"M{debut}-M{fin}" for debut, fin in cases]
        for rang, noms, air in ((0, longs, 4), (1, courts, 2)):
            if par * un_mois - 1 - air >= max((largeur(nom, taille, True) for nom in noms), default=0):
                return par, [(*(longs[n], courts[n])[rang:], f"M{fin}") for n, (_, fin) in enumerate(cases)]
    return nombre or 1, [(f"M1-M{nombre}",)]


def gantt_svg(phases, th: Theme, *, paysage: bool | None = None, espacees: bool = False) -> tuple[str, str, bool, float] | None:
    """(svg, texte alternatif, paysage, largeur_cm) ou None s'il n'y a rien à montrer. ``paysage`` : à la largeur d'une page couchée, ou
    debout ; None : selon sa durée. ``espacees`` : des semaines de travaux que le calendrier ne fait pas se suivre, sans mois donc."""
    propres = phases_valides(phases)
    if not propres:
        return None
    duree = total(propres)
    paysage = duree > SEUIL_PAYSAGE if paysage is None else paysage
    W = LARGEUR_PAYSAGE if paysage else LARGEUR_PORTRAIT
    col_lib = 200.0 if paysage else 158.0
    x0 = col_lib + 8
    sw_ = (W - x0 - 6) / duree          # largeur d'une semaine
    taille_lib, taille_axe = 8.5, 8.0

    haut_entete = 36.0
    lignes_phase = [couper(p["nom"], taille_lib, col_lib - 6, lignes_max=4) for p in propres]
    hauteurs = [max(20.0, len(lg) * 10 + 8) for lg in lignes_phase]
    y_debut = haut_entete
    y_fin = y_debut + sum(hauteurs)
    corps: list[str] = []

    # En-tête : mois relatifs puis numéros de semaine
    n_mois = math.ceil(duree / SEMAINES_PAR_MOIS) if duree >= 8 and not espacees else 0
    par, noms = _mois(n_mois, SEMAINES_PAR_MOIS * sw_, taille_axe)
    for n, dits in enumerate(noms):
        xa = x0 + n * par * SEMAINES_PAR_MOIS * sw_
        xb = x0 + min((n + 1) * par * SEMAINES_PAR_MOIS, duree) * sw_
        corps.append(r(xa + 0.5, 2, xb - xa - 1, 15, fill=th.accent_pale))
        if nom := next((nom for nom in dits if largeur(nom, taille_axe, True) <= xb - xa - 2), None):        # la dernière case peut être plus étroite
            corps.append(t((xa + xb) / 2, 13.2, nom, taille_axe, True, th.accent_fonce, "middle"))
    k = _pas_etiquettes(sw_)
    for s in range(duree):
        if s % k == 0:
            corps.append(t(x0 + (s + 0.5) * sw_, 29.5, f"S{s + 1}", taille_axe, False, th.discret, "middle"))
    corps.append(ligne(0, haut_entete - 3, W, haut_entete - 3, th.filet, 0.75))

    # Grille hebdomadaire (traits fins) et rangées
    for s in range(duree + 1):
        if s % k == 0 or s == duree:
            corps.append(ligne(x0 + s * sw_, haut_entete - 3, x0 + s * sw_, y_fin, th.filet_clair, 0.5))
    y = y_debut
    for i, (p, lg, h) in enumerate(zip(propres, lignes_phase, hauteurs)):
        if i % 2 == 1:
            corps.append(r(0, y, W, h, fill=th.fond))
        # libellé entier, sur autant de lignes que nécessaire
        yy = y + (h - len(lg) * 10) / 2 + 8
        for ln in lg:
            corps.append(t(2, yy, ln, taille_lib, False, th.encre))
            yy += 10
        xa = x0 + (p["debut"] - 1) * sw_
        wb = p["duree"] * sw_
        corps.append(r(xa + 0.8, y + h / 2 - 6, max(wb - 1.6, 1.0), 12, fill=th.accent, rx=2, extra=' class="gantt-bar"'))
        etiquette = f"{semaines(p)} · {p['duree']} sem."
        lw = largeur(etiquette, taille_axe)
        if xa + wb + 4 + lw <= W - 2:
            corps.append(t(xa + wb + 4, y + h / 2 + 3, etiquette, taille_axe, False, th.encre))
        else:
            corps.append(t(xa - 4, y + h / 2 + 3, etiquette, taille_axe, False, th.encre, "end"))
        y += h
    corps.append(ligne(0, y_fin, W, y_fin, th.filet, 0.75))

    pied = f"Durée totale du planning : {accord(duree, 'semaine', 'semaines')}" + (
        " de travaux, non consécutives. S1 = première semaine de travaux." if espacees else
        f". S1 = première semaine{' ; 1 mois = 4,3 semaines' if n_mois else ''}.")
    corps.append(t(0, y_fin + 14, pied, taille_axe, False, th.discret))
    hauteur = y_fin + 22
    svg = document_svg(W, hauteur, "".join(corps), "Planning prévisionnel des travaux")
    alt = "Planning prévisionnel des travaux, en semaines : " + " ; ".join(
        f"{p['nom']} ({semaines(p)}, {p['duree']} sem.)" for p in propres) + f". Durée totale : {accord(duree, 'semaine', 'semaines')}{' de travaux, non consécutives' if espacees else ''}."
    largeur_cm = 25.7 if paysage else 17.0
    maxi = HAUTEUR_MAX_PAYSAGE if paysage else HAUTEUR_MAX_PORTRAIT
    if hauteur > maxi:      # beaucoup de phases : on réduit pour tenir sur la page
        largeur_cm = round(largeur_cm * maxi / hauteur, 2)
    return svg, alt, paysage, largeur_cm


def construire(phases, th: Theme, *, debout: bool = False, espacees: bool = False) -> Visuel | None:
    res = gantt_svg(phases, th, paysage=False if debout else None, espacees=espacees)
    if not res:
        return None
    svg, alt, paysage, largeur_cm = res
    return Visuel(("partie_c", "delai"), svg, alt, "Planning prévisionnel des travaux",
                  largeur_cm, paysage)
