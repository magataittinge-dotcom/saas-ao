"""Les pièces que l'analyse a lues, et celles qui ont changé depuis.

L'acheteur modifie souvent son dossier après coup : règlement corrigé, CCTP complété, additif. `projects.lectures` garde ce que la
dernière analyse a lu : sous `_commun` les pièces de la passe 1, pour tous les lots, puis, sous la clé de chaque lot analysé, celles de
sa passe 2. Une pièce y est décrite par son type, l'empreinte de son texte et son nom.

- Au lancement (`prevoir`), la passe 1 n'est relue que si l'une de ses pièces a changé ; et quand seuls des additifs se sont ajoutés, eux
  seuls sont lus : ce qui est déjà extrait du dossier, et ce que le client en a confirmé, reste.
- À l'écran (`depuis_l_analyse`), un lot dont les pièces ont changé depuis son analyse le dit, pièce par pièce."""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import and_, case, or_
from sqlalchemy.orm import Session

from models.compliance_item import ComplianceItem
from models.project import (
    PIECES_REUNIES, STATUTS_OUVERTS, TEXTE_PROVISOIRE, TYPE_ADDITIF, TYPE_AE, TYPE_CCP, TYPES_GRILLES_DE_PRIX, ProjectDocument,
)
from services.additifs import dans_l_ordre
from services.critical_fields import CLE_DOSSIER, cle_lot
from services.document_tagger import d_autres_lots, d_un_seul_lot, est_commune, get_documents_for_lot, ids_des_lots
from services.dpgf_ouvrages import EXTENSIONS_TABLEUR, est_tableur, porte_des_prix
from services.pieces_recues import pieces_recues

COMMUN = "_commun"                                    # aussi la portée de ses exigences (compliance_items.lot)
TYPES_PASSE_1 = frozenset({"rc", "ccap", TYPE_AE, TYPE_ADDITIF, *PIECES_REUNIES})
TYPES_PASSE_2 = frozenset({"cctp", TYPE_ADDITIF, *PIECES_REUNIES})
CHANGEMENTS = ("version", "type", "ajout", "retrait")
_CAHIERS = TYPES_PASSE_2 - {TYPE_ADDITIF}             # les textes qui décrivent les ouvrages


def _tableau_de_prix(piece) -> bool:
    """Un additif peut en être un, corrigé par l'acheteur. L'IA n'en reçoit que la liste des ouvrages (services/dpgf_ouvrages.py)."""
    return est_tableur(piece.file_name) and (
        piece.type in TYPES_GRILLES_DE_PRIX or (piece.type == TYPE_ADDITIF and porte_des_prix(piece.extracted_text or "")))


def envoyable(piece) -> bool:
    """Texte brut qui peut partir à l'IA : ni pièce remplie par l'entreprise, ni tableur (sauf les questions et les réponses d'un
    additif, et un tableau de surfaces sans aucun prix, auquel le CCTP renvoie), ni texte provisoire."""
    texte = piece.extracted_text or ""
    if not texte or getattr(piece, "is_user_completed", False) or texte.startswith(TEXTE_PROVISOIRE):
        return False
    return (not est_tableur(piece.file_name) or (piece.type == TYPE_ADDITIF and not _tableau_de_prix(piece))
            or (piece.type == "notice" and "€" not in texte and not porte_des_prix(texte)))


def pour_tous_les_lots(piece) -> bool:
    """Passe 1 : le règlement, le CCAP, les additifs (même celui d'un lot peut reporter la remise), l'acte d'engagement et le CCP, sauf
    ceux d'un seul lot."""
    return piece.type in TYPES_PASSE_1 and (
        piece.type not in (TYPE_AE, TYPE_CCP) or not d_un_seul_lot(piece.related_lots)) and not _tableau_de_prix(piece)


def pour_un_lot(piece) -> bool:
    """Passe 2 : les CCTP, les CCP, les fichiers qui les réunissent au règlement et les additifs, communs compris, et l'acte d'engagement
    d'un seul lot."""
    return piece.type in TYPES_PASSE_2 or (piece.type == TYPE_AE and d_un_seul_lot(piece.related_lots))


def ouvrages_decrits(du_lot: Iterable, pieces: Iterable) -> bool:
    """Un texte décrit-il les ouvrages de ce lot : son CCTP, ou le cahier commun d'un dossier qui n'en a pas par lot ? L'analyse se passe
    alors de son tableau de prix, dont chaque ligne ferait une exigence de plus (« Semelles filantes : 63 ml »), déjà dite par le cahier.
    Celui d'un additif, qui change le dossier, se lit toujours ; et la rédaction reçoit toujours la liste des ouvrages. `du_lot`, `pieces` : celles du lot et du dossier, lisibles."""
    cahiers, propres = ([est_commune(p.related_lots) for p in lisibles if p.type in _CAHIERS] for lisibles in (pieces, du_lot))
    return not all(propres) or (bool(propres) and all(cahiers))


def _lue(piece) -> bool:
    """D'un tableur, seuls sont lus un tableau de prix (la liste de ses ouvrages) et un additif (des questions et leurs réponses)."""
    if est_tableur(piece.file_name):
        return piece.type in TYPES_GRILLES_DE_PRIX or piece.type == TYPE_ADDITIF
    return pour_tous_les_lots(piece) or pour_un_lot(piece)


def ccap_d_autres_lots(project, pieces: Iterable, lots: Iterable[str]) -> frozenset:
    """Les CCAP que l'acheteur a écrits pour d'autres lots que ceux-ci et ceux déjà analysés (« Contrat Lot 4.doc ») : la passe 1 s'en passe."""
    ccaps = [p for p in pieces if p.type == "ccap" and not est_commune(p.related_lots)]
    if not ccaps:
        return frozenset()
    suivis = {*lots, *("all" if cle == CLE_DOSSIER else cle for cle in project.lectures or {} if cle != COMMUN)}
    return frozenset(p.id for p in d_autres_lots(ccaps, suivis, ids_des_lots(project)))


def _portees(project, pieces: Iterable, lots: Iterable[str]) -> dict[str, list]:
    """Les pièces que lit chaque passe de l'analyse de ces lots : {"_commun": […], "lot1": […]}."""
    lots = list(lots)
    ecartees = ccap_d_autres_lots(project, pieces := list(pieces), lots)
    lues = [p for p in pieces if p.empreinte_texte and _lue(p)]
    lots_du_rc = ids_des_lots(project)
    du_lot = {cle_lot(lot): get_documents_for_lot(lues, lot, lots_du_rc) for lot in lots}
    return {COMMUN: [p for p in lues if pour_tous_les_lots(p) and p.id not in ecartees],
            **{cle: [p for p in retenues if pour_un_lot(p) or not (pour_tous_les_lots(p) or ouvrages_decrits(retenues, lues))]
               for cle, retenues in du_lot.items()}}


def _type_lu(piece, portee: str) -> str:
    """Une pièce des deux passes, lue en passe 1, ne l'est pas encore pour chaque lot : sous la clé d'un lot, son type porte un autre nom."""
    return f"{piece.type}_du_lot" if piece.type in TYPES_PASSE_1 & TYPES_PASSE_2 and portee != COMMUN else piece.type


def photo(project, pieces: Iterable, lots: Iterable[str]) -> dict[str, list]:
    """Ce que l'analyse de ces lots lit de ces pièces : {"_commun": [[type, empreinte, nom], …], "lot1": […]}."""
    return {portee: sorted([_type_lu(p, portee), p.empreinte_texte, p.file_name] for p in retenues)
            for portee, retenues in _portees(project, pieces, lots).items()}


def ecarts(lues: Iterable, presentes: Iterable) -> list[dict]:
    """Ce qui a changé : [{"nom": "RC.pdf", "quoi": "version"}]. « version » : un autre texte sous le même nom ; « type » : le même texte
    sous un autre type ; « ajout », « retrait ». Le même texte sous un autre nom n'est pas un changement. Un nom ne se dit qu'une fois."""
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
    dites = {nom: quoi for quoi, nom in sorted(changees, key=lambda c: CHANGEMENTS.index(c[0]), reverse=True)}
    return [{"nom": nom, "quoi": quoi} for nom, quoi in sorted(dites.items(), key=lambda c: (CHANGEMENTS.index(c[1]), c[0].lower()))]


@dataclass(frozen=True)
class Lecture:
    """Ce qu'un lancement lit : la photo de ses pièces et, pour `_commun` puis chaque lot, les seules à lire (leurs identifiants).
    None : toutes. Aucune : ce qui en est extrait ressert tel quel."""
    pieces: dict[str, list]
    seules: dict[str, Optional[frozenset]]
    ecartees: frozenset = frozenset()           # les CCAP d'autres lots

    @property
    def relire_commun(self) -> bool:
        return self.seules[COMMUN] != frozenset()


def _additifs_en_plus(lues: list, portee: str, presentes: list) -> Optional[frozenset]:
    """Les additifs venus s'ajouter aux pièces lues, après ceux déjà lus ; None si autre chose a changé."""
    connues = {(type_, empreinte) for type_, empreinte, _nom in lues}
    pieces = {(_type_lu(p, portee), p.empreinte_texte): p for p in presentes}
    nouvelles = {p.id for cle, p in pieces.items() if cle not in connues}
    derniers = {p.id for p in dans_l_ordre(filter(envoyable, pieces.values()))[-len(nouvelles):]} if nouvelles else set()
    return frozenset(nouvelles) if connues <= pieces.keys() and nouvelles == derniers else None


def prevoir(db: Session, project, pieces: list, lots: list[str]) -> Lecture:
    """Ce qui n'a pas changé ne se relit pas, tant qu'il en reste des exigences. Un lot, lui, se relit en entier si rien n'est venu
    s'ajouter nulle part (le client redemande son analyse), ou si la passe 1 l'est (ses exigences en étaient écartées)."""
    lectures, portees = project.lectures or {}, _portees(project, pieces, lots)
    rangees = {lot for lot, in db.query(ComplianceItem.lot).filter(ComplianceItem.project_id == project.id).distinct()}

    def en_plus(portee: str, rangee: str) -> Optional[frozenset]:
        return _additifs_en_plus(lectures[portee], portee, portees[portee]) if portee in lectures and rangee in rangees else None

    seules = {COMMUN: en_plus(COMMUN, COMMUN)}
    for lot in lots:
        du_lot = en_plus(cle_lot(lot), lot) if seules[COMMUN] is not None else None
        seules[cle_lot(lot)] = du_lot if du_lot or seules[COMMUN] else None
    return Lecture(photo(project, pieces, lots), seules, ccap_d_autres_lots(project, pieces, lots))


def depuis_l_analyse(db: Session, project) -> tuple[bool, dict[str, list[dict]]]:
    """(une pièce que l'analyse lirait est encore à lire, {lot analysé: ce qui a changé depuis son analyse}). Un lot à jour n'y est pas.
    Rien pour un appel d'offres clos, ou analysé avant que ses pièces soient notées. Seul est relu le texte d'un additif en tableur :
    il dit si c'est un tableau de prix."""
    lectures = project.lectures or {}
    lots = [cle for cle in lectures if cle != COMMUN]
    if not lots or project.status not in STATUTS_OUVERTS:
        return False, {}
    additif_en_tableur = and_(ProjectDocument.type == TYPE_ADDITIF, or_(*(ProjectDocument.file_name.ilike(f"%{fin}") for fin in EXTENSIONS_TABLEUR)))
    pieces = [p for p in pieces_recues(
        db, project.id, ProjectDocument.id, ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots, ProjectDocument.empreinte_texte,
        ProjectDocument.extraction_warning, ProjectDocument.extracted_text.is_distinct_from("").label("a_du_texte"),
        case((additif_en_tableur, ProjectDocument.extracted_text)).label("extracted_text")) if _lue(p)]
    # Texte NULL ou provisoire : pas encore lue ; un avertissement : sa lecture est finie, elle n'a rien donné.
    if any(p.a_du_texte and not p.empreinte_texte and not p.extraction_warning for p in pieces):
        return True, {}
    if not pieces:
        return False, {}            # plus rien à analyser : l'écran Dépôt demande le dossier
    ids = {cle: "all" if cle == CLE_DOSSIER else cle for cle in lots}
    presentes = photo(project, pieces, ids.values())

    def lues(cle: str) -> list:
        """Un tableau de prix lu faute de CCTP ne manque pas quand le CCTP arrive : l'analyse ne le lirait plus."""
        prix_lus = any(type_ in TYPES_GRILLES_DE_PRIX for type_, _empreinte, _nom in presentes[cle])
        return [lue for lue in lectures[cle] if prix_lus or lue[0] not in TYPES_GRILLES_DE_PRIX]

    changes = {ids[cle]: ecarts([*lectures.get(COMMUN, []), *lues(cle)], [*presentes[COMMUN], *presentes[cle]]) for cle in lots}
    return False, {lot: pieces_changees for lot, pieces_changees in changes.items() if pieces_changees}
