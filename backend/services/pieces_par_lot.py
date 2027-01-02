"""L'acte d'engagement et les tableaux de prix (DPGF, BPU, DQE) se remplissent lot par lot ; le CCAP et le CCTP que le règlement demande
avec l'offre sont ceux du dossier ; un cadre de réponse en tableur se remet à côté du mémoire ; l'attestation de visite de l'acheteur se
remplit, même quand son règlement n'en parle pas.

Le règlement les demande une fois pour tous les lots. Ici, chaque lot en a sa ligne, avec la trame que l'acheteur a remise pour ce
lot ; un lot à plusieurs tableaux (deux bâtiments, deux sous-lots) a une ligne par tableau. Une trame que le règlement ne cite pas
est à remplir aussi. Fonctions pures, sans base : `services/checklist_builder.py` les appelle."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from pathlib import PurePath

from services.accords import enumerer
from services.cahiers_acheteur import CADRE, CAHIER, TYPES, a_signer, types_demandes
from services.checklist_typology import PIECES, ChecklistLine
from services.document_tagger import _normalize_lot_num, est_commune, get_documents_for_lot, mots_du_nom, rattache_au_lot
from services.pieces_demandees import AU_CHOIX, AUTRE_CONDITION, DEPOT
from services.sans_accents import sans_accents

# Formulaire de la liste → type de la trame remise par l'acheteur (ProjectDocument.type).
TRAMES = {
    "dc1": "dc1_template", "dc2": "dc2_template", "acte_engagement": "acte_engagement_template",
    "attestation_visite": "attestation_visite_template", "dpgf": "dpgf_template", "bpu": "bpu_template", "dqe": "dqe_template",
    "dc4": "dc4_template",
}
PROPRE_AU_MARCHE = "autre"      # le type d'un formulaire que rien ne nomme d'avance (`services/formulaires_acheteur.py`)
TYPES_SUIVIS = frozenset({*TRAMES.values(), *TYPES, CADRE, PROPRE_AU_MARCHE})        # une pièce de ces types change la liste
_TABLEAUX = ("dpgf", "bpu", "dqe")
_DETAILS = ("dpgf", "dqe")
VISITE = "attestation_visite"
_CADRE_CITE = re.compile(r"\bcadres? de (?:reponses?|memoires?)\b|\bcrt\b")
_PAR_LOT = ("acte_engagement", *_TABLEAUX)
_FORMATS = {".xlsx": 0, ".xlsm": 0, ".xls": 0, ".ods": 0, ".docx": 1, ".doc": 1, ".odt": 1, ".rtf": 1}     # du plus au moins facile à remplir


def decliner(lignes: list[ChecklistLine], trames: dict[str, list], *, lots: Iterable[str], lot_ouvert: str | None,
             lots_du_rc: list[str], reglements: Iterable[str] = ()) -> list[ChecklistLine]:
    """Les lignes lues dans le règlement, chacune avec la trame à remplir ; l'acte d'engagement et les tableaux de prix y sont
    répétés pour chacun des `lots`. Sans lot ouvert (tout le dossier), ceux que les trames nomment s'y ajoutent. `reglements` : leurs
    noms de fichier, la liste des pièces de l'offre s'y lit."""
    rendues: list[ChecklistLine] = []
    faites: set[str] = set()
    for ligne in lignes:
        type_ = ligne.canonical_type
        if type_ == CAHIER:
            rendues += _cahiers(ligne, get_documents_for_lot(trames.get(CAHIER, []), ligne.scope or lot_ouvert, lots_du_rc))
        elif type_ not in _PAR_LOT:
            trame = _la_trame(_trames_du_lot(trames.get(type_, []), ligne.scope or lot_ouvert, lots_du_rc))
            rendues.append(replace(ligne, trame_id=trame.id if trame else None))
        elif type_ not in faites:
            faites.add(type_)
            rendues += _par_lot(type_, lignes, trames.get(type_, []), lots, lot_ouvert, lots_du_rc)
    for type_ in _PAR_LOT:
        if type_ not in faites:
            rendues += _par_lot(type_, [], trames.get(type_, []), lots, lot_ouvert, lots_du_rc)
    rendues, sous_un_autre_nom = _le_meme_detail(_sans_le_detail_du_cahier(rendues, set(reglements)), lots_du_rc)
    nommes = {t.id: [n for n in _tableaux_nommes(t) if n not in _DETAILS or t.id not in sous_un_autre_nom]
              for type_ in _TABLEAUX for t in trames.get(type_, [])}
    return _un_fichier_plusieurs_tableaux(rendues, nommes, _imprimes([t for type_ in _TABLEAUX for t in trames.get(type_, [])], nommes), lots_du_rc)


def avec_les_cadres(lignes: list[ChecklistLine], cadres: list, exigences: list, *, lots: Iterable[str], lot_ouvert: str | None,
                    lots_du_rc: list[str]) -> list[ChecklistLine]:
    """Les lignes, et celle de chaque cadre de réponse en tableur, juste après le mémoire (`services/cadre_tableur.py`) ; son passage est
    celui du règlement qui le cite. Un cadre en Word est le mémoire lui-même : il n'a pas de ligne."""
    propres = [c for c in cadres if not est_commune(c.related_lots)]
    demandes = [(None, c) for c in cadres if est_commune(c.related_lots)]
    for lot in sorted(set(lots) | (set() if lot_ouvert else _lots_nommes(cadres, lots_du_rc)), key=_naturel):
        demandes += [(lot, c) for c in get_documents_for_lot(propres, lot, lots_du_rc)]
    if not demandes:
        return lignes
    cite = next((e for e in exigences if _CADRE_CITE.search(sans_accents(f"{(e.piece or {}).get('nom') or ''} {e.exigence_text or ''}").lower())), None)
    source = {"source_exigence_id": cite.id, "source_document": cite.source_document, "source_page": cite.source_page} if cite else {}
    nombre = Counter(lot for lot, _ in demandes)
    nouvelles = [ChecklistLine(lot, "completer", CADRE, "Cadre de réponse" if nombre[lot] == 1 else f"Cadre de réponse : {PurePath(c.file_name).stem}",
                               cite.exigence_text if cite else "", cite.source_excerpt if cite else None, trame_id=c.id, **source)
                 for lot, c in demandes]
    apres = next((n for n, l in enumerate(lignes, 1) if l.canonical_type == "memoire_technique"), len(lignes))
    return [*lignes[:apres], *nouvelles, *lignes[apres:]]


def avec_l_attestation_de_visite(lignes: list[ChecklistLine], trames: list, visites: list[dict], *, lot_ouvert: str | None,
                                 lots_du_rc: list[str], en_annexe: bool = False, pour_d_autres: bool = False) -> list[ChecklistLine]:
    """Les lignes, et celle de l'attestation que l'acheteur donne à remplir, à part ou `en_annexe` de son règlement, sans que rien ne la
    demande : à joindre quand la visite est obligatoire, au choix sinon. `visites` : ce que l'analyse dit de la visite, pour le lot
    ouvert ou pour chacun. Demandée par le règlement, elle ne se joint que si la visite est faite quand l'acheteur a répondu, depuis, qu'elle
    n'est que recommandée ou prise en compte (`visite.reponse_de_l_acheteur`). `pour_d_autres` : le règlement ne demande cette attestation
    qu'à d'autres lots ; celui qu'un cahier oblige à la visite la joint aussi."""
    trame = _la_trame(_trames_du_lot(trames, lot_ouvert, lots_du_rc))
    if any(l.canonical_type == VISITE and l.scope in (None, "all", lot_ouvert or l.scope) for l in lignes):
        dites = [v.get("value") or {} for v in visites]
        libre = bool(dites) and all(d.get("statut") == "facultative" and (d.get("conseillee") or d.get("compte")) for d in dites)
        return [replace(l, si=AUTRE_CONDITION, quand=l.quand or DEPOT) if libre and l.canonical_type == VISITE and l.si is None else l for l in lignes]
    statuts = {(v.get("value") or {}).get("statut"): v for v in visites}
    if trame is None and not en_annexe and not (pour_d_autres and lot_ouvert and "obligatoire" in statuts):
        return lignes
    if statuts and set(statuts) == {"aucune"}:
        return lignes
    groupe, libelle = PIECES[VISITE]
    source = (statuts["obligatoire"].get("source") or {}) if "obligatoire" in statuts else {}
    return [*lignes, ChecklistLine(lot_ouvert if pour_d_autres else None, groupe, VISITE, libelle, "", source.get("excerpt"), source_document=source.get("document"),
                                   source_page=source.get("page"), trame_id=trame and trame.id, quand=DEPOT, si=None if "obligatoire" in statuts else AU_CHOIX)]


def _cahiers(ligne: ChecklistLine, du_lot: list) -> list[ChecklistLine]:
    """Une ligne par fichier de l'acheteur : le CCTP commun et celui du lot. Le même en Word et en PDF : le PDF. Le dossier ne l'a pas à
    part : l'acte d'engagement vaut acceptation, la pièce est au choix, sauf s'il doit être rendu signé. Un cahier qui se demande lui-même
    (« le présent CCTP, accepté et signé ») ne demande que lui."""
    pieces = sorted((p for p in du_lot if p.type in types_demandes(ligne.label)), key=lambda p: (_format(p) == 2, p.file_name))
    if ligne.demandee_par and ligne.demandee_par <= {p.file_name for p in pieces}:
        pieces = [p for p in pieces if p.file_name in ligne.demandee_par]
    fichiers = sorted({_mots(p): p for p in pieces}.values(), key=lambda p: _naturel(p.file_name))
    if not fichiers:
        si = ligne.si or (None if a_signer(ligne.label, ligne.source_excerpt) else AU_CHOIX)
        return [replace(ligne, group="fournir", canonical_type="autre", si=si)]
    seul = len(fichiers) == 1
    return [replace(ligne, trame_id=p.id, label=ligne.label if seul else f"{ligne.label} : {PurePath(p.file_name).stem}") for p in fichiers]


def _par_lot(type_, lignes, trames, lots, lot_ouvert, lots_du_rc) -> list[ChecklistLine]:
    demandes = {l.scope: l for l in lignes if l.canonical_type == type_}
    commune = demandes.get(None) or demandes.get("all")
    perimetres = set(lots) if lot_ouvert else {*lots, *_lots_nommes(trames, lots_du_rc)}
    rendues, servies = [], set()
    for lot in sorted(perimetres, key=_naturel):
        du_lot = _trames_du_lot(trames, lot, lots_du_rc)
        servies.update(t.id for t in du_lot)
        rendues += _lignes_du_lot(type_, lot, demandes.get(lot) or commune, du_lot)
    if not lot_ouvert:
        autres = [t for t in trames if t.id not in servies]
        if autres or not rendues:
            rendues += _lignes_du_lot(type_, None, commune, autres)
    return rendues


def _lignes_du_lot(type_, lot, demande, trames) -> list[ChecklistLine]:
    if demande is None and not trames:
        return []
    groupe, libelle = PIECES[type_]
    ligne = replace(demande, scope=lot) if demande else ChecklistLine(lot, groupe, type_, libelle, "", None)
    a_remplir = _un_par_tableau(trames) if type_ in _TABLEAUX else trames and [_la_trame(trames)]
    if type_ == "acte_engagement" and a_remplir and a_remplir[0].type != TRAMES[type_]:      # un « CCAP valant acte d'engagement »
        nomme = "contrat" if "contrat" in sans_accents(a_remplir[0].file_name or "").lower() else "cahier des clauses administratives"
        ligne = replace(ligne, label=f"{libelle}, le {nomme} en tient lieu")
    if len(a_remplir) < 2:
        return [replace(ligne, trame_id=t.id) for t in a_remplir] or [ligne]
    return [replace(ligne, trame_id=t.id, label=f"{libelle} : {PurePath(t.file_name).stem}") for t in a_remplir]


def _sans_le_detail_du_cahier(lignes: list[ChecklistLine], reglements: set[str]) -> list[ChecklistLine]:
    """Le règlement demande la DPGF et l'acheteur la donne à remplir ; un cahier écrit « un devis quantitatif estimatif détaillé, établi sur le
    cadre joint » : c'est elle. Demandé par le règlement lui-même, ou à côté d'un bordereau, l'autre tableau garde sa ligne."""
    servis = {l.scope for l in lignes if l.canonical_type in _DETAILS and l.trame_id and l.demandee_par & reglements}
    avec_bordereau = {l.scope for l in lignes if l.canonical_type == "bpu"}
    return [l for l in lignes if not (l.canonical_type in _DETAILS and not l.trame_id and l.scope in servis and l.demandee_par
                                      and not l.demandee_par & reglements and not avec_bordereau & {l.scope, None})]


def _le_meme_detail(lignes: list[ChecklistLine], lots_du_rc: list[str]) -> tuple[list[ChecklistLine], set[str]]:
    """Le règlement demande « la DPGF », l'acheteur ne donne qu'un « DQE lot 6.pdf » que rien ne demande, ou l'inverse : le même détail
    chiffré, sous deux noms. Une seule ligne, celle du règlement, avec le fichier à remplir. Un bordereau à côté : le DQE peut être le sien.
    Dans le dossier entier, celle du règlement reste tant qu'un lot n'a pas son fichier. Rend aussi les fichiers ainsi renommés."""
    avec_bordereau = {l.scope for l in lignes if l.canonical_type == "bpu"}
    rendues, servies, renommes = [], {}, set()
    for ligne in lignes:
        demande = None
        if ligne.canonical_type in _DETAILS and ligne.trame_id and not ligne.text and not avec_bordereau & {ligne.scope, None}:
            demande = next((l for scope in (ligne.scope, None) for l in lignes if l.scope == scope and l.text and not l.trame_id
                            and l.canonical_type in _DETAILS and l.canonical_type != ligne.canonical_type), None)
        if demande:
            servies.setdefault(id(demande), set()).add(ligne.scope)
            renommes.add(ligne.trame_id)
            un_seul = ligne.label == PIECES[ligne.canonical_type][1]
            ligne = replace(demande, scope=ligne.scope, trame_id=ligne.trame_id, label=demande.label if un_seul else ligne.label)
        rendues.append(ligne)
    return [l for l in rendues if (lots := servies.get(id(l))) is None
            or (l.scope is None and None not in lots and not lots.issuperset(lots_du_rc))], renommes


def _tableaux_nommes(trame) -> list[str]:
    """« MSQ DPGF BPU DQE - Lot 6.xlsx » : les trois."""
    return [t for t in _TABLEAUX if t in _mots(trame)]


def _imprimes(tableaux: list, nommes: dict[str, list[str]]) -> set[str]:
    """Les PDF qui ne font qu'imprimer un tableau du classeur : « LOT 1-DQE.pdf », à côté de « LOT 1-BPU DQE.xls »."""
    classeurs = [_mots(t) for t in tableaux if _format(t) == 0 and len(nommes[t.id]) > 1]
    return {t.id for t in tableaux if _format(t) == 2 and any(_mots(t) < mots for mots in classeurs)}


def _un_fichier_plusieurs_tableaux(lignes: list[ChecklistLine], nommes: dict[str, list[str]], imprimes: set[str],
                                   lots_du_rc: list[str]) -> list[ChecklistLine]:
    """La DPGF, le BPU et le DQE dans un même fichier : une seule ligne, qui les nomme, et un seul fichier à rendre. Un tableau que
    l'acheteur donne aussi à part garde la sienne, sauf s'il n'en est que l'impression. Dans le dossier entier, celle d'un tableau reste tant qu'un lot n'a pas son fichier."""
    portes = {(l.scope, tableau) for l in lignes for tableau in nommes.get(l.trame_id, ()) if tableau != l.canonical_type}
    portes |= {(None, t) for t in _TABLEAUX if lots_du_rc and all((lot, t) in portes for lot in lots_du_rc)}
    ailleurs = [l for l in lignes if (l.trame_id is None or l.trame_id in imprimes) and (l.scope, l.canonical_type) in portes]
    rendues = []
    for ligne in lignes:
        autres = [t for t in nommes.get(ligne.trame_id, ()) if t != ligne.canonical_type]
        if autres and ligne.label == PIECES[ligne.canonical_type][1]:
            libelle = enumerer([ligne.label, *(PIECES[t][1][0].lower() + PIECES[t][1][1:] for t in autres)])
            demande = next((l for l in ailleurs if l.scope in (ligne.scope, None) and l.canonical_type in autres), ligne)
            if not ligne.text:              # le règlement cite le BPU, pas la DPGF : la ligne porte sa phrase, et reste celle du lot
                ligne = replace(demande, scope=ligne.scope, canonical_type=ligne.canonical_type, trame_id=ligne.trame_id)
            ligne = replace(ligne, label=libelle)
        if ligne not in ailleurs:
            rendues.append(ligne)
    return rendues


def _trames_du_lot(trames: list, lot: str | None, lots_du_rc) -> list:
    """Celles du lot, à défaut celles qui valent pour tous ; jamais celle d'un autre lot."""
    retenues = get_documents_for_lot(trames, lot, lots_du_rc)
    propres = [t for t in retenues if not est_commune(t.related_lots)]
    return propres if propres and lot not in (None, "all") else retenues


def _lots_nommes(trames, lots_du_rc) -> set[str]:
    """Les lots de ces trames, par leur identifiant dans l'AO : une trame « 01a » est du lot 1 si le règlement n'a pas de lot 1a."""
    etiquettes = {e for t in trames if not est_commune(t.related_lots) for e in t.related_lots if e != "info"}
    return {lot for e in etiquettes for lot in (
        [l for l in lots_du_rc if rattache_au_lot(e, _normalize_lot_num(l), lots_du_rc)] or [f"lot{_normalize_lot_num(e)}"])}


def _la_trame(trames: list):
    """L'acte d'engagement, pas son annexe ; à remplir dans Word plutôt que dans un PDF."""
    return min(trames, key=lambda t: ("annexe" in _mots(t), _format(t), len(t.file_name), t.file_name), default=None)


def _un_par_tableau(trames: list) -> list:
    """Un tableau remis en Excel et en PDF n'en fait qu'un, à remplir dans Excel : « DPGF lot 3.xlsx » et « 2026-12 DPGF Lot 03.pdf ».
    « DPGF bâtiment A.xlsx » et « DPGF bâtiment B.pdf » en font deux."""
    tableaux: list[tuple] = []
    for trame in sorted(trames, key=lambda t: (_format(t), t.file_name)):
        format_, mots = _format(trame), _mots(trame)
        if not any(mots == m or (format_ != f and (mots <= m or m <= mots)) for f, m, _ in tableaux):
            tableaux.append((format_, mots, trame))
    return sorted((trame for _, _, trame in tableaux), key=lambda t: _naturel(PurePath(t.file_name).stem))


def _format(trame) -> int:
    return _FORMATS.get(PurePath(trame.file_name).suffix.lower(), 2)


def _mots(trame) -> frozenset[str]:
    """« CDPGF » est le cadre de la DPGF : « CDPGF lot 1.xls » et « DPGF lot 1.pdf » sont le même tableau."""
    mots = re.findall(r"[a-z]+|\d+", re.sub(r"\bc(?=(?:dpgf|bpu|dqe)\b)", "cadre ", mots_du_nom(PurePath(trame.file_name).stem)))
    return frozenset(m.lstrip("0") or "0" for m in mots) or frozenset([trame.file_name])


def _naturel(nom: str) -> list[tuple]:
    """« lot10 » après « lot2 »."""
    return [(0, int(m), "") if m.isdecimal() else (1, 0, m) for m in re.findall(r"\d+|\D+", nom.casefold())]
