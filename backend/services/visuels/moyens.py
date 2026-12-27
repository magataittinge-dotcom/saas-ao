"""Moyens humains et matériels : synoptiques SVG, à partir des seules données saisies.

- humains : l'équipe du chantier (`organigramme.personnes_du_chantier`), regroupée par poste, et le
  nombre d'ouvriers dédiés saisi pour ce mémoire (`nb_ouvriers`, chefs d'équipe compris) ;
  le dirigeant n'entre jamais dans l'effectif, mais il figure sur la ligne « Encadrement »
  du synoptique ;
- matériels : les listes du matériel et des véhicules, puis les lignes de leurs descriptions
  libres et de `materiel_specifique` (`services/moyens_declares.py`). Dans un texte libre, la
  quantité (« 2 camions benne ») et le statut (« location », « en propre ») ne sont lus que
  s'ils sont écrits dans la ligne ; sinon rien n'est affiché.
Sans donnée, le générateur renvoie None et le bloc disparaît ; de même quand la section porte déjà
le tableau de ces matériels (`en_tableau`).
"""
from __future__ import annotations

import re

from ..accords import accord
from ..limite_pages import _LETTRES, _MOTS
from ..moyens_declares import cle, nom_de, quantite_de

from .couleurs import Theme
from .modele import Visuel
from .organigramme import DIRECTION, ENCADREMENT, _norme
from .svg import LARGEUR_PORTRAIT, cercle, chemin, document_svg, pastille, r, t
from .svg import ligne as filet
from .texte import couper, largeur, nettoyer, tenir_sur_une_ligne

MAX_MATERIELS = 24
MAX_CARTES_HUMAINS = 12


# ── Lecture des champs libres ────────────────────────────────────────────────

_COUPURE = re.compile(r"[\n;•]|(?<!\d),|,(?!\d)")
# « 2 camions », « 4 × étais », « deux camions » ; « 2 à 3 camions » et « une dizaine d'étais » gardent leurs mots
_QUANTITE = re.compile(rf"^(?:(\d{{1,4}})\s*(?:[x×]\s*|\s+)|({_MOTS}|une?)\s+)(?!(?:à|ou|et)\s|\w+aine\b)([^\d\s].*)$", re.IGNORECASE)
_LOCATION = re.compile(r"\b(location|loue|louee|loues|louees|loueur)\b")
_PROPRE = re.compile(r"\b(en propre|propriete)\b")


def _lus(champ: dict | str | None) -> list[tuple[str, str]]:
    """[(nom, quantité)] d'une ligne de la liste, ou d'un texte libre."""
    if isinstance(champ, dict):
        return [(nettoyer(nom_de(champ)), nettoyer(quantite_de(champ)))]
    lus = []
    for brut in _COUPURE.split(nettoyer(champ or "")):
        ligne = re.sub(r"^[\s\-–—*•·>]+", "", brut).strip().rstrip(".").strip()
        m = _QUANTITE.match(ligne)
        lus.append((m[3].strip(), m[1] or str(_LETTRES.get(m[2].lower().replace(" ", "-"), 1))) if m else (ligne, ""))
    return lus


def _sans_les_deja_dits(nom: str, vus: set[str]) -> str:
    """« Scie à sol et carotteuse » après « Carotteuse » : « Scie à sol »."""
    parts = re.split(r"\s+et\s+", nom)
    return " et ".join(p for p in parts if cle(p) not in vus)


def lignes_materiel(*champs: dict | str | None) -> list[dict]:
    """[{nom, quantite, statut}] de ce que l'entreprise a écrit, sans doublon, sans rien ajouter."""
    vus: set[str] = set()
    items: list[dict] = []
    for ligne, quantite in (lu for champ in champs for lu in _lus(champ)):
        if len(ligne) < 2 or not re.search(r"[A-Za-zÀ-ÿ]", ligne):
            continue
        norme = _norme(ligne)
        statut = "Location" if _LOCATION.search(norme) else "En propre" if _PROPRE.search(norme) else ""
        nom = re.sub(r"\s*\((?:location|en propre)[^)]*\)\s*$", "", ligne, flags=re.IGNORECASE).strip() or ligne
        nom = _sans_les_deja_dits(nom, vus)
        if not nom:
            continue
        vus.add(cle(nom))
        items.append({"nom": nom[0].upper() + nom[1:], "quantite": quantite, "statut": statut})
    return items


def en_tableau(items: list[dict], texte: str) -> bool:
    """Un tableau de ``texte`` nomme déjà la moitié au moins de ces matériels : les dessiner à côté ne ferait que les répéter."""
    dits = set(cle("\n".join(ligne for ligne in texte.split("\n") if ligne.lstrip().startswith("|"))).split())
    nommes = [mots for m in items if (mots := {mot for mot in cle(m["nom"]).split() if len(mot) > 3})]
    return bool(nommes) and 2 * sum(mots <= dits for mots in nommes) >= len(nommes)


# ── Humains ──────────────────────────────────────────────────────────────────

_CHEF_D_EQUIPE = re.compile(r"\bchef(?:fe)?s? d'equipe\b")


def cartes_humaines(personnes: list[dict], nb_ouvriers) -> list[dict]:
    """[{role, nombre, noms}] : l'équipe par poste + ouvriers dédiés saisis."""
    par_poste: dict[str, dict] = {}
    for p in personnes:
        if p["categorie"] == DIRECTION:
            continue
        cle = _norme(p["poste"]) or "?"
        c = par_poste.setdefault(cle, {"role": p["poste"] or "Équipe", "nombre": 0, "noms": []})
        c["nombre"] += 1
        c["noms"].append(p["nom"])
    cartes = list(par_poste.values())
    try:
        n = int(nb_ouvriers or 0)
    except (TypeError, ValueError):
        n = 0
    if 0 < n <= 500:
        chefs = ", chefs d'équipe compris" if any(_CHEF_D_EQUIPE.search(_norme(c["role"])) for c in cartes) else ""
        cartes.append({"role": f"Ouvriers dédiés au chantier{chefs}", "nombre": n, "noms": []})
    return cartes[:MAX_CARTES_HUMAINS]


def encadrement(personnes: list[dict]) -> list[str]:
    """« Nom (poste) » du dirigeant puis de l'encadrement : ligne d'affichage, jamais comptée
    dans l'effectif (les cartes de `cartes_humaines` ne contiennent pas le dirigeant)."""
    rang = [p for cat in (DIRECTION, ENCADREMENT) for p in personnes if p["categorie"] == cat]
    return [f"{p['nom']} ({p['poste']})" if p["poste"] else p["nom"] for p in rang]


_SILHOUETTES = 8                                  # dans la largeur d'une carte ; au-delà, « +N » prend la place de la dernière


def synoptique_humains(cartes: list[dict], th: Theme, encadrement: list[str] | None = None) -> tuple[str, str] | None:
    if not cartes:
        return None
    W = LARGEUR_PORTRAIT
    cols = 4      # grille fixe : une carte seule ne s'étire pas sur 17 cm
    gap = 6.0
    cw = (W - (cols - 1) * gap) / cols
    corps, y = [], 0.0
    ligne_encadrement = ""
    if encadrement:
        ligne_encadrement = "Encadrement : " + ", ".join(encadrement)
        for ln in couper(ligne_encadrement, 8.5, W, False, 3):
            corps.append(t(0, y + 9, ln, 8.5, False, th.texte))
            y += 10.5
        y += 6
    # toutes les cartes d'une rangée ont la même hauteur
    rangs = [cartes[i:i + cols] for i in range(0, len(cartes), cols)]
    for rang in rangs:
        hauteurs = []
        for c in rang:
            roles = couper(c["role"], 8.5, cw - 14, True, 3)
            noms = [couper(n, 8, cw - 14, lignes_max=1)[0] for n in c["noms"][:6]]
            hauteurs.append(34 + 24 + len(roles) * 10.5 + len(noms) * 9.5 + 6)
        h = max(hauteurs)
        for col, c in enumerate(rang):
            x = col * (cw + gap)
            corps.append(r(x, y, cw, h, fill=th.accent_pale, stroke=th.filet_clair, rx=4))
            dessines = c["nombre"] if c["nombre"] <= _SILHOUETTES else _SILHOUETTES - 1
            for j in range(dessines):
                cx = x + 12 + j * 11
                corps.append(cercle(cx, y + 13, 3.3, fill=th.accent, stroke=th.accent, sw=1))
                corps.append(chemin(f"M{cx - 5:.1f},{y + 27:.1f} Q{cx:.1f},{y + 15:.1f} {cx + 5:.1f},{y + 27:.1f} Z",
                                    th.accent, 1, fill=th.accent))
            if c["nombre"] > dessines:
                corps.append(t(x + 7 + dessines * 11, y + 25, f"+{c['nombre'] - dessines}", 8, True, th.accent_fonce))
            corps.append(t(x + 8, y + 54, str(c["nombre"]), 20, True, th.accent_fonce))
            yy = y + 67
            for ln in couper(c["role"], 8.5, cw - 14, True, 3):
                corps.append(t(x + 8, yy, ln, 8.5, True, th.encre))
                yy += 10.5
            for n in c["noms"][:6]:
                corps.append(t(x + 8, yy, tenir_sur_une_ligne(n, 8, cw - 14), 8, False, th.texte))
                yy += 9.5
        y += h + gap
    bas = y - gap + 4
    alt = "Moyens humains : " + " ; ".join(f"{c['nombre']} {c['role']}" for c in cartes) + "."
    if ligne_encadrement:
        alt += " " + ligne_encadrement + "."
    return document_svg(W, bas, "".join(corps), "Moyens humains"), alt


# ── Matériels ────────────────────────────────────────────────────────────────

_NOM_PT, _QUANTITE_PT, _LARGEUR_QUANTITE = 9.5, 10, 64


def synoptique_materiels(items: list[dict], th: Theme) -> tuple[str, str] | None:
    """Une liste sur deux colonnes, la quantité devant le nom. Pas de pictogramme : presque tout ce qu'une entreprise écrit (étais,
    carotteuse, laser…) n'en a pas de reconnaissable, et la même caisse à outils se répétait sur une demi-page."""
    if not items:
        return None
    exces = max(0, len(items) - MAX_MATERIELS)
    items = items[:MAX_MATERIELS]
    entre = 24.0
    lc = (LARGEUR_PORTRAIT - entre) / 2
    taille = {m["quantite"]: next((c for c in (_QUANTITE_PT, 8.5) if largeur(m["quantite"], c, True) <= _LARGEUR_QUANTITE), 7.5) for m in items}
    dite = {q: tenir_sur_une_ligne(q, c, _LARGEUR_QUANTITE, True) for q, c in taille.items()}
    lq = max(largeur(dite[q], c, True) for q, c in taille.items())
    retrait = lq + 10 if lq else 0                       # aucune quantité écrite : les noms partent du bord
    statut = max((largeur(m["statut"], 7.5, True) + 9 + 8 for m in items if m["statut"]), default=0)
    noms = [couper(m["nom"], _NOM_PT, lc - retrait - statut, lignes_max=3) for m in items]
    hauteur = (len(items) + 1) // 2                      # la première colonne se lit jusqu'en bas, puis la seconde
    corps, y = [], 0.0
    for rang in range(hauteur):
        h = 7 + 11.5 * max(len(noms[k]) for k in (rang, rang + hauteur) if k < len(items))
        for col, k in enumerate((rang, rang + hauteur)):
            if k >= len(items):
                continue
            x, m = col * (lc + entre), items[k]
            if m["quantite"]:
                corps.append(t(x + lq, y + 12.5, dite[m["quantite"]], taille[m["quantite"]], True, th.accent_fonce, "end"))
            for n, ligne_ in enumerate(noms[k]):
                corps.append(t(x + retrait, y + 12.5 + n * 11.5, ligne_, _NOM_PT, False, th.encre))
            if m["statut"]:
                propre = m["statut"] == "En propre"
                corps.append(pastille(x + lc - largeur(m["statut"], 7.5, True) - 9, y + 3, m["statut"], th, fond=th.accent_clair if propre else th.fond,
                                      texte=th.accent_fonce if propre else th.discret, taille=7.5)[0])
            corps.append(filet(x, y + h, x + lc, y + h, th.filet_clair, 0.6))
        y += h
    if exces:
        corps.append(t(0, y + 13, f"et {accord(exces, 'autre élément', 'autres éléments')} du profil", 8, False, th.discret))
        y += 15
    alt = "Moyens matériels : " + " ; ".join(
        (f"{m['quantite']} " if m["quantite"] else "") + m["nom"] for m in items) + "."
    return document_svg(LARGEUR_PORTRAIT, y + 2, "".join(corps), "Moyens matériels"), alt


# ── Visuels ─────────────────────────────────────────────────────────────────

def construire_humains(personnes: list[dict], nb_ouvriers, th: Theme) -> Visuel | None:
    res = synoptique_humains(cartes_humaines(personnes, nb_ouvriers), th, encadrement(personnes))
    if not res:
        return None
    svg, alt = res
    return Visuel(("partie_c", "effectifs"), svg, alt, "Moyens humains", 17.0)


def construire_materiels(items: list[dict], th: Theme) -> Visuel | None:
    """``items`` : `lignes_materiel`, le matériel puis les véhicules du profil (`moyens_declares.elements`), puis les précisions de ce mémoire."""
    res = synoptique_materiels(items, th)
    if not res:
        return None
    svg, alt = res
    return Visuel(("partie_c", "materiels"), svg, alt, "Moyens matériels", 17.0)
