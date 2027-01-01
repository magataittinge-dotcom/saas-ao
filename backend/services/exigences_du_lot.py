"""Les exigences qui ne visent que certains lots.

Le règlement et le CCAP se lisent une seule fois, pour tous les lots : ce qu'ils demandent est rangé avec les exigences communes, même
« Lot 3 : justifier de la qualification Qualibat 3211 ». Le lot 2 n'a rien à en faire, ni à l'écran, ni dans sa liste de pièces, ni dans
son mémoire. Rien n'est effacé : le lot 3, ouvert plus tard, la retrouve sans nouvelle lecture. Pur : ni base, ni IA."""
import re
from collections.abc import Callable, Iterable
from typing import Optional

from services.ai.dtu_autorises import lot_cible, rattache_article
from services.document_tagger import rattache_au_lot
from services.lots_cites import en_tete, lots_cites
from services.rc_article import sans_articles

# « lot 1 : Maçonnerie / Gros œuvre », « Lot 1 (Maçonnerie) » : le nom écrit après le numéro.
_LOT = re.compile(r"\blots?\b", re.IGNORECASE)
_ENTRE_LOTS = re.compile(r"\s*(?:;|\n|,(?=\s*lots?\b))\s*", re.IGNORECASE)
_NOM_DU_LOT = re.compile(r"\blots? ?(?:n ?[°o]? ?)?\d{1,2}[a-z]? ?[:(–—-] ?(?P<nom>[^.;:()\n]{3,80})", re.IGNORECASE)


def part_du_lot(valeur: str, lot: Optional[str], lots_detectes: Optional[Iterable]) -> str:
    """« lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines » → « 8 à 12 semaines » quand on répond au lot 1. Un fait qui ne se partage pas entre
    lots, ou dont aucune part n'est pour celui-ci, reste entier."""
    vaut = du_lot(lot, lots_detectes)
    parts = [p.strip(" .") for p in _ENTRE_LOTS.split(valeur)]
    siennes = [p for p in parts if p and vaut(p)]
    if not siennes:
        return valeur
    return siennes[0].split(":", 1)[1].strip() if len(siennes) == 1 and en_tete(siennes[0]) and ":" in siennes[0] else " ; ".join(siennes)


def la_plus_large(valeurs: list[str]) -> str:
    """La première, sauf quand elle ne dit un fait que pour certains lots (« lot 2 : livraison le 21 mai ; lot 3 : le 4 juin ») et qu'une autre
    le dit pour ceux-là et d'autres encore : un règlement ne redonne parfois que le délai des lots de fourniture, le CCAP les donne tous."""
    def lots(valeur: str) -> tuple[bool, set[str]]:
        tetes = [en_tete(p) for p in _ENTRE_LOTS.split(valeur) if p.strip(" .")]
        return all(tetes), {lot for tete in tetes if tete and not tete.sauf for lot in tete.lots}
    partagee, siens = lots(valeurs[0])
    return next((v for v in valeurs[1:] if partagee and siens and lots(v)[1] > siens), valeurs[0])


# « Prix (lots 3, 5 et 7) », « Valeur technique – lot 4 » : une grille par groupe de lots, dite après le nom du critère.
_POUR_CES_LOTS = re.compile(r"\s*(?:\(|\[|[–—-](?=\s)|:)\s*(?P<lots>(?:pour |tous )?(?:les? )?(?:lots?\b|(?:sauf|hors) )[^()\[\]]*)[)\]]?\s*$", re.IGNORECASE)

# « Lot 2 – Qualité esthétique » : la même chose, dite avant.
_DE_CES_LOTS = re.compile(r"\s*(?P<lots>lots?\b[^:–—]{1,40}?)\s*[–—-]\s+(?P<nom>[^:]*[^\W\d_][^:]*)", re.IGNORECASE)


def criteres_du_lot(criteres: Optional[list], lot: Optional[str], lots_detectes: Optional[Iterable]) -> Optional[list]:
    """Les critères de notation sans ceux d'un autre lot : « Lot 1 uniquement : DPGF, 5 % » ne note pas le lot 8, « Prix (lots 3, 5 et 7) » non
    plus ; pour le lot 5, c'est « Prix » ; « Lot 2 – Logistique » est au lot 2, où il s'appelle « Logistique »."""
    if not isinstance(criteres, list):
        return criteres
    vaut = du_lot(lot, lots_detectes)

    def du_sien(notes: list) -> list:
        gardees = []
        for c in notes:
            nom = c.get("nom") if isinstance(c, dict) else None
            apres = _POUR_CES_LOTS.search(nom) if lot and lot != "all" and isinstance(nom, str) else None
            visee = apres and nom[:apres.start()].strip() and f"{apres['lots'].strip()} : {nom[:apres.start()]}"
            avant = _DE_CES_LOTS.fullmatch(nom) if not visee and lot and lot != "all" and isinstance(nom, str) else None
            if avant:
                visee = f"{avant['lots']} : {avant['nom']}"
            if isinstance(nom, str) and not vaut(visee or nom):
                continue
            if visee and en_tete(visee):
                c = {**c, "nom": (avant["nom"] if avant else nom[:apres.start()]).strip()}
            gardees.append({**c, "sous_criteres": du_sien(c["sous_criteres"])} if isinstance(c, dict) and isinstance(c.get("sous_criteres"), list) else c)
        return gardees
    return du_sien(criteres)


def criteres_du_projet(project) -> Optional[list]:
    """Ceux qui notent le lot ouvert."""
    return criteres_du_lot(project.criteres_jugement, project.selected_lot, project.lots_detectes)


def question_du_lot(lot: Optional[str], lots_detectes: Optional[Iterable]) -> Callable[[str], bool]:
    """Une question à l'acheteur qui ne nomme qu'un autre lot (« pour le lot 8, les deux qualifications… ») ne regarde pas celui-ci. Celle
    qui en nomme plusieurs séparément (« au lot 1 ou au lot 2 ? ») cherche une limite de prestations : elle reste."""
    cible = lot_cible(lot, None, lots_detectes) if lot and lot != "all" else None
    lots_du_rc = [l.get("id") for l in lots_detectes or [] if isinstance(l, dict)]

    def regarde(question: str) -> bool:
        cites = lots_cites(question) if cible is not None and len(_LOT.findall(question)) == 1 else []
        return not cites or any(rattache_au_lot(cite, cible.numero, lots_du_rc) for cite in cites)

    return regarde


def texte_du_lot(texte: str, lot: Optional[str], lots_detectes: Optional[Iterable]) -> str:
    """Une pièce commune sans les articles que leur titre adresse à d'autres lots (« 7.3 Mémoire spécifique au lot 01 : Gros œuvre »)."""
    if _LOT.search(texte) is None:
        return texte
    regarde = question_du_lot(lot, lots_detectes)
    return sans_articles(texte, lambda titre: not regarde(titre))


def du_lot(lot: Optional[str], lots_detectes: Optional[Iterable]) -> Callable[[Optional[str], Optional[str]], bool]:
    """Ce que dit une exigence commune (son texte, son passage du dossier) vaut-il pour ce lot (« lot2 ») ? Dans le doute, oui ; et
    toujours pour le dossier entier (aucun lot, « all »)."""
    cible = lot_cible(lot, None, lots_detectes) if lot and lot != "all" else None
    lots_du_rc = [l.get("id") for l in lots_detectes or [] if isinstance(l, dict)]

    def vaut(texte: Optional[str], extrait: Optional[str] = None) -> bool:
        tete = en_tete(texte)
        if cible is None or tete is None:
            return True
        if any(rattache_au_lot(cite, cible.numero, lots_du_rc) for cite in tete.lots):
            return not tete.sauf
        # « lot 1 : Maçonnerie / Gros œuvre » dans un dossier où c'est le lot 2 : l'acheteur s'est trompé de numéro, pas de métier.
        return tete.sauf or any(rattache_article(nomme["nom"], cible) for dit in (texte, extrait) for nomme in _NOM_DU_LOT.finditer(dit or ""))

    return vaut
