"""« E03_CCTP_Ravalement.pdf », « DPGF 05 - Peinture.xlsx » : l'acheteur numérote ses pièces comme ses lots, sans écrire le mot « lot ».

Prises pour communes, les dix cahiers des charges d'un dossier étaient lus pour chaque lot, et ses neuf tableaux de prix demandés à
l'entreprise. Un numéro seul ne dit rien (« 3_CCTP.pdf » est la troisième pièce) : il compte quand la série entière suit les lots, les mots
du nom reprenant l'intitulé du lot de même numéro. Au moindre désaccord, les pièces restent communes : mieux vaut un cahier de trop lu
qu'un cahier oublié. Les pièces voisines disent aussi ce que vaut un tiret : « Lot 02-10 », deux lots ou neuf."""
import re
from collections import Counter, defaultdict
from typing import Iterable, Optional

from models.project import types_portant
from services.document_tagger import LOT_ZERO, PIECES_D_UN_LOT, est_commune, lots_de_la_piece, rattache_au_lot
from services.lots_cites import dit_tous_les_lots, lot_de_la_garde, lots_cites, lots_ecrits, lots_exclus
from services.sans_accents import sans_accents
from services.veille.metiers import deduire_metiers

_MOTS_DE_PIECE = frozenset("cctp ccp cctc dpgf cdpgf bpu dqe bordereau devis".split())
_MOTS_VIDES = _MOTS_DE_PIECE | frozenset("lot lots dce pro exe act apd ind des les aux pour sur avec travaux marche piece pieces cadre".split())
_COUPURES = re.compile(r"(?<=[a-zà-öø-ÿ])(?=[A-ZÀ-Ý])|(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)")
_POINTS = re.compile(r"(?<=\b[^\W\d_])\.(?=[^\W\d_]\b)")          # « V.R.D »
_ABREGE = 4                 # lettres : « maconne » dit « maçonnerie », « peint » « peinture »
_NOM_MAX = 200
_SIGLES = {"vmc": {"ventilation"}, "cvc": {"chauffage", "ventilation", "climatisation"}, "cfo": {"electricite"}, "cfa": {"electricite"}}
# « CCTP – Lot n° : VMC Plomberie » : le lot par son intitulé, le numéro laissé vide
_EN_TITRE = re.compile(r"^[ \t]*(?:[\w .'’]{0,40}[–—:-] ?)?lots?[ \t]*(?:n ?[°o](?= ?[:–—-]| {2}))?[ \t]*[:–—-]?[ \t]*(?P<nom>[^\W\d_][^\n\t]{2,90})$", re.IGNORECASE | re.MULTILINE)
_EN_TETE = 1500
_RENVOI_RARE = 10           # « … le lot\nélectricité pour les croisements de gaines » : une phrase coupée, loin du titre que répète chaque page
_GENERALES = frozenset("generalite generalites generales commun communs commune communes tous tce".split())


def attacher(pieces: Iterable, lots: Optional[list]) -> dict:
    """{id: lots} des pièces d'un seul lot dont l'étiquette doit changer : ce que leur nom ou leur titre dit, à défaut le lot de leur série."""
    toutes = list(pieces)
    pieces = [p for p in toutes if p.type in PIECES_D_UN_LOT]
    dits = {p.id: lots_de_la_piece(p) for p in pieces}
    dits.update({p.id: sans_intervalle(p, pieces, dits[p.id]) for p in pieces})
    dits.update(_numerotees(pieces, dits, lots or []))
    dits.update(_intitulees(pieces, dits, lots or []))
    dits.update(_titrees(pieces, dits, lots or []))
    dits.update(_du_lot_zero(pieces, dits, lots or []))
    dits.update(_tous_sauf(pieces, lots or []))
    dits.update(_mal_numerotees(pieces, dits, lots or []))
    dits.update(_ccap_par_lot([p for p in toutes if p.type == "ccap"], lots or []))
    return {p.id: dits[p.id] for p in toutes if p.id in dits and list(p.related_lots or []) != dits[p.id]}


def dans_sa_serie(piece, voisines: Iterable, lots: Optional[list]) -> list[str]:
    """Les lots d'une pièce arrivée ou corrigée après la recherche des lots ; ses voisines gardent les leurs."""
    if piece.type not in PIECES_D_UN_LOT:
        return piece.related_lots
    pieces = [piece, *(v for v in voisines if v.id != piece.id and v.type in PIECES_D_UN_LOT)]
    dits = {p.id: p.related_lots for p in pieces}
    if not est_commune(piece.related_lots):
        return _mal_numerotees(pieces, dits, lots or []).get(piece.id) or sans_intervalle(piece, pieces, piece.related_lots)
    return {**_titrees([piece], dits, lots or []), **_intitulees(pieces, dits, lots or []), **_numerotees(pieces, dits, lots or []), **_du_lot_zero([piece], dits, lots or []), **_tous_sauf([piece], lots or [])}.get(
        piece.id, piece.related_lots)


def _etiquettes(lots: list) -> list[str]:
    """« lot01 », « lot2a » → « 1 », « 2a »"""
    ids = [str(lot.get("id") or "") for lot in lots]
    return [LOT_ZERO if re.fullmatch(r"lot0+", id_) else re.sub(r"^lot0*", "", id_) for id_ in ids if id_]


def _tous_sauf(pieces: list, lots: list) -> dict:
    """{id: les autres lots} des pièces qui les disent tous sauf quelques-uns : « Contrat Tout lot sauf 4 et 6.doc »."""
    connus = _etiquettes(lots)
    return {p.id: [lot for lot in connus if lot not in exclus] for p in pieces
            if (exclus := set(lots_exclus(p.file_name or ""))) and exclus < set(connus)}


def _ccap_par_lot(ccaps: list, lots: list) -> dict:
    """{id: lots} des CCAP que l'acheteur a écrits lot par lot (« Contrat Lot 4.doc », et un autre pour le reste) : celui du lot 4 dit ses
    options et ses délais. Seulement si chaque lot a le sien ; sinon ils valent pour tous."""
    connus, sauf = _etiquettes(lots), _tous_sauf(ccaps, lots)
    dits = {p.id: sauf.get(p.id) or lots_cites(p.file_name or "") or ["all"] for p in ccaps}
    ids = [lot.get("id") for lot in lots]
    chacun_le_sien = len(connus) > 1 and all(
        any(est_commune(siens) or any(rattache_au_lot(s, lot.removeprefix("lot"), ids) for s in siens) for siens in dits.values()) for lot in connus)
    return {id_: siens if chacun_le_sien and not est_commune(siens) else ["all"] for id_, siens in dits.items()}


def _du_lot_zero(pieces: list, dits: dict, lots: list) -> dict:
    """{id: [lot 0]} des pièces du « Lot 00 – Désamiantage », quand le dossier a ce lot. Sans lui, « CCTP lot 00.pdf » vaut pour tous ;
    de même quand il se traite ailleurs (`hors_consultation`) : un cahier donné ici sous ce numéro est celui des prescriptions communes."""
    if not any(re.fullmatch(r"lot0+", str(lot.get("id") or "")) and not lot.get("hors_consultation") for lot in lots):
        return {}
    return {p.id: [LOT_ZERO] for p in pieces
            if est_commune(dits[p.id]) and lots_cites(p.file_name or "") == ["0"] and _GENERALES.isdisjoint(_jetons(p.file_name))}


def sans_intervalle(piece, voisines: Iterable, lots: list[str]) -> list[str]:
    """« Cadre - Lot 02-10 » à côté de « Cadre - Lot 03-05-07 », « … Lot 04 »… : les lots 2 et 10, pas ceux de 2 à 10, quand chaque lot de
    l'intervalle a déjà sa pièce. Pour une pièce à remplir seulement : un cahier des charges de trop vaut mieux qu'un cahier oublié."""
    ecrits = lots_ecrits(piece.file_name or "")
    if not ecrits or piece.type in types_portant("cctp") or not (entre := set(lots) - set(ecrits)):
        return lots
    return ecrits if entre <= {lot for v in voisines if v.id != piece.id and v.type == piece.type for lot in lots_ecrits(v.file_name or "")} else lots


def _intitules(lots: list) -> dict[str, set[str]]:
    """Par numéro de lot, les mots de son intitulé."""
    return {numero: _mots(re.sub(r"(?i)^\s*lots?\s*\S+\s*[—–:-]", "", lot.get("nom") or ""))
            for lot in lots if (numero := re.sub(r"^lot0*", "", str(lot.get("id") or "")))}


def _intitulees(pieces: list, dits: dict, lots: list) -> dict:
    """{id: [lot]} des pièces que leur nom dit par l'intitulé du lot, sans son numéro : « 25022_CCTP_DescriptifLotElectricite.pdf ». Tous les
    mots écrits après « lot » sont ceux d'un seul lot, qui n'a pas déjà sa pièce. Sans le mot « lot » (« CCTP Électricité.pdf »), il faut en
    plus qu'un autre lot se reconnaisse de même."""
    intitules = _intitules(lots)
    if len(intitules) < 2:
        return {}
    pris = {(p.type, lot) for p in pieces if not est_commune(dits[p.id]) for lot in dits[p.id]}
    trouves, sans_le_mot = {}, defaultdict(dict)
    for piece in pieces:
        nom = _sans_extension(piece)
        if not est_commune(dits[piece.id]) or lots_cites(nom) or dit_tous_les_lots(nom):
            continue
        jetons = _jetons(nom)
        rang = max((i for i, jeton in enumerate(jetons) if jeton == "lot" or jeton in _MOTS_DE_PIECE), default=None)
        if rang is None:
            continue
        mots = {jeton for jeton in jetons[rang + 1:] if len(jeton) > 2 and not jeton.isdigit() and jeton not in _MOTS_VIDES}
        siens = [numero for numero, intitule in intitules.items() if mots and _communs(mots, intitule) == mots]
        if len(siens) != 1 or (piece.type, siens[0]) in pris:
            continue
        if jetons[rang] == "lot":
            trouves[piece.id] = siens
        elif _numero(jetons) is None:       # « 01_CCTP_Peinture » : son numéro la range, ou en fait douter
            sans_le_mot[piece.type][piece.id] = siens
    for famille in sans_le_mot.values():
        if len({numero for [numero] in famille.values()}) > 1:
            trouves.update(famille)
    return trouves


def _mal_numerotees(pieces: list, dits: dict, lots: list) -> dict:
    """{id: [lot]} des pièces qui portent le numéro d'un lot et l'intitulé d'un autre : « LOT07_DPGF ELEC.xlsx » quand l'électricité est
    le lot 8, parce qu'un lot ajouté après coup a décalé les numéros. L'entreprise du lot 8 recevait le tableau de prix du chauffage.

    L'intitulé l'emporte si rien ne relie le nom au lot de son numéro, qu'un seul autre lot s'y reconnaît, et qu'une autre pièce le
    confirme : bien numérotée, elle porte les mêmes mots (« LOT 08_CCTP ELEC »), ou décalée d'autant. Le nom de l'opération, que toutes les
    pièces redisent, n'est l'intitulé d'aucune : « Cinéma - CCTP - Lot 14.pdf » passait au lot 13, « Sièges de cinéma »."""
    intitules, de_l_operation = _intitules(lots), _mots_de_l_operation(pieces, dits)
    metiers = {numero: _metiers(" ".join(mots)) for numero, mots in intitules.items()}
    justes, decalees, servis = defaultdict(set), {}, defaultdict(set)
    for piece in pieces:
        nom = _sans_extension(piece)
        numero, mots = dits[piece.id][0] if len(dits[piece.id]) == 1 else None, _mots(nom) - de_l_operation
        if numero not in intitules or [str(lot) for lot in lots_cites(nom)] != [numero]:
            continue
        communs = {autre: mots_communs for autre, intitule in intitules.items() if (mots_communs := _communs(mots, intitule))}
        if numero in communs:
            justes[numero] |= communs[numero]
            servis[piece.type, numero] |= communs[numero]
        elif len(communs) == 1 and not _metiers(" ".join(mots)) & metiers[numero]:
            [(sien, siens)] = communs.items()
            decalees[piece.id] = numero, sien, siens
    # Le lot qui a déjà son propre cahier sous ces mots n'en attend pas un second
    natures = {piece.id: piece.type for piece in pieces}
    decalees = {id_: vers for id_, vers in decalees.items() if not _communs(vers[2], servis[natures[id_], vers[1]])}
    ecarts = Counter(int(sien) - int(numero) for numero, sien, _ in decalees.values() if (numero + sien).isdigit())
    return {id_: [sien] for id_, (numero, sien, siens) in decalees.items()
            if _communs(siens, justes[sien]) or (numero + sien).isdigit() and ecarts[int(sien) - int(numero)] > 1}


def _mots_de_l_operation(pieces: list, dits: dict) -> set[str]:
    """Les mots qu'un nom de pièce partage avec une pièce de plusieurs lots, ou avec celles de trois lots différents."""
    partout, porteurs = set(), defaultdict(set)
    for piece in pieces:
        siens, mots = dits[piece.id], _mots(_sans_extension(piece))
        if len(siens) != 1 or est_commune(siens):
            partout |= mots
        else:
            for mot in mots:
                porteurs[mot].add(siens[0])
    return partout | {mot for mot, lots in porteurs.items() if len(lots) > 2}


def _sans_extension(piece) -> str:
    return re.sub(r"\.\w{2,4}$", "", piece.file_name or "")[:_NOM_MAX]


def _metiers(texte: str) -> set[str]:
    return set(deduire_metiers(None, None, texte)) - {"autre"}


def _titrees(pieces: list, dits: dict, lots: list) -> dict:
    """{id: [lot]} des pièces communes que leur titre dit par l'intitulé du lot, sans son numéro : « CCTP – Lot : Électricité courants forts »,
    « LOT N°  – VMC PLOMBERIE ». Un seul lot doit s'y reconnaître ; une pièce qui en titre un autre ailleurs reste commune."""
    intitules = _intitules(lots)
    if len(intitules) < 2:
        return {}

    def dit_par(titre: str) -> Optional[str]:
        vus = {numero: communs for numero, intitule in intitules.items() if (communs := _communs(_mots(titre), intitule))}
        plus = max(vus, key=lambda numero: len(vus[numero]), default=None)
        return plus if all(communs < vus[plus] for numero, communs in vus.items() if numero != plus) else None

    trouves = {}
    for piece in pieces:
        nom, texte = piece.file_name or "", piece.extracted_text or ""
        if not est_commune(dits[piece.id]) or lots_cites(nom) or dit_tous_les_lots(nom):
            continue
        titres = [titre for titre in _EN_TITRE.finditer(texte) if not lots_cites(titre[0])]
        if not titres or titres[0].start() > _EN_TETE or not (sien := dit_par(titres[0]["nom"])):
            continue
        siens = Counter(dit_par(titre["nom"]) for titre in titres)
        if sum(n for lot, n in siens.items() if lot not in (None, sien)) * _RENVOI_RARE <= siens[sien]:
            trouves[piece.id] = [sien]
    return trouves


def _numerotees(pieces: list, dits: dict, lots: list) -> dict:
    """{id: [lot]} des pièces communes, d'après leur série."""
    intitules = _intitules(lots)
    if len(intitules) < 2:
        return {}
    familles: dict = defaultdict(list)
    for piece in pieces:
        nom = _sans_extension(piece)
        if not (lots_cites(nom) or dit_tous_les_lots(nom)):
            familles[piece.type].append((piece, nom, _jetons(nom)))
    series: dict = defaultdict(list)
    for type_, famille in familles.items():
        debut = _debut_commun([jetons for _piece, _nom, jetons in famille])
        for piece, nom, jetons in famille:
            if (lu := _numero(jetons[debut:])) and lu[1] in intitules:
                series[(type_ in types_portant("cctp"), *jetons[:debut], lu[0])].append((piece, lu[1], _mots(nom)))
    return {piece.id: [numero] for serie in series.values() for piece, numero in _de_la_serie(serie, dits, intitules) if est_commune(dits[piece.id])}


def _de_la_serie(serie: list[tuple], dits: dict, intitules: dict[str, set[str]]) -> list[tuple]:
    partout = Counter(mot for _piece, _numero, mots in serie for mot in mots)
    confirmes, rendues = set(), []
    for piece, numero, mots in serie:
        propres = {mot for mot in mots if len(serie) < 3 or partout[mot] < len(serie)}      # le nom de l'opération, répété partout, ne dit rien
        siens = _communs(propres, intitules[numero])
        titree = not est_commune(dits[piece.id])        # « LOT 02 PAYSAGE » en page de garde
        ailleurs = {autre for autre, intitule in intitules.items() if autre != numero and _communs(propres - siens, intitule)}
        if dits[piece.id] != [numero] if titree else ailleurs and not siens:
            return []           # ces numéros-là ne sont pas ceux des lots
        if len(ailleurs) > 1 and not titree:
            continue            # « 01_CCTP_GO-Charpente-Peinture » : plusieurs lots dans la même pièce
        if siens or titree or lot_de_la_garde(piece.extracted_text or "") == numero:       # « …CCTP03-CB.pdf », « CCTP LOT 03 » en page de garde
            confirmes.add(piece.id)
        rendues.append((piece, numero))
    assez = len({numero for piece, numero in rendues if piece.id in confirmes}) > 1 and 2 * len(confirmes) >= len(serie)
    return rendues if assez else []


def _debut_commun(noms: list[list[str]]) -> int:
    """« VAUBAN_CB_1 … », « VAUBAN_CB_2 … » : le nom de l'opération, que toutes répètent devant leur numéro. Zéro s'il ne les ouvre pas toutes."""
    if len(noms) < 3:
        return 0
    debut = next((i for i, mots in enumerate(zip(*noms)) if len(set(mots)) > 1), 0)
    return debut if all(jetons[debut].isdigit() for jetons in noms) else 0


def _jetons(nom: str) -> list[str]:
    return re.findall(r"[a-z]+|\d+", sans_accents(_COUPURES.sub(" ", _POINTS.sub("", nom))).lower())


def _mots(texte: str) -> set[str]:
    return {jeton for jeton in _jetons(texte) if len(jeton) > 2 and not jeton.isdigit() and jeton not in _MOTS_VIDES}


def _communs(mots: set[str], intitule: set[str]) -> set[str]:
    return {mot for mot in mots if any(mot == autre or autre in _SIGLES.get(mot, ()) or mot in _SIGLES.get(autre, ()) or (min(len(mot), len(autre)) >= _ABREGE and (mot.startswith(autre) or autre.startswith(mot)))
                                       for autre in intitule)}


def _numero(jetons: list[str]) -> Optional[tuple[str, str]]:
    """(série, numéro) : « DPGF 05 », « 06.2 … DPGF01MACONNE », sinon le code qui ouvre le nom (« E03_ », « 05 - »). « 26.012 » n'en est pas un."""
    apres = [i for i, jeton in enumerate(jetons[:-1]) if jeton in _MOTS_DE_PIECE]
    for debut in [*apres, 0]:
        serie = jetons[debut] if jetons and not jetons[debut].isdigit() else ""
        i = debut + bool(serie)
        while i < len(jetons) and jetons[i] in ("n", "no", "num", "numero"):
            i += 1
        if (debut in apres or len(serie) <= 4) and i < len(jetons) and re.fullmatch(r"\d{1,2}", jetons[i]) and not (
                i + 1 < len(jetons) and jetons[i + 1].isdigit()):
            return serie, jetons[i].lstrip("0")
    return None
