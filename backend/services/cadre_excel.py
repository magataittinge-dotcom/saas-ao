"""Le cadre de réponse que l'acheteur donne dans un tableur (« CRT ») : une question par rangée, une case pour la réponse.

L'acheteur y attend le renvoi à la pièce, à la partie et aux pages qui répondent. Le plan du mémoire vient de ce cadre
(`parties_annoncees`) : chaque question se retrouve donc par son titre, et sa case reçoit le renvoi à la partie qui la traite. Ses
sous-titres disent ce qu'on y lit. Aucun appel à l'IA.

Tout le reste du classeur (textes, formules, mise en page, protection, macros) part tel que l'acheteur l'a fait : seul le XML des cases
remplies change. Un cadre qui refuse les renvois, ou qui ne dit pas les accepter, reste à remplir par l'entreprise (`renvois_admis`).
Pur : ni base, ni réseau."""
from __future__ import annotations

import io
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from math import ceil
from typing import Any, NamedTuple
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from lxml import etree

from services import memoire_markdown as md
from services.cadre_rempli import CHAMPS, CadreIllisible, CadreInadapte, cle_de, se_signe
from services.garde_archives import MO, controler_cadre
from services.listes_texte import fond
from services.marque_ia import marquer_classeur
from services.structure_memoire import Section, chapitres_du_memoire, texte_de, texte_utile
from services.texte_libre import abreger, sans_controles

EXTENSIONS = (".xlsx", ".xlsm")
Pages = tuple[int, int]             # la première et la dernière d'une partie du mémoire

_DECOMPRESSE_MAX = 40 * MO
_CASES_MAX = 400_000                           # lues dans un classeur, ses plages comprises
_RANGEES_MAX, _COLONNES_MAX = 3000, 60          # un cadre fait une ou deux pages ; au-delà, ce n'en est pas un
_AVANT, _AUTOUR = 20, 45                        # lettres autour d'un titre dans sa case : son numéro, ses points
_LARGEUR_MIN = 12                               # d'une case vide où une réponse tient, en caractères
_POINTS_MAX, _POINT_LONG = 14, 90
_HAUTEUR_MAX = 409                              # celle d'une rangée, en points (limite du format)
_LIENS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

# ─── Le cadre accepte-t-il un renvoi ? ────────────────────────────────────────

_RENVOI = r"renvo(?:i|is|yer|ie|ient|yant)\b"
_PAGES = r"(?:numeros?|n[°o]s?)(?: de| des)?(?: la| les)? ?pages?\b|\bpages? (?:du|de la|de son|de votre) (?:memoire|offre|note|document|annexe)"
_ADMIS = re.compile(rf"\b{_RENVOI}|\b(?:{_PAGES})|\breferences? (?:precises? )?(?:du|au|dans le) memoire\b")
_NON = (r"non remplie?s?\b|non conforme|irreguli|irrecevable|eliminat|rejete|ecartee?s?\b|interdit|proscri|exclu|(?:pas|non|ni) (?:\w+ ){0,2}"
        r"(?:accept|admis|pris|autoris|tolere|analys|lu\b|lus\b|not[ee])|ne (?:sera|seront|saura|sauraient|peut|peuvent|doit|doivent)\b")
_REFUSE = re.compile(rf"\b{_RENVOI}[^.;]{{0,160}}(?:{_NON})|\b(?:aucun|sans|pas de|eviter les?|ni) {_RENVOI}|\bne pas {_RENVOI}")


def renvois_admis(cadre: str | None, *reglement: str | None) -> bool:
    """Le cadre dit qu'on peut y répondre par un renvoi au mémoire, et rien, dans le règlement non plus, ne le refuse."""
    lu = _norme(cadre)
    return bool(_ADMIS.search(lu)) and not any(_REFUSE.search(texte) for texte in (lu, *map(_norme, reglement)))


def _norme(texte: str | None) -> str:
    return re.sub(r"\s+", " ", fond(texte or ""))


# ─── Remplir ────────────────────────────────────────────────────

def remplir(cadre: bytes, contenu: dict[str, Any], *, libelles: dict[str, str], lot: str | None, candidat: Sequence[tuple[str, str]],
            memoire: str, pages: dict[str, Pages]) -> bytes:
    """Le classeur de l'acheteur, rempli. `libelles` : le titre entier de chaque chapitre du cadre, par son identifiant dans le plan ;
    `memoire` : le nom du fichier remis ; `pages` : celles de chaque partie, par son titre (`docx_sommaire.pages_des_parties`), vide quand
    le mémoire part en Word."""
    classeur = _Classeur(cadre)
    lecture = _placer(classeur, contenu, libelles, lot)
    for feuille, debut in lecture.debuts.items():
        _se_nommer(classeur, feuille, debut, dict(candidat), lot)
    for place in lecture.places:
        classeur.ecrire(place.feuille, place.case, _reponse(place, contenu, memoire, pages), reponse=True)
    return classeur.enregistrer()


def parties_du_memoire(contenu: dict[str, Any]) -> list[str]:
    """Les titres du mémoire dont `remplir` veut les pages, dans l'ordre du document."""
    return [titre for c in chapitres_du_memoire(contenu) for titre in (c.titre, *(s.intitule for s in c.sections)) if titre]


def verifier(cadre: bytes, contenu: dict[str, Any], *, libelles: dict[str, str], lot: str | None) -> tuple[int, list[str]]:
    """(les questions que le mémoire remplit, celles qui restent à l'entreprise). Rien n'est écrit ; lève la même erreur que `remplir`."""
    lecture = _placer(_Classeur(cadre), contenu, libelles, lot)
    return len(lecture.places), _restantes(lecture)


# ─── Lire le classeur ─────────────────────────────────────────────────────

@dataclass
class _Case:
    rangee: int
    colonne: int
    texte: str
    fin: int                    # sa dernière colonne, fusionnée ou non
    el: Any = None              # sa balise ; None : elle n'est pas écrite dans le fichier
    formule: bool = False
    choix: bool = False         # une liste où l'entreprise choisit

    @property
    def fermee(self) -> bool:
        """On n'y écrit pas une phrase."""
        return self.formule or self.choix

    @property
    def cle(self) -> str:
        return cle_de(self.texte)

    @property
    def vide(self) -> bool:
        return not self.cle and not self.fermee

    @property
    def a_completer(self) -> bool:
        return not self.fermee and bool(_A_COMPLETER.match(self.cle))


@dataclass(eq=False)
class _Feuille:
    chemin: str
    racine: Any
    rangees: dict[int, list[_Case]]
    largeurs: dict[int, float]
    defaut: float

    def largeur(self, case: _Case) -> float:
        return sum(self.largeurs.get(c, self.defaut) for c in range(case.colonne, case.fin + 1))


@dataclass(eq=False)
class _Place:
    feuille: _Feuille
    case: _Case
    question: _Case
    chapitre: str                                               # le titre du chapitre
    sections: list[Section] = field(default_factory=list)       # celles qui répondent à la question
    aussi: list[tuple[Section, str]] = field(default_factory=list)      # celles que le cadre ne demande pas, dites ici, et leur chapitre


class _Lecture(NamedTuple):
    places: list[_Place]
    debuts: dict[_Feuille, int]             # la rangée de la première question de chaque onglet : au-dessus, l'en-tête
    repondus: set[tuple[int, int]]          # les chapitres dont une partie a sa réponse : leur propre rangée n'en attend pas


# « A COMPLETER PAR LE CANDIDAT », « à remplir », « Réponse du candidat », « Page : »
_A_COMPLETER = re.compile(r"(?:partie )?(?:a |zone a )?(?:completer|remplir|renseigner|preciser)\b.{0,60}$"
                          r"|(?:votre |vos )?reponses? (?:du |de l |de la )?(?:candidat|soumissionnaire|entreprise)$|(?:voir )?(?:memoire )?(?:pages?|p)(?: n)?$")
_POUR_REPONDRE = re.compile(r"\b(?:reponses?|candidat|soumissionnaire|entreprise|renvois?|references? (?:au|du) memoire|pages?|commentaires?|"
                            r"justificati\w+|descripti\w+|propositions?|precisions?)\b")
_A_L_ACHETEUR = re.compile(r"\b(?:notes?|notation|points?|pts|baremes?|ponderations?|coefficients?|poids|analyses?|appreciations?|avis|reserves?|"
                           r"controles?|acheteur|maitre d ouvrage|maitre d oeuvre|administration|max|maxi|maximum)\b")
_LOT = re.compile(r"\blots? ?(?:n|no|numero)? ?0*(\d+)\b")


class _Classeur:
    def __init__(self, octets: bytes):
        try:
            controler_cadre(octets, _DECOMPRESSE_MAX)
            with ZipFile(io.BytesIO(octets)) as z:
                self._noms = [i.filename for i in z.infolist()]
                self._parties = {nom: z.read(nom) for nom in self._noms}
            self._textes = self._lire_les_textes()
            self._vues = 0
            self.feuilles = [(nom, self._feuille(chemin)) for nom, chemin in self._visibles()]
            self._styles = _xml(self._parties["xl/styles.xml"])
        except (ValueError, KeyError, OSError, BadZipFile, etree.XMLSyntaxError, StopIteration) as exc:
            raise CadreIllisible(type(exc).__name__) from exc
        self._formats: dict[tuple, int] = {}
        self._ecrites: set[str] = set()

    def _visibles(self) -> list[tuple[str, str]]:
        """(nom, chemin) de chaque onglet que l'acheteur montre."""
        liens = {lien.get("Id"): lien.get("Target") for lien in _xml(self._parties["xl/_rels/workbook.xml.rels"])}
        feuilles = []
        for f in _xml(self._parties["xl/workbook.xml"]).iter("{*}sheet"):
            cible = liens[f.get(f"{{{_LIENS}}}id")]
            chemin = cible.lstrip("/") if cible.startswith("/") else f"xl/{cible}"
            if f.get("state", "visible") == "visible" and "worksheets/" in chemin:
                feuilles.append((f.get("name", ""), chemin))
        return feuilles

    def _lire_les_textes(self) -> list[str]:
        partages = self._parties.get("xl/sharedStrings.xml")
        return [_texte(si) for si in _xml(partages).findall("{*}si")] if partages else []

    def _compter(self, cases: int) -> None:
        self._vues += cases
        if self._vues > _CASES_MAX:
            raise CadreInadapte("classeur trop long")

    def _cases(self, etendue: tuple[int, int, int, int]) -> Iterator[tuple[int, int]]:
        """(rangée, colonne) de chaque case d'une plage, jusqu'au bord de ce qui se lit."""
        c1, r1, c2, r2 = etendue
        rangees, colonnes = range(r1, min(r2, _RANGEES_MAX) + 1), range(c1, min(c2, _COLONNES_MAX) + 1)
        self._compter(1 + len(rangees) * len(colonnes))
        return ((r, c) for r in rangees for c in colonnes)

    def _feuille(self, chemin: str) -> _Feuille:
        racine = _xml(self._parties[chemin])
        fusions, couvertes = {}, set()
        for f in racine.iter("{*}mergeCell"):
            c1, r1, c2, r2 = _etendue(f.get("ref"))
            if (c2 - c1 + 1) * (r2 - r1 + 1) <= _RANGEES_MAX:
                fusions[r1, c1] = c2
                couvertes.update(set(self._cases((c1, r1, c2, r2))) - {(r1, c1)})
        choix = {case for v in racine.iter("{*}dataValidation") if v.get("type") == "list" for plage in (v.get("sqref") or "").split()
                 for case in self._cases(_etendue(plage))}
        rangees: dict[int, list[_Case]] = {}
        r = 0
        for ligne in racine.find("{*}sheetData").findall("{*}row"):
            r = int(ligne.get("r") or r + 1)
            if r > _RANGEES_MAX:
                raise CadreInadapte("classeur trop long")
            c, cases = 0, []
            for el in ligne.findall("{*}c"):
                self._compter(1)
                c = _position(el.get("r"))[0] if el.get("r") else c + 1
                if c > _COLONNES_MAX or (r, c) in couvertes:
                    continue
                cases.append(_Case(r, c, self._valeur(el), fusions.get((r, c), c), el, el.find("{*}f") is not None, (r, c) in choix))
            if cases and ligne.get("hidden") not in ("1", "true"):
                rangees[r] = cases
        largeurs = {}
        for col in racine.iter("{*}col"):
            for n in range(int(col.get("min")), min(int(col.get("max")), _COLONNES_MAX) + 1):
                largeurs[n] = 0.0 if col.get("hidden") in ("1", "true") else float(col.get("width") or 9)
        format_ = racine.find("{*}sheetFormatPr")
        return _Feuille(chemin, racine, rangees, largeurs, float(format_.get("defaultColWidth") or 9) if format_ is not None else 9.0)

    def _valeur(self, el) -> str:
        if el.get("t") == "inlineStr":
            return _texte(el)
        valeur = el.findtext("{*}v") or ""
        return self._textes[int(valeur)] if el.get("t") == "s" and valeur else valeur

    # ── Écrire ──

    def ecrire(self, feuille: _Feuille, case: _Case, texte: str, *, reponse: bool = False) -> None:
        """Ce texte dans cette case, à la ligne au bord de sa colonne ; sa rangée prend la hauteur qu'il faut pour le lire en entier."""
        el = case.el
        for enfant in list(el):
            el.remove(enfant)
        el.set("t", "inlineStr")
        el.attrib.pop("cm", None)
        el.set("s", str(self._format(int(el.get("s") or 0), case.a_completer, reponse)))
        t = etree.SubElement(etree.SubElement(el, _balise(el, "is")), _balise(el, "t"))
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t.text = sans_controles(texte)
        taille = self._taille(int(el.get("s")))
        par_ligne = max(feuille.largeur(case) * 11 / taille, 4)
        lignes = sum(max(ceil(len(ligne) / par_ligne), 1) for ligne in texte.split("\n"))
        rangee = el.getparent()
        voulue = min(lignes * taille * 1.35 + 6, _HAUTEUR_MAX)
        if voulue > float(rangee.get("ht") or 0):
            rangee.set("ht", f"{voulue:.1f}")
            rangee.set("customHeight", "1")
        case.texte = texte
        self._ecrites.add(feuille.chemin)

    def _format(self, style: int, a_completer: bool, reponse: bool) -> int:
        """Le format de l'acheteur, qui passe à la ligne au bord de la case ; une réponse s'y lit à gauche, et sans le rouge ni le gras de
        « à compléter »."""
        demande = (style, a_completer, reponse)
        if demande not in self._formats:
            formats = self._styles.find("{*}cellXfs")
            xf = etree.fromstring(etree.tostring(formats[style]))
            alignement = xf.find("{*}alignment")
            if alignement is None:
                alignement = etree.Element(_balise(xf, "alignment"))
                xf.insert(0, alignement)
            alignement.set("wrapText", "1")
            alignement.attrib.pop("shrinkToFit", None)
            if reponse:
                alignement.set("horizontal", "left")
                alignement.set("indent", "1")
            xf.set("applyAlignment", "1")
            if a_completer:
                xf.set("fontId", str(self._encre_simple(int(xf.get("fontId") or 0))))
                xf.set("applyFont", "1")
            self._formats[demande] = _ajouter(formats, xf)
        return self._formats[demande]

    def _encre_simple(self, police: int) -> int:
        polices = self._styles.find("{*}fonts")
        copie = etree.fromstring(etree.tostring(polices[police]))
        for el in list(copie):
            couleur = etree.QName(el).localname == "color" and (el.get("rgb") or "").upper()[-6:] != "FFFFFF" and el.get("theme") != "0"
            if couleur or etree.QName(el).localname in ("b", "i", "u"):
                copie.remove(el)
        return _ajouter(polices, copie)

    def _taille(self, style: int) -> float:
        polices = self._styles.find("{*}fonts")
        numero = int(self._styles.find("{*}cellXfs")[style].get("fontId") or 0)
        taille = polices[numero].find("{*}sz") if polices is not None and numero < len(polices) else None
        return min(max(float(taille.get("val")), 6), 40) if taille is not None else 11.0

    def enregistrer(self) -> bytes:
        for _, feuille in self.feuilles:
            if feuille.chemin in self._ecrites:
                self._parties[feuille.chemin] = _octets(feuille.racine)
        self._parties["xl/styles.xml"] = _octets(self._styles)
        parties = marquer_classeur(self._parties)
        sortie = io.BytesIO()
        with ZipFile(sortie, "w", ZIP_DEFLATED) as z:
            for nom in [*self._noms, *(n for n in parties if n not in self._parties)]:
                z.writestr(nom, parties[nom])
        return sortie.getvalue()


def _xml(octets: bytes):
    return etree.fromstring(octets, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))


def _octets(racine) -> bytes:
    return etree.tostring(racine, xml_declaration=True, encoding="UTF-8", standalone=True)


def _ajouter(liste, el) -> int:
    """Un format ou une police de plus ; son rang."""
    liste.append(el)
    liste.set("count", str(len(liste)))
    return len(liste) - 1


def _balise(el, nom: str) -> str:
    return f"{{{etree.QName(el).namespace}}}{nom}"


def _texte(el) -> str:
    return "".join(t.text or "" for t in el.iter("{*}t") if etree.QName(t.getparent()).localname != "rPh")


def _position(ref: str) -> tuple[int, int]:
    """« C12 » → (3, 12)."""
    lettres, chiffres = re.fullmatch(r"\$?([A-Z]{1,3})\$?(\d{1,7})", ref).groups()
    colonne = 0
    for lettre in lettres:
        colonne = colonne * 26 + ord(lettre) - 64
    return colonne, int(chiffres)


def _etendue(plage: str) -> tuple[int, int, int, int]:
    """« C4:G4 » → (3, 4, 7, 4). Une colonne entière (« C:C ») : toutes ses rangées."""
    debut, _, fin = plage.partition(":")
    debut, fin = (f"{b}{n}" if b.isalpha() else b for b, n in ((debut, 1), (fin or debut, _RANGEES_MAX)))
    return *_position(debut), *_position(fin)


# ─── Trouver les cases ─────────────────────────────────────────────────────

def _placer(classeur: _Classeur, contenu, libelles: dict[str, str], lot: str | None) -> _Lecture:
    rangees = [(feuille, r) for feuille in _du_lot(classeur, lot) for r in sorted(feuille.rangees)]
    voulus = _titres(contenu, libelles)
    trouves = _reperer(rangees, voulus)
    if not trouves:
        raise CadreInadapte("aucune question du cadre n'est dans le mémoire")
    questions = {(id(f), q.rangee) for f, q in trouves.values()}
    places: list[_Place] = []
    en_attente: list[tuple[Section, str]] = []
    repondus: set[tuple[int, int]] = set()
    for chapitre, sections in voulus:
        siennes = _places_du_chapitre(chapitre, sections, trouves, questions)
        if siennes and chapitre in trouves:
            repondus.add((id(trouves[chapitre][0]), trouves[chapitre][1].rangee))
        for section, _ in sections:
            place = next((p for p in siennes if section in p.sections), None)
            if place is not None:
                place.aussi += en_attente
                en_attente = []
                places += [place] if place not in places else []
            elif places:                            # avec la réponse qui la précède
                places[-1].aussi.append((section, chapitre.titre))
            else:
                en_attente.append((section, chapitre.titre))
    if not places:
        raise CadreInadapte("aucune case pour répondre")
    debuts: dict[_Feuille, int] = {}
    for feuille, question in trouves.values():
        debuts[feuille] = min(question.rangee, debuts.get(feuille, question.rangee))
    return _Lecture(places, debuts, repondus)


def _du_lot(classeur: _Classeur, lot: str | None) -> list[_Feuille]:
    """Les onglets de ce lot, à défaut ceux qui n'en nomment aucun."""
    numero = next(iter(_LOT.findall(cle_de(lot or ""))), None)
    par_lot = [(set(_LOT.findall(cle_de(nom))), feuille) for nom, feuille in classeur.feuilles]
    return [f for lots, f in par_lot if numero in lots] or [f for lots, f in par_lot if not lots]


@dataclass(frozen=True)
class _Chapitre:
    titre: str
    cle: str


def _titres(contenu, libelles: dict[str, str]) -> list[tuple[_Chapitre, list[tuple[Section, str]]]]:
    """Les chapitres de l'acheteur, et leurs parties rédigées, chacun avec le titre à retrouver dans le cadre."""
    voulus = []
    for chapitre in chapitres_du_memoire(contenu):
        ecrites = [s for s in chapitre.sections if texte_utile(texte_de(contenu, s))]
        if ecrites and not chapitre.habituel:
            titre = libelles.get(chapitre.id) or chapitre.titre.partition(". ")[2]
            voulus.append((_Chapitre(chapitre.titre, cle_de(titre)), [(s, cle_de(s.intitule.partition(" ")[2])) for s in ecrites]))
    if not voulus:
        raise CadreInadapte("le mémoire ne suit pas le plan de l'acheteur")
    return voulus


def _reperer(rangees: list[tuple[_Feuille, int]], voulus) -> dict[Any, tuple[_Feuille, _Case]]:
    """Où le cadre écrit chaque titre, dans l'ordre ; cherchés de la fin vers le début, comme dans un Word (`cadre_rempli`) : la grille
    des critères redit parfois les questions avant les rangées à remplir."""
    trouves: dict[Any, tuple[_Feuille, _Case]] = {}
    fin = len(rangees)
    for objet, cle in reversed([v for chapitre, sections in voulus for v in ((chapitre, chapitre.cle), *((s, c) for s, c in sections if c))]):
        for dit in (_est_le_titre, _commence_par):
            lieu = next(((i, case) for i in range(fin - 1, -1, -1) for case in rangees[i][0].rangees[rangees[i][1]] if dit(cle, case.cle)), None)
            if lieu:
                fin, trouves[objet] = lieu[0], (rangees[lieu[0]][0], lieu[1])
                break
    return trouves


def _est_le_titre(cle: str, texte: str) -> bool:
    return _commence_par(cle, texte) and len(texte) - len(cle) <= _AUTOUR


def _commence_par(cle: str, texte: str) -> bool:
    """« 1.1 Méthodologie : décrire les phases… » : la question commence par le titre de la partie."""
    return bool(cle) and 0 <= f" {texte} ".find(f" {cle} ") <= _AVANT


def _places_du_chapitre(chapitre: _Chapitre, sections, trouves, questions) -> list[_Place]:
    """La case de chaque partie que le cadre demande ; sans aucune, celle du chapitre, qui répond pour toutes."""
    places = []
    for section, _ in sections:
        if section in trouves:
            feuille, question = trouves[section]
            if case := _case_de_reponse(feuille, question, questions):
                places.append(_Place(feuille, case, question, chapitre.titre, [section]))
    if not places and chapitre in trouves:
        feuille, question = trouves[chapitre]
        if case := _case_de_reponse(feuille, question, questions):
            places.append(_Place(feuille, case, question, chapitre.titre, [s for s, _ in sections]))
    return places


def _case_de_reponse(feuille: _Feuille, question: _Case, questions: set) -> _Case | None:
    """À droite de la question ; sinon dans la rangée du dessous, si l'acheteur l'a laissée pour répondre."""
    a_droite = [c for c in feuille.rangees[question.rangee] if c.colonne > question.fin]
    if case := _la_meilleure(feuille, a_droite):
        return case
    dessous = feuille.rangees.get(question.rangee + 1, [])
    libre = dessous and (id(feuille), question.rangee + 1) not in questions and all(c.vide or c.a_completer for c in dessous)
    return _la_meilleure(feuille, dessous) if libre else None


def _la_meilleure(feuille: _Feuille, cases: Iterable[_Case]) -> _Case | None:
    """La case que l'acheteur dit à compléter ; sinon une case vide, sous l'en-tête d'une réponse, jamais sous celui d'une note."""
    vues = []
    for case in cases:
        if not (case.vide or case.a_completer):
            continue
        en_tete = _en_tete(feuille, case)
        repond, largeur = bool(_POUR_REPONDRE.search(en_tete)), feuille.largeur(case)
        if case.a_completer or (largeur >= _LARGEUR_MIN and (repond or not _A_L_ACHETEUR.search(en_tete))):
            vues.append((case.a_completer, repond, largeur, -case.colonne, case))
    return max(vues, key=lambda v: v[:4])[-1] if vues else None


def _en_tete(feuille: _Feuille, case: _Case) -> str:
    """L'en-tête de sa colonne : le texte le plus proche au-dessus, dans une rangée qui en a plusieurs."""
    for r in sorted((r for r in feuille.rangees if r < case.rangee), reverse=True):
        rangee = feuille.rangees[r]
        dessus = next((c for c in rangee if c.colonne <= case.colonne <= c.fin and c.cle and not c.a_completer), None)
        if dessus is not None and dessus.fin - dessus.colonne <= case.fin - case.colonne and sum(bool(c.cle) for c in rangee) > 1:
            return dessus.cle
        if dessus is None and any(_POUR_REPONDRE.fullmatch(c.cle) for c in rangee):
            return ""
    return ""


def _restantes(lecture: _Lecture) -> list[str]:
    """Les questions sans réponse : une case « à compléter », ou vide dans la colonne des réponses, que le mémoire ne remplit pas."""
    prises = {id(p.case) for p in lecture.places}
    restantes = []
    for feuille, debut in lecture.debuts.items():
        colonnes = {(p.question.colonne, p.case.colonne) for p in lecture.places if p.feuille is feuille and p.case.rangee == p.question.rangee}
        for r in sorted(r for r in feuille.rangees if r >= debut):
            cases = feuille.rangees[r]
            if any(id(c) in prises for c in cases) or any(se_signe(c.cle) for c in cases if c.cle):
                continue
            attend = next((c for c in cases if c.a_completer), None)
            for col_question, col_reponse in sorted(colonnes):
                if attend is None and (id(feuille), r) not in lecture.repondus and any(c.colonne == col_question and c.cle for c in cases):
                    attend = next((c for c in cases if c.colonne == col_reponse and not c.cle and not c.formule), None)
            if attend is not None:
                restantes.append(abreger(" ".join(" ".join(c.texte.split()) for c in cases if c.cle and c is not attend) or attend.texte, 90))
    return restantes


# ─── Ce qui s'y écrit ─────────────────────────────────────────────────────

def _reponse(place: _Place, contenu, memoire: str, pages: dict[str, Pages]) -> str:
    """« Voir le mémoire technique, fichier « 03_Memoire_technique.pdf », partie 1.1, pages 3 à 7. » puis ce qui y est traité."""
    if len(place.sections) == 1:
        [section] = place.sections
        ou = _ou(section, place.chapitre, pages, avec_titre=False)
        points = _sous_titres(texte_de(contenu, section))
    else:
        ou = f"partie {place.chapitre.partition('. ')[0]}{_dites(pages.get(place.chapitre))}"
        points = [s.intitule or place.chapitre for s in place.sections]
    lignes = [f"Voir le mémoire technique, fichier « {memoire} », {ou}."]
    if points:
        annonce = "Points traités" if len(points) <= _POINTS_MAX else "Principaux points traités"
        lignes.append(f"{annonce} : {' ; '.join(abreger(p, _POINT_LONG) for p in points[:_POINTS_MAX])}.")
    if place.aussi:
        lignes.append(f"Voir aussi : {' ; '.join(_ou(section, chapitre, pages, avec_titre=True) for section, chapitre in place.aussi)}.")
    return "\n".join(lignes)


def _ou(section: Section, chapitre: str, pages: dict[str, Pages], *, avec_titre: bool) -> str:
    numero, _, titre = section.intitule.partition(" ") if section.intitule else chapitre.partition(". ")
    dit = f"partie {numero.rstrip('.')}" + (f" « {titre} »" if avec_titre else "")
    return dit + _dites(pages.get(section.intitule or chapitre))


def _dites(pages: Pages | None) -> str:
    if pages is None:
        return ""
    debut, fin = pages
    return f", page {debut}" if debut == fin else f", pages {debut} {'et' if fin == debut + 1 else 'à'} {fin}"


def _sous_titres(texte: str) -> list[str]:
    titres = [(b.niveau, "".join(s.texte for s in b.segments).strip(" :.")) for b in md.analyser(texte) if isinstance(b, md.Titre)]
    premier = min((niveau for niveau, _ in titres), default=0)
    return [t for niveau, t in titres if niveau == premier and t]


def _se_nommer(classeur: _Classeur, feuille: _Feuille, debut: int, candidat: dict[str, str], lot: str | None) -> None:
    """« Candidat : », « Lot n° »… au-dessus des questions, dans la case d'à côté, à défaut dans la même."""
    numero, _, intitule = (lot or "").partition(" — ")
    valeurs = {**candidat, "lot": re.sub(r"(?i)^lot\s*", "", numero), "intitule": intitule or numero}
    for r in sorted(r for r in feuille.rangees if r < debut):
        cases = feuille.rangees[r]
        for case, suivante in zip(cases, [*cases[1:], None]):
            valeur = next((valeurs.get(champ) for champ, motif in CHAMPS if motif.match(case.cle)), None)
            if not valeur:
                continue
            if suivante is not None and (suivante.vide or suivante.a_completer):
                classeur.ecrire(feuille, suivante, valeur)
            elif case.texte.rstrip(" ._…\u00a0").endswith(":") and not case.fermee:
                classeur.ecrire(feuille, case, f"{case.texte.rstrip(' ._…')} {valeur}")

