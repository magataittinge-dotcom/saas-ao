"""Les pièces que l'analyse a lues, et celles qui ont changé depuis.

L'acheteur modifie souvent son dossier après coup : règlement corrigé, CCTP complété, tableau de prix remplacé. `projects.lectures`
garde ce que la dernière analyse a lu : sous `_commun` les pièces communes à tous les lots (passe 1), puis, sous la clé de chaque lot
analysé, les siennes (passe 2). Une pièce y est décrite par son type, l'empreinte de son texte et son nom.

Une seule comparaison (`ecarts`), deux usages :
- au lancement, la partie commune n'est relue que si l'une de ses pièces a changé (`prevoir`) ; sinon ses exigences resservent ;
- à l'écran, un lot dont les pièces ont changé depuis son analyse le dit, pièce par pièce (`depuis_l_analyse`)."""
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from models.compliance_item import ComplianceItem
from models.project import STATUTS_OUVERTS, TYPE_AE, TYPES_GRILLES_DE_PRIX, ProjectDocument
from services.critical_fields import CLE_DOSSIER, cle_lot
from services.document_tagger import est_commune, get_documents_for_lot
from services.dpgf_ouvrages import est_tableur
from services.pieces_recues import pieces_recues

COMMUN = "_commun"                                    # aussi la portée de ses exigences (compliance_items.lot)
TYPES_PASSE_1 = frozenset({"rc", "ccap", TYPE_AE})
TYPES_PASSE_2 = frozenset({"cctp"})
CHANGEMENTS = ("version", "ajout", "type", "retrait")


def pour_tous_les_lots(piece) -> bool:
    """Passe 1 : le règlement, le CCAP et l'acte d'engagement, sauf celui d'un seul lot."""
    return piece.type in TYPES_PASSE_1 and (piece.type != TYPE_AE or est_commune(piece.related_lots))


def pour_un_lot(piece) -> bool:
    """Passe 2 : les CCTP, communs compris, et l'acte d'engagement d'un seul lot."""
    return piece.type in TYPES_PASSE_2 or (piece.type == TYPE_AE and not est_commune(piece.related_lots))


def _lue(piece) -> bool:
    """D'un tableur, seule la liste des ouvrages d'un tableau de prix est lue (services/dpgf_ouvrages.py)."""
    if est_tableur(piece.file_name):
        return piece.type in TYPES_GRILLES_DE_PRIX
    return pour_tous_les_lots(piece) or pour_un_lot(piece)


def photo(project, pieces: Iterable, lots: Iterable[str]) -> dict[str, list]:
    """Ce que l'analyse de ces lots lit de ces pièces : {"_commun": [[type, empreinte, nom], …], "lot1": […]}."""
    lues = [p for p in pieces if p.empreinte_texte and _lue(p)]
    lots_du_rc = [lot.get("id") for lot in project.lots_detectes or []]

    def decrire(retenues) -> list:
        return sorted([p.type, p.empreinte_texte, p.file_name] for p in retenues)

    return {COMMUN: decrire(p for p in lues if pour_tous_les_lots(p)),
            **{cle_lot(lot): decrire(p for p in get_documents_for_lot(lues, lot, lots_du_rc) if not pour_tous_les_lots(p))
               for lot in lots}}


def ecarts(lues: Iterable, presentes: Iterable) -> list[dict]:
    """Ce qui a changé : [{"nom": "RC.pdf", "quoi": "version"}]. « version » : un autre texte sous le même nom ; « type » : le même texte
    sous un autre type ; « ajout », « retrait ». Le même texte sous un autre nom n'est pas un changement."""
    parties = {(type_, empreinte): nom for type_, empreinte, nom in lues}
    venues = {(type_, empreinte): nom for type_, empreinte, nom in presentes}
    for cle in parties.keys() & venues.keys():
        del parties[cle], venues[cle]

    changees = []
    for quoi, commun in (("type", lambda cle, _nom: cle[1]), ("version", lambda _cle, nom: nom)):
        anciennes = {commun(cle, nom): cle for cle, nom in parties.items()}
        for cle, nom in list(venues.items()):
            ancienne = anciennes.pop(commun(cle, nom), None)
            if ancienne is not None:
                changees.append((quoi, nom))
                del parties[ancienne], venues[cle]
    changees += [("ajout", nom) for nom in venues.values()] + [("retrait", nom) for nom in parties.values()]
    return [{"nom": nom, "quoi": quoi} for quoi, nom in sorted(changees, key=lambda c: (CHANGEMENTS.index(c[0]), c[1].lower()))]


@dataclass(frozen=True)
class Lecture:
    """Ce qu'un lancement lit : la photo de ses pièces, et si la partie commune en fait partie."""
    pieces: dict[str, list]
    relire_commun: bool


def prevoir(db: Session, project, pieces: list, lots: list[str]) -> Lecture:
    """Les pièces communes ne se relisent que si l'une a changé, ou s'il ne reste aucune exigence de leur dernière lecture."""
    prises = photo(project, pieces, lots)
    lue = (project.lectures or {}).get(COMMUN)
    rangee = db.query(ComplianceItem.id).filter(ComplianceItem.project_id == project.id, ComplianceItem.lot == COMMUN).first()
    return Lecture(prises, relire_commun=rangee is None or lue is None or bool(ecarts(lue, prises[COMMUN])))


def depuis_l_analyse(db: Session, project) -> tuple[bool, dict[str, list[dict]]]:
    """(une pièce que l'analyse lirait est encore à lire, {lot analysé: ce qui a changé depuis son analyse}). Un lot à jour n'y est pas.
    Rien pour un appel d'offres clos, ou analysé avant que ses pièces soient notées. Aucun texte n'est relu."""
    lectures = project.lectures or {}
    lots = [cle for cle in lectures if cle != COMMUN]
    if not lots or project.status not in STATUTS_OUVERTS:
        return False, {}
    pieces = [p for p in pieces_recues(
        db, project.id, ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots, ProjectDocument.empreinte_texte,
        ProjectDocument.extraction_warning, ProjectDocument.extracted_text.is_distinct_from("").label("a_du_texte")) if _lue(p)]
    # Texte NULL ou provisoire : pas encore lue ; un avertissement : sa lecture est finie, elle n'a rien donné.
    if any(p.a_du_texte and not p.empreinte_texte and not p.extraction_warning for p in pieces):
        return True, {}
    if not pieces:
        return False, {}            # plus rien à analyser : l'écran Dépôt demande le dossier
    ids = {cle: "all" if cle == CLE_DOSSIER else cle for cle in lots}
    presentes = photo(project, pieces, ids.values())
    changes = {ids[cle]: ecarts([*lectures.get(COMMUN, []), *lectures[cle]], [*presentes[COMMUN], *presentes[cle]]) for cle in lots}
    return False, {lot: pieces_changees for lot, pieces_changees in changes.items() if pieces_changees}
