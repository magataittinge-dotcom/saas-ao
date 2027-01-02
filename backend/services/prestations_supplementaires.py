"""Les prestations supplémentaires (PSE) et les variantes que le règlement impose de chiffrer, lues sans IA.

L'acheteur les retient ou non, mais l'offre qui n'y répond pas est écartée : quatre règlements sur douze lus en décembre 2026 le
disent, au milieu d'une page, et le tableau de prix ne les montre pas toujours. Seul un passage qui l'impose compte : « sans objet »,
une prestation laissée à l'initiative du candidat ou les travaux « supplémentaires ou modificatifs » du chantier n'en sont pas.
Une « variante exigée » (code de la commande publique, R2151-9) est de même sorte : la solution de base, plus celle que l'acheteur demande.
Synorix dit lesquelles et où c'est écrit ; il n'en dit jamais le prix."""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator
from itertools import islice, takewhile
from typing import Optional

from models.project import types_portant
from services.ai.cahier_des_lots import lots_par_page
from services.document_tagger import est_commune
from services.lots_cites import lots_cites
from services.listes_texte import FIN_DE_PHRASE, Texte, fond, ligne_de_sommaire, suit
from services.rc_article import phrase_entiere
from services.texte_libre import abreger
from services.titre_de_piece import PAGE

# Toutes ces expressions se lisent sur un texte sans accents ni capitales, aux positions de l'original.
_CITEES = re.compile(r"\bprestations?\s+supplementaires?\b(?!\s+(?:ou|et)\s+modificati)|\bp\.?s\.?e\b")
_VARIANTES = re.compile(r"\bvariantes?\s+(?:exigee?s?|imposee?s?|obligatoires?)\b")
_OBLIGE = r"(?:obligat\w+|imperati\w+|doi(?:t|vent)|devr(?:a|ont)|tenue?s?\s+de|exige\w*|impose\w*)"
_IMPOSE = re.compile(rf"\b{_OBLIGE}\b")
_REPONDRE = re.compile(r"\b(?:obligatoires?|candidats?|soumissionnaires?|entreprises?|concurrents?|offres?|propos\w+|repon\w+|chiffr\w+)\b")
_NIE = re.compile(rf"\b(?:pas|aucune?|ni|nullement|non|sans)\b[^,;]{{0,80}}?\b{_OBLIGE}\b|\b{_OBLIGE}\s+(?:pas|en\s+aucun)\b|\ba l.\s?initiative\b|\bfacultati|\blibre")
_SI_RETENUES = re.compile(r"\bsi\b[^.;]{0,80}\bretenue?s?\b")         # comment le prix se note, « si plusieurs variantes imposées sont retenues » : rien d'imposé
_ECARTE = re.compile(r"\b(?:elimin|irregul|irrecev|rejet|ecarte|non conforme|(?:sous|a)\s+peine\s+de\s+nullite)")
# Le titre de l'article suivant : « 1-8. Visites », « 2.5 - Développement durable », « ARTICLE 6. ». Une ligne du tableau des lots
# (« 04 - 913 26 99 PSE 1 », « 04 PSE 6 Serrurerie ») n'en est pas un.
_TITRE = re.compile(r"^[ \t]{0,8}(?:article\s+[\divx]+\b|\d{1,2}(?:[.-]\d{1,2})+\.?\s*[-–—:]?\s*[a-z]|\d{1,2}\s?[.)]\s?[-–]?\s*[a-z])(?![^\n]*\bpse\b)", re.M)
# « 1.6. PSE imposées », seul sur sa ligne : les prestations listées dessous le sont, sans autre phrase.
_TITRE_QUI_IMPOSE = re.compile(r"[^\w\n]{0,8}(?:(?:article\s+)?\d{1,2}(?:[.-]\d{1,2})*\.?\s*[-–—:)]?\s*)?(?:les\s+)?(?:prestations?\s+supplementaires?(?:\s+eventuelles?)?"
                               r"(?:\s*\(?pse\)?)?|p\.?s\.?e\.?|variantes?)\s+(?:imposee?s?|exigee?s?|obligatoires?)\s*:?\s*")
_FIN_D_AVANT = re.compile(r"^\s*$|[.:;!?)]\s*$|\n[^\S\n]*\n\s*$")           # sinon, la fin d'une phrase coupée : « pour chacune des / variantes exigées »
_NUMERO = r"\d{1,2}(?:[-.]\d{1,2})?\b(?![-.]\d)"                                      # « 2 », « 10-1 » : la première du lot 10
_CODE = re.compile(rf"\bp\.?s\.?e\.?\s*(?:n\s?[°o]?\s?)?({_NUMERO})")
_VARIANTE_NOMMEE = re.compile(r"^\W{0,4}variantes?(?:\s+(?:exigee?|imposee?|obligatoire))?\s*(?:n\s?[°o]?\s?)?(\d{1,2})?\s*[:–—-]\s*(?=[^\W\d_])")
_LOT = re.compile(r"\blots?\s*(?:n\s?[°o]\s?)?0?(\d{1,2})\b")
_LOT_EN_TETE = re.compile(r"^\W{0,4}(?:lot\s*(?:n\s?[°o]\s?)?)?0?(\d{1,2})\b\s*(?:[-–—:]|p\.?s\.?e(?![a-z]))")
_LOT_ANNONCE = re.compile(r"\W{0,4}lot\s*(?:n\s?[°o]\s?)?0?(\d{1,2})\b")
_LOT_SEUL = re.compile(r"\s*(0\d|[1-9]\d)\s*")
_AVANT_LE_NOM = re.compile(rf"^\W*(?:lot\s*(?:n\s?[°o]\s?)?\d{{1,2}}\b\W*)?(?:p\.?s\.?e\.?\s*(?:n\s?[°o]?\s?)?{_NUMERO}\W*)?", re.I)
_APRES_LE_NOM = re.compile(r"\s+[-–—(]?\s*(?:lot\s*(?:n\s?[°o]\s?)?\d|voir\b|cf\b).*$|[\s:;,.–—-]+$", re.I | re.S)
# « Le mémoire technique précise également les dispositions relatives aux PSE », « les modalités d'exécution des PSE sont précisées dans le mémoire »
_DIT = r"\b(?:precise|decri[tr]|detaille|presente|indique|expose|developpe|traite|comporte|comprend)\w*\b"
_PSE = r"(?:\bprestations?\s+supplementaires?\b|\bp\.?s\.?e\b)"
# « Ajouter un chapitre spécifique à chaque PSE dans le mémoire technique »
_DITES_AU_MEMOIRE = re.compile(rf"\bchapitre\b[^;:•]{{0,60}}?{_PSE}[^;:•]{{0,60}}?\bmemoire\b|\bmemoire\b[^;:•,]{{0,80}}?{_DIT}[^;:•]{{0,160}}?{_PSE}|{_PSE}[^;:•]{{0,200}}?{_DIT}[^;:•]{{0,60}}?\bmemoire\b")
_PAS_AU_MEMOIRE = re.compile(r"\b(?:ne|pas|sans|hors|aucune?)\b")
# « Option n°1 : Luminaires 600x600 », « 5.2 PSE 2 – Portail », « PSE GRO2 : Dépose de la charpente » : le titre qu'en donne le cahier du lot, quand le règlement y renvoie.
_AU_CAHIER = re.compile(r"^[^\w\n]{0,4}(?:\d{1,2}(?:\.\d{1,2}){0,3}\.?\s*[-–—]?\s*)?(?P<mot>options?|p\.?s\.?e\.?|prestations?\s+supplementaires?(?:\s+eventuelles?)?)\s*(?:n\s?[°o]?\s?)?(?P<n>(?P<sigle>[a-z]{2,5}(?=\d))?\d{1,2})\s*[:–—-]\s*(?=[^\W\d_])", re.M)
_SA_PAGE = re.compile(r"\D\s\d{1,3}\s*$")             # un sommaire sans points de suite : ce titre et le suivant finissent par leur page
_NUMEROTEE = re.compile(r"\s*(?:\d|$)")                    # le titre suivant, ou une ligne vide : le nom s'arrête avant
# Sans numéro à elles, un article du cahier les réunit : « 6.6 PRESTATIONS SUPPLÉMENTAIRES ÉVENTUELLES », puis « 6.6.1 Portes palières », une par
# sous-article. Ou son titre en est une : « 1.12.13. PSE : contrôle d'accès des locaux vélos ».
_PRESTATIONS = r"(?:prestations?\s+sup+lem[ae]ntaires?(?:\s+eventuelles?)?|p\.?s\.?e\.?)"
_ARTICLE_DES_PSE = re.compile(rf"^[^\w\n]{{0,4}}(?P<article>\d{{1,2}}(?:\.\d{{1,2}}){{0,3}})\.?[^\S\n]*[-–—]?[^\S\n]*(?:les\s+)?{_PRESTATIONS}[^\S\n]*"
                              r"(?:\([^)\n]{1,30}\)[^\S\n]*)?(?:$|[:–—-][^\S\n]*(?P<nom>$|(?=[^\W\d_])))", re.M)
_SOUS_ARTICLE = re.compile(r"^[^\w\n]{0,4}(\d{1,2}(?:\.\d{1,2}){0,4})\.?[^\S\n]*[-–—:]?[^\S\n]*(?=[^\W\d_])", re.M)
# « En PSE, l'entrepreneur devra la fourniture de douches », « L'entreprise proposera en PSE une finition prépeinte »
_TITULAIRE = r"(?:l.\s?entrepr\w+|le\s+(?:titulaire|present\s+lot|candidat))(?:\s+du\s+present\s+lot)?"
_DEVRA = r"(?:doit|devra|proposera|chiffrera|prevoira)(?:\s+(?:chiffrer|prevoir|proposer|fournir))?"
_EN_PSE = re.compile(rf"\ben\s+{_PRESTATIONS}\s*,?\s+{_TITULAIRE}\s+{_DEVRA}\s+|\b{_TITULAIRE}\s+{_DEVRA}\s*,?\s+en\s+{_PRESTATIONS}\s*,?\s+")
# « Des options sont prévues : », puis une ligne par option : « 2. Lot 6 : Bancs », « Option n° 1 – Lot 3 : Portail ».
_OPTIONS = re.compile(r"\boptions?\b[^.:\n]{0,40}\b(?:prevue?s?|demandee?s?|suivantes?|ci-(?:dessous|apres))\b[^.:\n]{0,40}:[^\S\n]*$", re.M)
_OPTION = re.compile(r"^[^\w\n]{0,4}(?:(?P<rang>\d{1,2})\s?[.)]\s*)?(?:option\s*(?:n\s?[°o]?\s?)?(?P<n>\d{1,2})\s*[:–—-]\s*)?"
                     r"(?:lot\s*(?:n\s?[°o]\s?)?0?(?P<lot>\d{1,2})\s*[:–—-]\s*)?(?=[^\W\d_])")
# Les « options » au sens de la publicité : ce que l'acheteur peut décider plus tard, rien à chiffrer.
_PLUS_TARD = re.compile(r"\b(?:reconduction|tranche|marches?\s+(?:similaires?|complementaires?)|avenant|avance)")
# « - Descriptif et chiffrage distinct des options : béton désactivé, parking Nord. », « - Chiffrage séparé de l'option Zone 4 (balançoire). »
_CHIFFREES_A_PART = re.compile(r"\bchiffrage\s+(?:distinct|separe|a\s+part)\s+(?:de\s+l.\s?option\b|des\s+options?\s*:)\s*(?=\w)")
_ENTRE_OPTIONS = re.compile(r",\s*(?![^()]*\))|\s+et\s+(?![^()]*\))")
_VALABLE_SANS = re.compile(r"\b(?:absence|defaut)\b[^.]{0,100}?\b(?:n.\s?(?:invalid|elimin|entrain)|ne\s+(?:rend|sera|constitue)\w*\s+pas)")
# « …réaliser des prestations supplémentaires relatives à : / • Lot 02 : Gros-œuvre / o un support en béton », puis « Vous devez chiffrer ces PSE »
_LISTE_PAR_LOT = re.compile(rf"{_PSE}[^:;]{{0,80}}:[^\S\n]*\n\s*(?=[^\w\n]{{0,4}}lot\s*(?:n\s?[°o]\s?)?0?\d{{1,2}}\b)")
# « Liste des PSE : / - PSE 1 : Lot 12 : Vernissage… » : elles y sont nommées, sans que le règlement dise s'il faut les chiffrer
_LISTE_NUMEROTEE = re.compile(rf"{_PSE}[^:\n]{{0,60}}:[^\S\n]*\n(?:[^\S\n]*\n)?(?=[^\w\n]{{0,4}}p\.?s\.?e\.?\s*(?:n\s?[°o]?\s?)?\d)")
_LISTEE = re.compile(rf"[^\w\n]{{0,4}}p\.?s\.?e\.?\s*(?:n\s?[°o]?\s?)?{_NUMERO}")
_SUITES_D_UN_NOM = 2
_PUCE = re.compile(r"\s*(?:[^\w\s]|o(?=\s))\s*(?=[^\W\d_])")
_SON_ARTICLE = re.compile(r"^(?:l[ea]s?\s+|l['’]\s?|une?\s+|des?\s+|du\s+)", re.I)
_CAHIERS = ("cctp", "dpgf")
_SECTION = 6000
_A_COTE = 100
_NOM = 110
_EXTRAIT = 300
_TROP = 20
_REGARDEES = 200         # au-delà, le texte n'est plus un règlement


def variantes_exigees(pieces: Iterable) -> tuple[Optional[dict], Optional[dict]]:
    """De même forme que `du_dossier`, pour les variantes que l'acheteur exige en plus de la solution de base."""
    return du_dossier(pieces, _VARIANTES)


def du_dossier(pieces: Iterable, citees: re.Pattern = _CITEES) -> tuple[Optional[dict], Optional[dict]]:
    """({"prestations": [{code, nom, lot}], "ecartee": bool}, où le règlement les impose) ; (None, None) s'il n'en impose aucune."""
    pieces = list(pieces)
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if (getattr(piece, "type", "") or "") not in types_portant("rc") or not texte:
            continue
        t = Texte(texte)
        for m in islice(citees.finditer(t.plie), _REGARDEES):
            ligne = t.lignes(t.brut.rfind("\n", 0, m.start()) + 1, 1)[0]
            if ligne_de_sommaire(ligne):
                continue
            premiere = _sous_un_titre(t, ligne)
            if not premiere and not _IMPOSE.search(t.plie, max(0, m.start() - 3 * _A_COTE), m.end() + 3 * _A_COTE):      # sans reconstituer sa phrase
                continue
            phrase = phrase_entiere(t, m.start(), m.end())[0]
            if not premiere and not _imposee(phrase, citees):
                continue
            titre = _TITRE.search(t.plie, m.end(), m.end() + _SECTION)
            debut, fin = t.plie.rfind("\n", 0, m.start()) + 1, titre.start() if titre else m.end() + _SECTION
            lues = _variantes(t, debut, fin) if citees is _VARIANTES else _prestations(t, debut, fin) or _listees(t, debut, fin)
            if citees is not _VARIANTES and (not lues or premiere):         # la liste d'un titre n'empêche pas le cahier d'un autre lot d'en avoir
                lues += [une for une in _des_cahiers(pieces) if not lues or une["lot"] not in {None, *(dite["lot"] for dite in lues)}]
            ecartee = bool(_ECARTE.search(t.plie, debut, fin))
            if citees is _CITEES and not ecartee:                # « dans le cas contraire, l'offre sera considérée comme irrégulière », au cahier commun
                for plus, source in _qui_imposent(p for p in pieces if est_commune(getattr(p, "related_lots", None))):
                    if plus:
                        return {"prestations": lues, "ecartee": True}, source
            return ({"prestations": lues, "ecartee": ecartee},
                    {"document": piece.file_name, "page": None, "excerpt": premiere or _sans_la_liste(phrase, citees)})
    return _imposees_ailleurs(pieces) if citees is _CITEES else (None, None)


def _imposees_ailleurs(pieces: list) -> tuple[Optional[dict], Optional[dict]]:
    """Le règlement les liste, et c'est le cahier commun ou le CCAP qui dit « doivent obligatoirement être chiffrées sous peine de nullité »."""
    lues, _ = _listees_au_reglement(pieces)
    ecartee, source = next(_qui_imposent(pieces if lues else ()), (False, None))
    return ({"prestations": lues, "ecartee": ecartee}, source) if source else (None, None)


def _qui_imposent(pieces: Iterable) -> Iterator[tuple[bool, dict]]:
    """Chaque phrase du CCAP ou d'un cahier qui impose de chiffrer les PSE : l'offre qui n'y répond pas est-elle écartée, et où c'est écrit."""
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if (getattr(piece, "type", "") or "") not in types_portant("ccap", "cctp") or not texte:
            continue
        t = Texte(texte)
        for m in islice(_CITEES.finditer(t.plie), _REGARDEES):
            if not _IMPOSE.search(t.plie, max(0, m.start() - 3 * _A_COTE), m.end() + 3 * _A_COTE):
                continue
            phrase = phrase_entiere(t, m.start(), m.end())[0]
            if _imposee(phrase, _CITEES):
                yield bool(_ECARTE.search(fond(phrase))), {"document": piece.file_name, "page": None, "excerpt": phrase[:_EXTRAIT]}


def _listees_au_reglement(pieces: Iterable) -> tuple[list[dict], Optional[dict]]:
    """Les PSE que le règlement énumère par leur numéro, et la liste."""
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if (getattr(piece, "type", "") or "") not in types_portant("rc") or not texte:
            continue
        t = Texte(texte)
        for m in islice(_LISTE_NUMEROTEE.finditer(t.plie), _REGARDEES):
            fin = derniere = m.end()
            suites = 0
            for ligne in t.lignes(m.end(), _TROP * (1 + _SUITES_D_UN_NOM)):
                suites = 0 if _LISTEE.match(ligne.plie) else suites + 1
                if suites > _SUITES_D_UN_NOM:
                    break
                fin, derniere = ligne.fin, derniere if suites else ligne.fin
            if lues := [une for une in _prestations(t, m.end(), fin) if une["nom"]]:
                debut = t.brut.rfind("\n", 0, m.start()) + 1
                return lues, {"document": piece.file_name, "page": None, "excerpt": " ".join(t.brut[debut:derniere].split())[:_EXTRAIT]}
    return [], None


def options_prevues(pieces: Iterable, lot: Optional[str] = None) -> tuple[Optional[dict], Optional[dict]]:
    """De même forme, pour les options que le règlement liste sans les imposer ; `libres` : il dit que l'offre vaut sans elles. De plusieurs
    passages, un par lot, la source est celui de ce lot."""
    pieces = list(pieces)
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if (getattr(piece, "type", "") or "") not in types_portant("rc") or not texte:
            continue
        t = Texte(texte)
        for m in islice(_OPTIONS.finditer(t.plie), _REGARDEES):
            lues, fin = _options(t, m.end() + 1)
            if lues:
                debut = t.brut.rfind("\n", 0, m.start()) + 1
                return ({"prestations": lues, "ecartee": False, "libres": bool(_VALABLE_SANS.search(t.plie, fin, fin + 3 * _A_COTE))},
                        {"document": piece.file_name, "page": None, "excerpt": " ".join(t.brut[debut:fin].split())[:_EXTRAIT]})
        if passages := _a_part(t):
            le_sien = next((phrase for phrase, lues in passages if lues[0]["lot"] in (None, lot)), passages[0][0])
            return ({"prestations": [une for _, lues in passages for une in lues], "ecartee": False, "libres": False},
                    {"document": piece.file_name, "page": None, "excerpt": le_sien[:_EXTRAIT]})
    lues, source = _listees_au_reglement(pieces)
    return ({"prestations": lues, "ecartee": False, "libres": False}, source) if lues else (None, None)


def _a_part(t: Texte) -> list[tuple[str, list[dict]]]:
    """Chaque demande de chiffrer des options à part, et les options qu'elle nomme, pour le lot de son titre (« 4.2 Pièces du lot 1 »)."""
    passages = []
    for m in islice(_CHIFFREES_A_PART.finditer(t.plie), _TROP):
        phrase = phrase_entiere(t, m.start(), m.end())[0]
        dite = _CHIFFREES_A_PART.search(fond(phrase))
        if not dite or _PLUS_TARD.search(fond(phrase)):
            continue
        suite = phrase[dite.end():].strip(" .;")
        parts = _ENTRE_OPTIONS.split(suite) if ":" in dite[0] else [suite]
        titre = next(iter(list(_TITRE.finditer(t.plie, max(0, m.start() - _SECTION), m.start()))[-1:]), None)
        lots = lots_cites(t.lignes(titre.start(), 1)[0].brut) if titre else []
        lues = [{"code": "Option", "nom": nom, "lot": f"lot{lots[0]}" if len(lots) == 1 else None}
                for part in parts if (nom := _nom(part, [], libre=True))]
        if lues:
            passages.append((phrase, lues))
    return passages


def dites_au_memoire(texte: str) -> Optional[str]:
    """La phrase qui demande au mémoire technique de traiter ces prestations ; None s'il n'y en a pas."""
    t = Texte(texte)
    for m in islice(_CITEES.finditer(t.plie), _REGARDEES):
        if "memoire" not in t.plie[max(0, m.start() - 3 * _A_COTE):m.end() + 3 * _A_COTE]:
            continue
        phrase = phrase_entiere(t, m.start(), m.end())[0]
        if (dite := _DITES_AU_MEMOIRE.search(fond(phrase))) and not _PAS_AU_MEMOIRE.search(dite[0]):
            return phrase
    return None


def noms(champ: Optional[dict], lot: Optional[str]) -> Optional[list[str]]:
    """« PSE 10-1 : Enrobés drainants », pour chacune de celles que le règlement impose à ce lot. None : il n'en impose qu'à d'autres."""
    siennes = (du_lot(champ, lot) or {}).get("value")
    if (champ or {}).get("value") and not siennes:
        return None
    return [" : ".join(dit for dit in (p.get("code"), p.get("nom")) if dit) for p in (siennes or {}).get("prestations") or []]


def _sous_un_titre(t: Texte, ligne) -> Optional[str]:
    """« PSE 01-01 : LOT 01 - Déconstruction », première ligne sous « 1.6. PSE imposées » ; None si ce n'est pas un titre, ou s'il ne liste rien."""
    if not _TITRE_QUI_IMPOSE.fullmatch(ligne.plie) or not _FIN_D_AVANT.search(t.plie, max(0, ligne.debut - _A_COTE), ligne.debut):
        return None
    dessous = next((l for l in t.lignes(ligne.fin + 1, _EXTRAIT) if l.plie.strip()), None)
    return dessous.brut.strip() if dessous and (_CODE.search(dessous.plie) or _VARIANTE_NOMMEE.match(dessous.plie)) else None


def _imposee(phrase: str, citees: re.Pattern) -> bool:
    """L'obligation est écrite à côté d'elles ; un tableau de garde (« PSE : définies par lot… Visite : obligatoire ») ne la dit pas."""
    dite = fond(phrase)
    if not _REPONDRE.search(dite) or _NIE.search(dite) or _SI_RETENUES.search(dite):
        return False
    citations = [m.span() for m in citees.finditer(dite)]
    obligations = [(a, b) for a, b in (m.span() for m in _IMPOSE.finditer(dite)) if not any(d <= a and b <= f for d, f in citations)]    # « exigées »
    return any(max(a - f, d - b) <= _A_COTE for d, f in citations for a, b in obligations)


def _sans_la_liste(phrase: str, citees: re.Pattern) -> str:
    """« …pour chacune des prestations supplémentaires suivantes : », sans la liste qui suit."""
    citee = citees.search(fond(phrase))
    deux_points = phrase.find(":", citee.end() if citee else 0)
    return phrase[:deux_points + 1] if deux_points >= 0 else phrase


def _prestations(t: Texte, debut: int, fin: int) -> list[dict]:
    """Chacune avec son lot : celui de sa ligne, sinon celui du titre au-dessus d'elle ; None quand rien ne le dit."""
    trouvees: dict[tuple, dict] = {}
    lot = None
    lignes = [ligne for ligne in t.lignes(debut, _SECTION) if ligne.debut < fin]
    for i, ligne in enumerate(lignes):
        code = _CODE.search(ligne.plie)
        if not code:
            if annonce := _LOT_ANNONCE.match(ligne.plie) or _numero_seul(lignes, i):
                lot = annonce[1]
            continue
        if en_tete := _LOT_EN_TETE.match(ligne.plie):
            lot = en_tete[1]
        sien = _LOT.search(ligne.plie)
        numero = sien[1] if sien else lot
        ecrit = str(int(code[1])) if code[1].isdigit() else code[1]
        cle = (ecrit, numero and int(numero))
        if cle not in trouvees and len(trouvees) < _TROP:
            nom = _nom(ligne.brut[code.end():], [suivante.brut.strip() for suivante in lignes[i + 1:i + 3]])
            trouvees[cle] = {"code": f"PSE {ecrit}", "nom": nom, "lot": f"lot{cle[1]}" if numero else None}
    return list(trouvees.values())


def _listees(t: Texte, debut: int, fin: int) -> list[dict]:
    """Celles que le règlement nomme sous chaque lot, sans les numéroter, au-dessus ou au-dessous de la phrase qui les impose. Un lot sans rien
    sous son nom en a une, qui ne se dit pas ici."""
    listes = [m for m in _LISTE_PAR_LOT.finditer(t.plie, max(0, debut - _SECTION // 2), fin)]
    if not listes:
        return []
    liste = min(listes, key=lambda m: abs(m.start() - debut))
    lues: list[dict] = []
    coupe = None                                     # le nom que la ligne suivante peut finir
    for ligne in t.lignes(liste.end(), _SECTION):
        if annonce := _LOT_ANNONCE.match(ligne.plie):
            lues.append({"code": "PSE", "nom": None, "lot": f"lot{int(annonce[1])}"})
            coupe = None
        elif puce := _PUCE.match(ligne.plie):
            nom = _SON_ARTICLE.sub("", ligne.brut[puce.end():].strip())
            une = {**lues[-1], "nom": nom}
            lues[-1:] = [une] if lues[-1]["nom"] is None else [lues[-1], une]
            coupe = une
        elif coupe and ligne.brut.strip() and suit(coupe["nom"], ligne.brut.strip(), pleine=False):
            coupe["nom"] += f" {ligne.brut.strip()}"
        elif ligne.brut.strip():
            break
    for une in lues:
        nom = (une["nom"] or "").rstrip(" .;,")
        une["nom"] = abreger(nom[:1].upper() + nom[1:], _NOM) or None
    return lues[:_TROP]


def _des_cahiers(pieces: list) -> list[dict]:
    """« L'ensemble des PSE définies dans le CCTP du lot » : celles que son cahier, sinon son tableau de prix, nomme et numérote en titre ; à
    défaut, celles qu'un article de son cahier réunit, ou qu'une phrase y demande."""
    trouvees: dict[tuple, dict] = {}
    for type_ in _CAHIERS:
        for piece in pieces:
            texte = getattr(piece, "extracted_text", None)
            if trouvees and type_ != _CAHIERS[0] or not texte or (getattr(piece, "type", "") or "") not in types_portant(type_):
                continue
            siens = [str(lot) for lot in getattr(piece, "related_lots", None) or []]
            lot = f"lot{siens[0]}" if len(siens) == 1 and siens[0][:1].isdigit() else None
            t = Texte(texte)
            for titre in islice(_AU_CAHIER.finditer(t.plie), _REGARDEES):
                ligne, *dessous = t.lignes(t.brut.rfind("\n", 0, titre.start("mot")) + 1, 3)
                annonce = _LOT_ANNONCE.match(t.plie, titre.end())              # « PSE 1 - LOT 02 : Préau », dans le cahier commun
                numero = t.brut[slice(*titre.span("n"))].upper() if titre["sigle"] else int(titre["n"])
                cle = (numero, f"lot{annonce[1]}" if annonce else lot)
                if cle in trouvees or len(trouvees) >= _TROP or any(map(ligne_de_sommaire, (ligne, *dessous[:1]))) or all(_SA_PAGE.search(l.plie) for l in (ligne, *dessous[:1])):
                    continue
                if nom := _nom(t.brut[titre.end():ligne.fin], [l.brut.strip() for l in takewhile(lambda l: not _NUMEROTEE.match(l.brut), dessous)], libre=True):
                    trouvees[cle] = {"code": f"{'Option' if titre['mot'].startswith('o') else 'PSE'} {cle[0]}", "nom": nom, "lot": cle[1]}
    return list(trouvees.values()) or _sans_numero(pieces)


def _sans_numero(pieces: list) -> list[dict]:
    """Les articles et les phrases du cahier de chaque lot, ou des pages de chaque lot dans un cahier qui les réunit tous. Quand ces pages ne
    disent pas leur lot, rien si plusieurs articles se les partagent : ceux d'un autre lot passeraient pour les siens."""
    lues: list[dict] = []
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if not texte or (getattr(piece, "type", "") or "") not in types_portant("cctp"):
            continue
        t = Texte(texte)
        articles = [m for m in islice(_ARTICLE_DES_PSE.finditer(t.plie), _REGARDEES) if not _au_sommaire(t, m.start("article"))]
        phrases = list(islice(_EN_PSE.finditer(t.plie), _REGARDEES))
        if not articles and not phrases:
            continue
        lot_de = _lot_de_chaque_place(piece, texte)
        if lot_de is None and len(articles) + len(phrases) > 1 and est_commune(getattr(piece, "related_lots", None)):
            continue
        servis = set()
        for m in articles:
            lot = lot_de(m.start()) if lot_de else None
            siennes = _de_l_article(t, m, lot)
            servis |= {lot} if siennes else set()
            lues += siennes
        for m in phrases:
            lot = lot_de(m.start()) if lot_de else None
            if lot not in servis and (nom := _nom_dans_la_phrase(t, m.end())):
                lues.append({"code": "PSE", "nom": nom, "lot": lot})
    return lues[:_TROP * 3]


def _lot_de_chaque_place(piece, texte: str) -> Optional[Callable[[int], Optional[str]]]:
    """De quel lot parle le cahier à cette place ; None si rien ne le dit."""
    siens = [str(lot) for lot in getattr(piece, "related_lots", None) or []]
    if len(siens) == 1 and siens[0][:1].isdigit() and siens[0].strip("0"):
        return lambda place: f"lot{siens[0]}"
    lots = lots_par_page(texte)
    if not any(lots):
        return None
    debuts = [0, *(m.end() for m in re.finditer(PAGE, texte))]
    return lambda place: (lot := lots[bisect_right(debuts, place) - 1]) and f"lot{lot}"


def _au_sommaire(t: Texte, place: int) -> bool:
    ligne, *dessous = t.lignes(t.brut.rfind("\n", 0, place) + 1, 2)
    return ligne_de_sommaire(ligne) or all(_SA_PAGE.search(l.plie) for l in (ligne, *dessous))


def _de_l_article(t: Texte, m: re.Match, lot: Optional[str]) -> list[dict]:
    """Ses sous-articles, jusqu'à l'article suivant ; lui-même quand son titre nomme la prestation."""
    article = m["article"]
    if m["nom"] is not None and (nom := _nom(t.brut[m.end():t.lignes(m.end(), 1)[0].fin], [], libre=True)):
        return [{"code": f"PSE {article}", "nom": nom, "lot": lot}]
    lues: dict[str, dict] = {}
    for titre in islice(_SOUS_ARTICLE.finditer(t.plie, m.end()), _REGARDEES):
        if not titre[1].startswith(f"{article}."):
            if "." in titre[1]:
                break
            continue                                                     # « 5 couches », « 20 mm » : une ligne du descriptif
        if titre[1].count(".") == article.count(".") + 1 and titre[1] not in lues:
            nom = _nom(t.brut[titre.end():t.lignes(titre.end(), 1)[0].fin], [], libre=True)
            if nom:
                lues[titre[1]] = {"code": f"PSE {titre[1]}", "nom": nom, "lot": lot}
    return list(lues.values())[:_TROP]


def _nom_dans_la_phrase(t: Texte, debut: int) -> Optional[str]:
    """« la fourniture et la pose de douches 90x90 » : ce que la phrase demande, sans son article."""
    fin = FIN_DE_PHRASE.search(t.plie, debut, debut + _EXTRAIT)
    dite = " ".join(t.brut[debut:fin.start() if fin else debut + _EXTRAIT].split())
    dite = _SON_ARTICLE.sub("", dite)
    return abreger(dite[:1].upper() + dite[1:], _NOM) if dite[:1].isalpha() else None


def _variantes(t: Texte, debut: int, fin: int) -> list[dict]:
    """« Variante exigée : garde-corps autoportant », « Variante n° 2 – Bardage bois » : chacune sur sa ligne, avec le lot écrit au-dessus d'elle."""
    trouvees: list[dict] = []
    lot = None
    lignes = [ligne for ligne in t.lignes(debut, _SECTION) if ligne.debut < fin]
    for i, ligne in enumerate(lignes):
        if annonce := _LOT_ANNONCE.match(ligne.plie):
            lot = annonce[1]
        elif nommee := _VARIANTE_NOMMEE.match(ligne.plie):
            nom = _nom(ligne.brut[nommee.end():], [suivante.brut.strip() for suivante in lignes[i + 1:i + 3]], libre=True)
            une = {"code": f"Variante {int(nommee[1])}" if nommee[1] else "Variante exigée", "nom": nom, "lot": f"lot{int(lot)}" if lot else None}
            if nom and une not in trouvees and len(trouvees) < _TROP:
                trouvees.append(une)
    return trouvees


def _options(t: Texte, debut: int) -> tuple[list[dict], int]:
    """Les lignes qui se suivent, chacune à son lot ou à son numéro d'option, et où elles finissent."""
    lues: list[dict] = []
    fin = debut
    for ligne in t.lignes(debut, _SECTION):
        une = _OPTION.match(ligne.plie)
        if len(lues) >= _TROP or not une or not (une["lot"] or une["n"]) or _PLUS_TARD.search(ligne.plie):
            break
        numero = une["n"] or une["rang"]
        lues.append({"code": f"Option {int(numero)}" if numero else "Option", "nom": _nom(ligne.brut[une.end():], [], libre=True),
                     "lot": f"lot{int(une['lot'])}" if une["lot"] else None})
        fin = ligne.fin
    return [une for une in lues if une["nom"]], fin


def _numero_seul(lignes: list, i: int) -> Optional[re.Match]:
    """« 03 », seul dans la colonne des lots ; au bord d'une page, c'est le numéro de la page."""
    seul = _LOT_SEUL.fullmatch(lignes[i].plie)
    return seul if seul and all(0 <= k < len(lignes) and lignes[k].plie.strip() for k in (i - 1, i + 1)) else None


def _nom(reste: str, dessous: list[str], libre: bool = False) -> Optional[str]:
    """« Étanchéité de l'ouvrage n° 2 » ; None quand la ligne ne fait que citer la prestation (« la PSE 3 du lot 3 »)."""
    nom = reste[_AVANT_LE_NOM.match(reste).end():].strip()
    if not nom[:1].isalpha() or not libre and reste.lstrip()[:1].islower() and not re.match(r"\s*lot\b", reste, re.I) and ":" not in reste[:4]:
        return None
    nom, colonne, _ = nom.partition("\t")              # « PSE 1-4 | Muret sur domaine privé | Réalisation des murets… » : son libellé, sans la description
    for ligne in () if colonne else dessous:
        if not ligne[:1].isalnum() or _LOT_SEUL.fullmatch(ligne) or _CODE.search(fond(ligne)) or re.search(r"\b[A-Z]$", nom) or not suit(nom, ligne, pleine=False):
            break
        nom = f"{nom} {ligne}"
    nom = _APRES_LE_NOM.sub("", _APRES_LE_NOM.sub("", " ".join(nom.split())))
    nom = nom.removesuffix('"') if nom.count('"') % 2 else nom          # « charpente de toiture" », fermé sans être ouvert
    return abreger(nom[:1].upper() + nom[1:], _NOM) or None


def du_lot(champ: Optional[dict], lot: Optional[str]) -> Optional[dict]:
    """Celles du lot ouvert, et celles dont le lot n'est pas dit ; aucune : le règlement n'impose rien à ce lot."""
    valeur = (champ or {}).get("value")
    if not valeur or not lot:
        return champ
    toutes = valeur.get("prestations") or []
    siennes = [p for p in toutes if p.get("lot") in (None, lot)]
    if toutes and not siennes:
        return {"value": None, "source": None}
    return {**champ, "value": {**valeur, "prestations": siennes}}
