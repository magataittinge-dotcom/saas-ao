"""Schéma de méthodologie : les étapes sont les sous-titres du texte de la méthodologie.

Aucun appel IA et aucune étape inventée : seuls les intertitres du texte deviennent des cartes, dans son ordre. Ceux qui se disent des étapes
(« Étape 2 : … ») suffisent ; sinon ceux d'un seul rang (titres Markdown, puis lignes en gras, puis « 3. … ») : un titre et ses sous-titres côte
à côte disaient deux fois la même étape. « Notre lecture de l'opération » ou « Points d'arrêt » n'en est pas une ; un rang qui en compte trop
range des sujets, pas un déroulement ; un rang d'ouvrages (« Eaux pluviales », « Gaz médicaux », « Porte du sas ») non plus : des flèches entre eux
diraient un ordre que le texte ne dit pas. Moins de trois ou plus de douze étapes : pas de schéma (le texte seul vaut mieux).
"""
from __future__ import annotations

import re
from itertools import pairwise

from .couleurs import Theme
from .modele import Visuel
from .svg import LARGEUR_PORTRAIT, cercle, chemin, document_svg, ligne, r, t
from .texte import couper, nettoyer

MIN_ETAPES, MAX_ETAPES = 3, 12

_TITRE_MD = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_GRAS = re.compile(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)\s*[:：]?\s*$")
_NUMEROTE = re.compile(r"^\s*(?:(?:étape|phase)\s+)?(\d{1,2})\s*[.):–—-]\s*(?:[:–—-]\s*)?(\S.*)$", re.IGNORECASE)
_SE_DIT_ETAPE = re.compile(r"^[\s#*_]*(?:étape|phase)\s+\d{1,2}\b", re.IGNORECASE)
_SUJET = re.compile(
    r"^(?:(?:notre|nos|les?|la|un|deux|trois|quatre|cinq)\s|l['’])?(?:lecture|compréhension|analyse|enjeux?|contexte|contraintes?|présentation|principes?"
    r"|objectifs?|organisation|moyens|matériels?|matériaux|normes?|références?|(?:auto)?-?contrôles?|points? (?:d['’]arrêt|singuliers?|de vigilance|d['’]attention)"
    r"|synthèse|qualité|sécurité|déchets|environnement|nuisances|hygiène|interfaces?|coordination|coactivité|engagements?|garanties?|délais?|planning"
    r"|calendrier|effectifs?|conclusion|gestion|remarques?|observations?|conditions?|dosages?|formulations?|caractéristiques|exigences|critères?)\b", re.IGNORECASE)
# Ce que l'acheteur y gagne, ou « Ce que nos chantiers apportent », à la fin de la partie : ni une étape, ni un sujet de plus.
_GAIN = re.compile(r"^(?:ce\s+qu(?:e|i)\s|ce\s+qu['’]|(?:(?:les?|la|nos|notre|votre|vos)\s|l['’])?(?:bénéfices?|avantages?|intérêts?|gains?|atouts?|résultats?|bilan)\b)", re.IGNORECASE)
# Ce qu'on fait (« Dépose », « Terrassements », « Mise en service ») ou quand (« Eaux pluviales (S3) »), pas ce sur quoi on travaille.
_GESTE = re.compile(
    r"^(?:(?:les?|la|une?|travaux)\s|l['’])?(?!(?:équipe|bâti|chemine|loge)ments?\b|(?:ouvr|éclair|gar|ét|vitr|carrel|bard|câbl)ages?\b|canalisations?\b)"
    r"(?:\w{2,}(?:[ts]ions?|ages?|ments?)|(?:dé|re)?poses?|dépose-?repose|mises?|repli|remises?|essais?|découpes?|relevés?|fouilles?|tranchées?|coupes?"
    r"|remblais?|déblais?|reprises?|études?|visites?|réceptions?|fermetures?|ouvertures?|livraisons?|peintures?|reconnaissances?|préparatoires?|préalables?"
    r"|remplacements?|transports?|tests?)\b|\(\s*(?:S|semaines?)\s?\d", re.IGNORECASE)
_EN_GRAS, _NUMEROTEE = 7, 8            # après les six rangs de titres Markdown


def _propre(titre: str) -> str:
    titre = re.sub(r"[*_`]+", "", titre)
    titre = re.sub(r"^\s*(?:(?:étape|phase)\s+)?\d{1,2}\s*[.):–—-]+\s*", "", titre, flags=re.IGNORECASE)
    return " ".join(titre.strip(" :：.\t").split())


def etapes_depuis_texte(texte: str) -> list[str]:
    """Intertitres du texte, dans l'ordre ; vide si le nombre d'étapes n'est pas exploitable."""
    return list(etapes_numerotees(texte).values())


def etapes_numerotees(texte: str) -> dict[int, str]:
    """Les mêmes, sous le numéro que le texte leur donne (un sujet passé entre deux laisse son numéro libre), à défaut sous leur place."""
    rangs: dict[int, dict[str, int]] = {}
    dites: dict[str, int] = {}
    for brut in nettoyer(texte or "").split("\n"):
        ligne_ = brut.rstrip()
        if not ligne_.strip() or "[" in ligne_ or "|" in ligne_:
            continue
        if (m := _TITRE_MD.match(ligne_)):
            rang, titre = len(m.group(1)), m.group(2)
        elif (m := _GRAS.match(ligne_)):
            rang, titre = _EN_GRAS, m.group(1)
        elif (m := _NUMEROTE.match(ligne_)) and len(ligne_) <= 90 and not ligne_.rstrip().endswith((".", ";", ",")):
            rang, titre = _NUMEROTEE, m.group(2)
        else:
            continue
        numero = _NUMEROTE.match(re.sub(r"^[\s#*_]+", "", ligne_))
        titre = _propre(titre)
        if 3 <= len(titre) <= 100 and not _GAIN.match(titre):
            for liste in (rangs.setdefault(rang, {}), *([dites] if _SE_DIT_ETAPE.match(ligne_) else [])):
                if titre.lower() not in {t_.lower() for t_ in liste}:
                    liste[titre] = int(numero.group(1)) if numero else 0
    etapes = dites if len(dites) >= MIN_ETAPES else _d_un_rang(rangs)
    if not MIN_ETAPES <= len(etapes) <= MAX_ETAPES:
        return {}
    numeros = list(etapes.values())
    return dict(zip(numeros if 0 < numeros[0] and all(a < b for a, b in pairwise(numeros)) else range(1, len(etapes) + 1), etapes))


def _d_un_rang(rangs: dict[int, dict[str, int]]) -> dict[str, int]:
    """Les étapes du premier rang qui en a assez ; aucune s'il range surtout des sujets ou des ouvrages. Là où le texte les numérote, un titre
    sans numéro (« Formules indicatives », au-dessus d'un tableau) n'en est pas une."""
    for rang in sorted(rangs):
        numerotes = {titre: n for titre, n in rangs[rang].items() if n}
        titres = numerotes if len(numerotes) >= MIN_ETAPES else rangs[rang]
        etapes = {titre: n for titre, n in titres.items() if not _SUJET.match(titre)}
        if len(etapes) >= MIN_ETAPES:
            gestes = sum(bool(_GESTE.search(titre)) for titre in etapes)
            return etapes if 2 * (len(titres) - len(etapes)) <= len(etapes) <= 2 * gestes else {}
    return {}


def schema_svg(numerotees: dict[int, str], th: Theme) -> tuple[str, str] | None:
    if not numerotees:
        return None
    numeros, etapes = list(numerotees), list(numerotees.values())
    W = LARGEUR_PORTRAIT
    cols = 3 if len(etapes) > 4 else min(len(etapes), 4)
    gap, saut = 18.0, 30.0
    cw = (W - 4 - (cols - 1) * gap) / cols
    corps: list[str] = []
    rangs = [etapes[i:i + cols] for i in range(0, len(etapes), cols)]
    y = 6.0
    centres: list[tuple[float, float, float, float]] = []
    for rang in rangs:
        lignes = [couper(e, 9.5, cw - 38, True, 4) for e in rang]
        h = max(44.0, max(len(lg) for lg in lignes) * 11.5 + 18)
        for c, lg in enumerate(lignes):
            x = 2 + c * (cw + gap)
            corps.append(r(x, y, cw, h, fill="#FFFFFF", stroke=th.filet, rx=5))
            corps.append(r(x, y, cw, 4, fill=th.accent))
            n = numeros[len(centres)]
            corps.append(cercle(x + 16, y + 20, 9.5, fill=th.accent))
            corps.append(t(x + 16, y + 23.4, str(n), 10, True, "#FFFFFF", "middle"))
            yy = y + 21
            for ligne_ in lg:
                corps.append(t(x + 32, yy, ligne_, 9.5, True, th.encre))
                yy += 11.5
            centres.append((x, y, cw, h))
        y += h + saut
    # Flèches : dans une rangée vers la droite ; retour à la ligne : coude sous la rangée
    def pointe(x, y_, sens):
        if sens == "droite":
            return chemin(f"M{x - 6:.1f},{y_ - 3.5:.1f} L{x:.1f},{y_:.1f} L{x - 6:.1f},{y_ + 3.5:.1f} Z", "none", 0, fill=th.accent)
        return chemin(f"M{x - 3.5:.1f},{y_ - 6:.1f} L{x:.1f},{y_:.1f} L{x + 3.5:.1f},{y_ - 6:.1f} Z", "none", 0, fill=th.accent)
    for (x, y0, w, h), (x2, y2, _, _) in zip(centres, centres[1:]):
        if y2 == y0:
            corps.append(ligne(x + w + 1, y0 + h / 2, x2 - 3, y0 + h / 2, th.accent, 1.4))
            corps.append(pointe(x2 - 1, y0 + h / 2, "droite"))
        else:
            ym = y0 + h + saut / 2
            corps.append(chemin(f"M{x + w / 2:.1f},{y0 + h + 1:.1f} V{ym:.1f} H{x2 + w / 2:.1f} V{y2 - 3:.1f}", th.accent, 1.4))
            corps.append(pointe(x2 + w / 2, y2 - 1, "bas"))
    bas = y - saut + 4
    corps.append(t(0, bas + 8, "Étapes : intertitres de la méthodologie rédigée ci-dessus.", 8, False, th.discret))
    svg = document_svg(W, bas + 14, "".join(corps), "Schéma de la méthodologie")
    alt = "Schéma de la méthodologie en " + str(len(etapes)) + " étapes : " + " ; ".join(
        f"{n}. {e}" for n, e in numerotees.items()) + "."
    return svg, alt


def construire(texte_methodologie: str, th: Theme) -> Visuel | None:
    res = schema_svg(etapes_numerotees(texte_methodologie), th)
    if not res:
        return None
    svg, alt = res
    return Visuel(("partie_c", "methodologie"), svg, alt, "Schéma de la méthodologie", 17.0)
