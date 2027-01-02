"""Le mémoire écrit dans le Word de l'acheteur : son cadre de mémoire, rempli.

Un règlement peut écarter une offre dont le cadre n'est pas rempli, ou qui renvoie à un mémoire à part (vu : « le renvoi des paragraphes à
un mémoire technique en annexe sera considéré comme non rempli »). Le plan du mémoire vient de ce cadre (`parties_annoncees`) : chaque
partie se retrouve donc dans le fichier par son titre, et son texte s'écrit à la place que l'acheteur lui laisse :

- la cellule vide d'un tableau (« [À compléter par l'entreprise] » compte comme vide), ou l'encadré vide qui suit le titre ;
- sinon une rangée de plus, sur toute la largeur du tableau, après ses consignes ;
- sinon à la suite des consignes, avant le titre suivant.

Rien de ce que l'acheteur a écrit n'est retiré ni changé ; seules les lignes vides laissées pour écrire s'en vont. Un chapitre du plan
que le cadre n'a pas (`CadreInadapte`) : le mémoire garde sa mise en page habituelle, et l'écran le dit. Pur : ni base, ni réseau."""
from __future__ import annotations

import io
import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from itertools import chain, islice, pairwise, takewhile
from operator import attrgetter
from typing import Any
from zipfile import BadZipFile

from docx import Document
from docx.exceptions import PythonDocxError
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.exceptions import OpcError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, Twips
from lxml.etree import XMLSyntaxError

from services import cases_word
from services import docx_exporter as exporteur
from services import memoire_markdown as md
from services.cadre_bordures import en_cases
from services.cadre_questions import en_rangees
from services.colonnes_cadre import cellules as _cellules
from services.caracteres import HABITUELS, Caracteres
from services.colonnes_cadre import colonnes as _colonnes
from services.colonnes_cadre import donner_de_la_place
from services.colonnes_cadre import entier as _entier
from services.docx_greffe import Greffe
from services.garde_archives import MO, controler_cadre
from services.listes_texte import (
    INTITULE_MAX, a_remplir, en_capitales, est_une_note, fond, intitule_de_groupe, invite_a_ecrire, places_a_remplir, reperes as reperes_de,
    titre_et_consigne,
)
from services.marque_ia import marquer_word
from services.memoire_criteres import _racines_precises
from services.parties_annoncees import sans_ses_points
from services.renvois_memoire import dans_le_memoire, numeros_de
from services.structure_memoire import Chapitre, Section, chapitre_de, chapitres_du_memoire, parties_suivies, texte_de
from services.texte_libre import sans_controles
from services.word_conforme import enregistrer

_P, _TBL, _TR, _TC, _T, _SECT, _TAB = (qn(f"w:{nom}") for nom in ("p", "tbl", "tr", "tc", "t", "sectPr", "tab"))
# Ce qu'un paragraphe sans texte peut montrer : un dessin, une zone de texte, un champ, une case à cocher
_MONTRE = tuple(qn(f"w:{nom}") for nom in ("drawing", "pict", "object", "sdt", "fldChar", "sym")) + (
    "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent",)
_MARQUES = frozenset(qn(f"w:{nom}") for nom in ("rStyle", "i", "iCs", "color", "highlight", "shd"))
_LARGE = 0.35               # part de la largeur du tableau à partir de laquelle une cellule vide attend un texte, pas un numéro
_NOMMEE = 0.15              # de même, quand la tête de la colonne dit que l'entreprise y répond
_LA_NOTRE = re.compile(r"\b(?:reponses?|developpes? par|(?:par|du) (?:le )?(?:candidat|soumissionnaire|titulaire)|(?:par |de )l entreprise)\b")
_AUTOUR = 45                # lettres de plus, au plus, sur la ligne d'un titre : son numéro, ses points
_COUPE = 50                 # lettres d'un titre que le mémoire a raccourci : le cadre peut le continuer aussi loin qu'il veut
_EN_TETE = 35               # de même, d'une ligne qui commence par lui
_AVANT = 20                 # dont celles qui le précèdent
_VIDES_POUR_ECRIRE = 2      # lignes vides de suite qui font une place
_POINTILLES = 300           # points de suite, deux lignes environ : une place pour écrire, pas un champ
_DECOMPRESSE_MAX = 60 * MO  # ses images comprises ; un cadre fait quelques pages
_LIGNES_MAX = 5000          # paragraphes et rangées
_RESTE_MAX = 90             # lettres d'un champ que l'entreprise complétera elle-même, tel que l'écran le nomme
_BREF = 60                  # mots d'un préambule qui se passe de titre
_CONSIGNES = 12             # paragraphes, au plus, tenus sur la page de leur réponse
AIR = 12                   # points entre une réponse et le titre suivant, quand l'acheteur n'a pas laissé de ligne vide
CI_DESSOUS = "Voir ci-dessous"      # dans la case trop étroite pour la réponse
CI_DESSUS = "Voir ci-dessus"        # dans le second encadré d'un même titre, quand rien de la réponse ne lui revient en propre
SOUS_LA_CASE = 6            # points entre cette case et elle
_RENVOI = 1400              # vingtièmes de point : « Voir ci-dessous » sur une ligne, marges comprises
_MARGES_CELLULE = 216       # vingtièmes de point, des deux côtés d'une cellule quand le tableau n'en dit rien
_LETTRE = 110               # vingtièmes de point : la largeur d'une lettre, en corps 11
# Une ligne faite de ces mots seulement se signe : « Date et signature du candidat », « Cachet de l'entreprise »
_SIGNER = frozenset("date signature cachet tampon approuve signataire".split())
_BLANC = re.compile(r"(?P<libelle>[^:]{3,90}?)\s*:\s*[._…]{3,}\s*")
_VALEUR = 60                   # lettres d'une valeur qui tient sur la ligne laissée pour elle
_AUTOUR_DE_SIGNER = _SIGNER | frozenset("lieu le la l du de et a lu nom prenom qualite fonction candidat entreprise societe representant legal "
                                        "habilite soumissionnaire titulaire mention manuscrite".split())


class CadreInadapte(Exception):
    """Ce fichier n'a pas de place pour chaque chapitre du mémoire."""


class CadreIllisible(Exception):
    """Ce fichier ne s'ouvre pas."""


@dataclass
class _Ligne:
    """Un paragraphe du corps, ou une rangée d'un de ses tableaux, dans l'ordre du document."""
    el: Any
    tableau: Any = None
    cles: tuple[str, ...] = ()          # le texte de chaque paragraphe, sans accents, ni ponctuation, ni « [À compléter] »
    vierge: bool = False                # rien d'écrit
    debuts: tuple[str, ...] = ()        # de même, jusqu'au deux-points : « 2.1 Méthodologie : phasage, modes opératoires, contraintes du site… »
    ecarte: bool = False                # le titre d'un chapitre que le mémoire ne traite pas
    groupe: bool = False                # « II/ Démarche environnementale », au-dessus du titre d'un chapitre

    @property
    def vide(self) -> bool:
        return self.vierge and not _porte(self.el)

    @property
    def muette(self) -> bool:
        """Rien à y lire ; un saut de page, peut-être, avant lequel la réponse s'écrit."""
        return self.vierge and not _montre(self.el)


@dataclass
class _Place:
    genre: str                          # « cellule », « rangee » (une de plus, après `el`), « apres » ou « avant » `el`
    el: Any
    largeur_cm: float
    blocs: list[Iterable] = field(default_factory=list)
    petite: Any = None                  # juste au-dessus, la case trop étroite pour la réponse : elle y renvoie


def remplir(cadre: bytes, contenu: dict[str, Any], *, libelles: dict[str, str], candidat: Sequence[tuple[str, str]], lot: str | None,
            titre: str, org_name: str, visuels: Sequence = (), map_image: bytes | None = None, map_caption: str | None = None,
            annexes: Sequence[str] = (), ailleurs: Mapping[str, str] | None = None, en_haut: Collection[str] = (),
            caracteres: Caracteres = HABITUELS) -> bytes:
    """Le .docx de l'acheteur, rempli. `libelles` : le titre entier de chaque chapitre du cadre, par son identifiant dans le plan ;
    `candidat` : ce que l'entreprise écrit là où le cadre la fait se nommer, ou en tête s'il ne le fait nulle part ; `annexes` : les
    fichiers qu'elle joint à son mémoire, là où le cadre les demande ; `ailleurs` : les parties écrites dans un autre fichier de l'acheteur,
    par leur numéro ; `en_haut` : les chapitres dont l'acheteur compte les pages, chacun commence la sienne ; `caracteres` : la police et la
    taille qu'il y impose aux réponses (« 2 pages, police Arial 10 »)."""
    contenu, lot, titre, org_name, map_caption = sans_controles(contenu), *(sans_controles(t, " ") for t in (lot, titre, org_name, map_caption))
    cible, lignes, reperes = _lire(cadre, contenu, libelles, visuels)
    contenu = dans_le_memoire(contenu, {**(ailleurs or {}), **_sans_numero(lignes, reperes)})
    places = _places(cible, lignes, reperes, contenu, bool(map_image), visuels)
    commencer_une_page(lignes, reperes, en_haut)
    premiere = lignes[_debut(lignes, reperes)]
    nommes = _se_nommer(lignes, _debut(lignes, reperes), candidat, lot)
    for marge in _marges(cible):
        _se_nommer(marge, len(marge), candidat, lot)
    cases_word.cocher_le_lot([(p, _texte(p)) for ligne in lignes[:_debut(lignes, reperes)] for p in ligne.el.iter(_P)],
                             champs_du_lot(lot)["numero"])
    _dire_les_valeurs(lignes, reperes, contenu)
    _dire_les_annexes(lignes, annexes)
    en_tete = _Place("avant", premiere.tableau if premiere.tableau is not None else premiere.el, _largeur_page(cible, premiere.el),
                     [[] if nommes else _carte_de_visite(candidat, lot), _preambule(contenu)])

    source = exporteur.nouveau_document()
    exporteur.passer_en([source.styles.element], caracteres)
    greffe = Greffe(source, cible)
    for place in (en_tete, *places):
        _ecrire(greffe, place, map_image, map_caption, caracteres)
    _resserrer(lignes, reperes, {id(p.el) for p in places})
    _tenir_sur_sa_page(lignes, reperes, en_haut)
    _detacher_des_proprietes(cible)
    _oublier_les_proprietes(cible)
    exporteur.poser_proprietes(cible, titre, lot, org_name)
    marquer_word(cible)
    return enregistrer(cible)


def verifier(cadre: bytes, contenu: dict[str, Any], *, libelles: dict[str, str], candidat: Sequence[tuple[str, str]] = (), lot: str | None = None,
             visuels: Sequence = ()) -> list[str]:
    """`remplir` y arriverait-il ? Rien n'est enregistré ; lève la même erreur que lui. Rend ce que l'entreprise y complétera elle-même :
    les mots de l'acheteur devant chaque « [À compléter] » que le mémoire ne remplit pas."""
    cible, lignes, reperes = _lire(cadre, contenu, libelles, visuels)
    places = _places(cible, lignes, reperes, contenu, False, visuels)
    _se_nommer(lignes, _debut(lignes, reperes), candidat, lot)
    _dire_les_valeurs(lignes, reperes, contenu)
    _dire_les_annexes(lignes, ())
    titres = [lignes[i].el for i, _, _ in reperes if lignes[i].tableau is None]
    return _restes(lignes, [ligne for ligne in _a_resserrer(lignes, reperes) if not any(ligne.el is titre for titre in titres)],
                   [el for p in places for el in (p.el, *(_places_dessous(p.el) if p.genre == "apres" else ()))])


# ─── Lire le cadre ────────────────────────────────────────────────────────────────

def _lire(cadre: bytes, contenu, libelles, visuels: Sequence):
    """(le document, ses lignes, où il écrit chaque titre du plan)."""
    cible = ouvrir_le_cadre(cadre)
    lignes = _toutes_les_lignes(cible)
    return cible, lignes, _reperer(lignes, contenu, libelles, visuels)


def _toutes_les_lignes(cible) -> list[_Ligne]:
    lignes = list(islice(_lignes(cible.element.body), _LIGNES_MAX + 1))
    if len(lignes) > _LIGNES_MAX:
        raise CadreInadapte("cadre trop long")
    return lignes


def _ouvrir(cadre: bytes):
    try:
        controler_cadre(cadre, _DECOMPRESSE_MAX)
        document = Document(io.BytesIO(cadre))
        if document.element.body is None or document.element.body.sectPr is None:
            raise ValueError("ni corps ni page")
        return document
    except (ValueError, KeyError, OSError, BadZipFile, OpcError, PythonDocxError, XMLSyntaxError) as exc:
        raise CadreIllisible(type(exc).__name__) from exc


def ouvrir_le_cadre(cadre: bytes):
    """Un cadre de mémoire : ses encadrés de paragraphes y sont des cases où répondre, une par question."""
    cible = _ouvrir(cadre)
    _toutes_les_lignes(cible)                                # un cadre démesuré se refuse avant qu'on y cherche des encadrés
    en_cases(cible.element.body, lambda el: _page_en_twips(cible, el))
    for tableau in [el for el in _corps(cible.element.body) if el.tag == _TBL]:
        en_rangees(tableau, lambda p: _vierge(p) and not _porte(p))
    return cible


def cle_de(texte: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", fond(texte)).strip()


def _texte(el) -> str:
    return "".join(t.text or "" for t in el.iter(_T))


def _rien(texte: str) -> bool:
    return not re.sub(r"[\s._…-]+", "", texte)


def _sans_places(texte: str) -> str:
    for debut, fin in reversed(places_a_remplir(texte)):
        texte = texte[:debut] + texte[fin:]
    return texte


def _vierge(el) -> bool:
    """Rien d'écrit : des blancs, les points et les tirets d'une ligne à remplir, ou « [À compléter par l'entreprise] »."""
    return _rien(_sans_places(_texte(el)))


def _montre(el) -> bool:
    """Un dessin, une case à cocher, un champ ; pas celui de Word qui n'a que son invite."""
    return any(x.tag != qn("w:sdt") or not invite_a_ecrire(_texte(x)) for x in el.iter(*_MONTRE))


def _dessine(p) -> bool:
    return next(p.iter(qn("w:drawing"), qn("w:pict")), None) is not None and not saut_de_page(p)


def _porte(el) -> bool:
    """Un paragraphe sans texte qu'il faut garder : ce qu'il montre, un saut, une fin de section."""
    return _montre(el) or next(el.iter(_SECT), None) is not None or any(b.get(qn("w:type")) in ("page", "column") for b in el.iter(qn("w:br")))


def _corps(conteneur) -> Iterator:
    """Ses paragraphes et ses tableaux, enveloppes ouvertes."""
    for el in conteneur:
        if el.tag in (_P, _TBL):
            yield el
        elif el.tag in (qn("w:sdt"), qn("w:sdtContent"), qn("w:customXml")):
            yield from _corps(el)


def _en_lignes(p) -> str:
    """Le texte d'un paragraphe, à la ligne où il y va. Un saut de page écrit dans une case n'y compte pas."""
    en_case = p.getparent() is not None and p.getparent().tag == _TC
    return "".join(el.text or "" if el.tag == _T else "" if en_case and el.get(qn("w:type")) == "page" else "\n" for el in p.iter(_T, qn("w:br"), qn("w:cr")))


def _cles(p) -> list[str]:
    """Le texte d'un paragraphe, et chacune de ses lignes ; et son titre seul, quand la consigne le suit sur la même, ou que ses points le
    précèdent (« Sous-critère n° 4 (5 points) : Sécurité du chantier »)."""
    texte = _sans_places(_en_lignes(p))
    lignes = texte.split("\n")
    titre, consigne = titre_et_consigne(lignes[0])
    rubrique = reperes_de(lignes[0])[1]
    seuls = [x for x, seul in ((titre, consigne), (sans_ses_points(rubrique), sans_ses_points(rubrique) != rubrique)) if seul]
    return [cle_de(x) for x in (texte, *(lignes if len(lignes) > 1 else ()), *seuls)]


def _debuts(p) -> list[str]:
    avant, _, apres = _texte(p).partition(":")
    return [cle_de(avant)] if apres.strip() else []


def _lignes(corps) -> Iterator[_Ligne]:
    for el in _corps(corps):
        if el.tag == _P:
            yield _Ligne(el, None, tuple(_cles(el)), _vierge(el), tuple(_debuts(el)))
        else:
            for tr in el.iter(_TR):
                if tr.getparent() is el:
                    yield _Ligne(tr, el, tuple(chain.from_iterable(_cles(p) for p in tr.iter(_P))), _vierge(tr),
                                 tuple(chain.from_iterable(_debuts(p) for p in tr.iter(_P))))


Repere = tuple[int, Chapitre, "Section | None"]         # (sa ligne, le chapitre, sa section ; None : le chapitre lui-même)


def _reperer(lignes: list[_Ligne], contenu, libelles: dict[str, str], visuels: Sequence) -> list[Repere]:
    """Où le cadre écrit chaque titre du plan, dans l'ordre. Cherchés de la fin vers le début : un sommaire, ou la grille des critères, redit
    souvent les titres avant les parties à remplir. Une section que le cadre n'a pas suit celle d'avant ; un chapitre doit y être."""
    titres = {c["id"]: c["titre"] for c in (chapitre_de(p) for p in parties_suivies(contenu) or ()) if c} | libelles
    voulus = []
    for chapitre in chapitres_du_memoire(contenu):
        ecrites = [s for s in chapitre.sections if exporteur.a_un_contenu(contenu, s, visuels)]
        if ecrites:
            voulus.append((chapitre, None, cle_de(titres.get(chapitre.id, "")), ""))
            voulus += [(chapitre, s, cle_de(re.sub(r"^\S+ ", "", s.intitule)), cle_de(s.intitule)) for s in ecrites if s.intitule]
    trouves: list[Repere] = []
    fin, rappel = len(lignes), _rappel_des_criteres(lignes, voulus)
    for chapitre, section, cle, numerote in reversed(voulus):
        ici = [i for i in range(fin - 1, -1, -1) if i not in rappel]
        i = next((i for cles in (attrgetter("cles"), attrgetter("debuts")) for i in ici if any(_est_le_titre(cle, texte) for texte in cles(lignes[i]))), None)
        if i is None:
            i = next((i for i in ici if _le_porte(lignes[i], cle, numerote)), None)
        if i is None and section is None and rappel:        # son titre n'est écrit que dans le rappel : il commence à sa première rubrique
            premiere = f"{cle_de(_numero(chapitre))} 1 "
            i = fin if trouves and trouves[-1][1] is chapitre else next((i for i in reversed(ici) if any(c.startswith(premiere) for c in lignes[i].cles)), None)
        if i is None and section is None:
            raise CadreInadapte(chapitre.titre)
        if i is not None and section and lignes[i].tableau is not None:             # ses puces, dans la case du titre du chapitre : une réponse
            entier = cle_de(titres.get(chapitre.id, ""))
            i = None if any(_est_le_titre(entier, texte) for texte in lignes[i].cles) else i
        if i is not None:
            i -= bool(i) and not _titre_seul(cle, lignes[i]) and _titre_seul(cle, lignes[i - 1])       # cette ligne commence la consigne
            if section is None:
                i = _au_dessus_de_l_encadre(lignes, i, cle, [autre for c, s, autre, _ in voulus if s is None and c is not chapitre])
            trouves.append((i, chapitre, section))
            fin = i
    if not trouves:
        raise CadreInadapte("aucun chapitre")
    _ecarter(lignes, {chapitre.id: i for i, chapitre, section in trouves if section is None}, libelles)
    _grouper(lignes, sorted(i for i, _, section in trouves if section is None))
    return trouves[::-1]


def _au_dessus_de_l_encadre(lignes: list[_Ligne], i: int, cle: str, autres: Collection[str]) -> int:
    """Le titre, ce que l'acheteur en attend, puis un encadré qui redit ce titre : le chapitre commence au premier."""
    if lignes[i].tableau is None or len(_cellules(lignes[i].el)) != 1:
        return i
    for j in range(i - 1, max(i - 2 * _CONSIGNES, 0) - 1, -1):
        if lignes[j].tableau is not None or any(_est_le_titre(autre, texte) for autre in autres for texte in lignes[j].cles):
            return i
        if any(_est_le_titre(cle, texte) for texte in lignes[j].cles):
            return j
    return i


def _grouper(lignes: list[_Ligne], chapitres: list[int]) -> None:
    """« I/ Valeur technique », « II/ Démarche environnementale », chacun juste au-dessus du titre de son premier chapitre, et nulle part
    ailleurs dans le cadre : la réponse du chapitre d'avant s'arrête au-dessus du second. De même « VALEUR TECHNIQUE » dans un cadre à champs de
    Word (`parties_annoncees._libelles_a_repondre`)."""
    def signes(i: int) -> dict[str, int]:
        return {r.genre: r.rang for r in reperes_de(_texte(lignes[i].el))[0] if r.rang and r.genre[0] in "IA"} if lignes[i].tableau is None else {}

    for ligne in lignes:
        ligne.groupe = False
    dessus = [next((k for k in range(i - 1, -1, -1) if not lignes[k].vide), None) for i in chapitres]
    vus = {k: signes(k) for k in dict.fromkeys(dessus) if k is not None}
    if any(ligne.tableau is None and invite_a_ecrire(_texte(ligne.el)) for ligne in lignes):
        for k in vus:
            dit = _texte(lignes[k].el).strip()
            lignes[k].groupe = lignes[k].tableau is None and len(dit) <= INTITULE_MAX and en_capitales(dit) and not dit.endswith(":")
    for genre in {g for s in vus.values() for g in s}:
        siens = [k for k in vus if genre in vus[k]]
        partout = [k for k in range(min(siens), max(siens) + 1) if genre in signes(k)]
        if len(siens) > 1 and partout == siens and [vus[k][genre] for k in siens] == list(range(1, len(siens) + 1)):
            for k in siens:
                lignes[k].groupe = True


def _rappel_des_criteres(lignes: list[_Ligne], voulus: list[tuple]) -> frozenset[int]:
    """Les rangées d'un tableau qui annonce les rubriques (« Rappel des critères : 2 Valeur technique | 40 pts, 2.1 Moyens humains | 10 pts »)
    quand elles reviennent plus bas, chacune avec sa case : rien ne s'écrit là. Vide quand ce tableau est le cadre lui-même."""
    sections = {cle: numerote for _, section, cle, numerote in voulus if section}
    titres = {cle: numerote for _, _, cle, numerote in voulus}

    def portes(cherches: dict[str, str], rangs: Iterable[int]) -> set[str]:
        return {cle for cle, numerote in cherches.items() if any(_le_porte(lignes[i], cle, numerote) for i in rangs)}

    for tableau in dict.fromkeys(ligne.tableau for ligne in lignes if ligne.tableau is not None):
        rangs = [i for i, ligne in enumerate(lignes) if ligne.tableau is tableau]
        annonces = portes(titres, rangs)
        if len(annonces) < 2:
            continue
        dessous = portes(sections, range(rangs[-1] + 1, len(lignes)))
        if dessous and dessous >= annonces & sections.keys() and 3 * len(dessous) >= 2 * len(sections):
            return frozenset(range(rangs[-1] + 1))
    return frozenset()


def _le_porte(ligne: _Ligne, cle: str, numerote: str) -> bool:
    """« 2.3 Indication des délais plafonds (cumulés en semaine) entre la demande… » porte aussi ce titre raccourci, derrière son numéro."""
    return any(_est_le_titre(cle, texte) or numerote and f"{texte} ".startswith(f"{numerote} ") for texte in ligne.cles)


def _ecarter(lignes: list[_Ligne], places: Mapping[str, int], libelles: Mapping[str, str]) -> None:
    """Les titres du cadre que le mémoire laisse de côté (« F. Offre variante », une partie décochée) : la réponse d'avant s'y arrête."""
    for ligne in lignes:
        ligne.ecarte = False                # relus à chaque compte des pages
    fin, avant = len(lignes), [*libelles]
    while avant:
        chapitre = avant.pop()
        if chapitre in places:
            fin = places[chapitre]
            continue
        debut = next((places[c] for c in reversed(avant) if c in places), fin)
        cle = cle_de(libelles[chapitre])
        for i in range(fin - 1, debut, -1):
            if any(_est_le_titre(cle, texte) for texte in lignes[i].cles):
                lignes[i].ecarte, fin = True, i
                break


def _sans_numero(lignes: list[_Ligne], reperes: list[Repere]) -> dict[str, str | None]:
    """Chaque numéro du plan, et ce qu'un renvoi dit à sa place : le titre ; None quand le cadre l'imprime devant ce titre, ou que nous
    l'écrivons avec lui, sous un chapitre qui a le sien."""
    sortie: dict[str, str | None] = {}
    for chapitre in {id(c): c for _, c, _ in reperes}.values():
        lieux = {s: lignes[i] for i, c, s in reperes if c is chapitre}
        for section, (numero, titre) in zip((None, *(s for s in chapitre.sections if s.intitule)), numeros_de(chapitre)):
            ligne = lieux.get(section)
            imprime = (any(_porte_ce_numero(numero, titre, texte) for texte in ligne.cles) if ligne else
                       section is None or sortie[_numero(chapitre)] is None)
            sortie[numero] = None if imprime else f"« {titre} »"
    return sortie


def _numero(chapitre: Chapitre) -> str:
    return next(numeros_de(chapitre))[0]


def _porte_ce_numero(numero: str, titre: str, texte: str) -> bool:
    """« 1. Méthodologie », « Sous-critère n°1 - Méthodologie » ; pas « 2.1 Méthodologie », ni « II.1 »."""
    avant, trouve, _ = f" {texte}".partition(f" {cle_de(numero)} {cle_de(titre)}"[:_AVANT])
    return bool(trouve) and not re.search(r"(?:\d|\b[a-z]|\b[ivx]+)$", re.sub(r"(?<=critere) n$", "", avant))


def _debut(lignes: list[_Ligne], reperes: list[Repere]) -> int:
    """La ligne du premier titre ; celle d'avant quand elle n'en porte que le numéro et les points (« Sous-critère 2.1 (10 points) »)."""
    debut = min(i for i, _, _ in reperes)
    if (groupe := next((k for k in range(debut - 1, -1, -1) if not lignes[k].vide), None)) is not None and lignes[groupe].groupe:
        return groupe
    if not debut or lignes[debut - 1].tableau is not None:
        return debut
    numeros, reste = reperes_de(_texte(lignes[debut - 1].el))
    return debut - 1 if any(r.rang for r in numeros) and (not reste or est_une_note(reste)) else debut


def commencer_une_page(lignes: list[_Ligne], reperes: list[Repere], chapitres: Collection[str]) -> None:
    """Une page de texte à cheval sur deux feuilles en compte deux pour qui les tourne : ces chapitres commencent en haut de la leur. Un
    titre dans un tableau reste où l'acheteur l'a mis. Le saut de page qu'il laisse sous une réponse passe au titre suivant : seul sur sa ligne,
    une page pleine le pousserait sur la suivante, et la tournerait blanche."""
    debuts = [i for i, _, section in reperes if section is None]
    for i, chapitre, section in reperes:
        avant = max((d for d in debuts if d < i), default=None)
        rang = _debut(lignes, reperes) if avant is None else _fin(lignes, avant, i)         # l'intitulé de son groupe tourne avec lui
        if section is not None or lignes[rang].tableau is not None:
            continue
        sauts = [] if avant is None else [saut for ligne in takewhile(lambda ligne: ligne.muette and ligne.tableau is None, reversed(lignes[:rang]))
                                          for saut in ligne.el.iter(qn("w:br")) if saut.get(qn("w:type")) == "page"]
        for saut in sauts:
            saut.getparent().remove(saut)
        if sauts or chapitre.id in chapitres and not _en_haut(lignes, rang):
            lignes[rang].el.get_or_add_pPr().pageBreakBefore_val = True


def _en_haut(lignes: list[_Ligne], rang: int) -> bool:
    """Le cadre y tourne déjà la page."""
    if saut_de_page(lignes[rang].el) == "avant":
        return True
    for ligne in reversed(lignes[:rang]):
        if saut := saut_de_page(ligne.el):
            return saut == "apres" or ligne.muette
        if not ligne.vide:
            return False
    return True


def saut_de_page(el) -> str:
    """La page tourne « avant » cette ligne, « apres » elle, ou pas (vide) : dans une case, un saut de page ne tourne rien."""
    if el.tag == _TR:
        return ""
    texte = ""
    for x in el.iter(qn("w:t"), qn("w:br")):
        if x.get(qn("w:type")) == "page":
            reste = "".join(t.text or "" for t in x.getparent().itersiblings() for t in t.iter(qn("w:t")))
            return "apres" if texte.strip() or not reste.strip() else "avant"
        texte += x.text or ""
    pr = el.find(qn("w:pPr"))
    if pr is None:
        return ""
    section = pr.find(qn("w:sectPr"))
    genre = section.find(qn("w:type")) if section is not None else None
    if section is not None and (genre is None or genre.get(qn("w:val")) != "continuous"):
        return "apres"
    return "avant" if el.tag == _P and pr.pageBreakBefore_val else ""


def _est_le_titre(cle: str, texte: str) -> bool:
    place = f" {texte} ".find(f" {cle} ") if cle else -1
    return 0 <= place <= _AVANT and (len(texte) - len(cle) <= _AUTOUR or len(cle) >= (_COUPE if place else _EN_TETE))


def _titre_seul(cle: str, ligne: _Ligne) -> bool:
    """Le titre, avec son numéro ; pas « La durée des travaux est à indiquer dans le contrat », la consigne qui le redit."""
    return any(_est_le_titre(cle, texte) and not re.search(r"[a-z]{3}", texte.replace(cle, "", 1)) for texte in ligne.cles)


# ─── Trouver les places ───────────────────────────────────────────────────────────

def _places(cible, lignes: list[_Ligne], reperes: list[Repere], contenu, carte: bool, visuels: Sequence) -> list[_Place]:
    """Une place par section quand le cadre en laisse à plusieurs, ou à chacune ; sinon une pour le chapitre, ses sections l'une après l'autre
    (quatre titres, puis un seul grand encadré)."""
    numeros = _sans_numero(lignes, reperes)

    def blocs(chapitre, section, avec_titre=True):
        return exporteur.derouler_section(contenu, chapitre, section, carte=carte, visuels=visuels, avec_titre=avec_titre,
                                          avec_numero=not numeros[_numero(chapitre)])

    def servir(place, debut, fin, chapitre, sections):
        """Ses sections dans la place ; dans chacun de ses encadrés, quand le titre en a plusieurs, celles de leurs sous-parties qui lui répondent."""
        encadres = _encadres(cible, lignes, debut, fin)
        siens = [place] + [_Place("cellule", cellule, place.largeur_cm) for _, cellule in encadres[1:]] if len(encadres) > 1 and encadres[0][1] is place.el else [place]
        for rang, ici in enumerate(siens):
            if len(siens) == 1:
                ici.blocs += [blocs(chapitre, s, avec_titre) for s, avec_titre in sections]
            elif not rang or any(True for s, titre in sections for _ in _qui_repondent(blocs(chapitre, s, titre), encadres, rang)):
                ici.blocs += [_qui_repondent(blocs(chapitre, s, avec_titre), encadres, rang) for s, avec_titre in sections]
            else:
                ici.blocs.append([md.Paragraphe([md.Segment(CI_DESSUS)])])
        return siens

    places = []
    debuts = [i for i, _, section in reperes if section is None]
    for n, (i, chapitre, section) in enumerate(reperes):
        if section is not None:
            continue
        fin = _fin(lignes, i, next((d for d in range(i + 1, len(lignes)) if d in debuts or lignes[d].ecarte), len(lignes)))
        siens = [(j, s) for j, c, s in reperes[n + 1:] if s is not None and c is chapitre]
        bornes = [j for j, _ in siens[1:]] + [fin]
        propres = [_place(cible, lignes, j, k, stricte=True) for (j, _), k in zip(siens, bornes)]
        if any(propres[:-1]):           # le cadre fait répondre titre par titre : sans place à lui, un titre a sa réponse juste dessous
            propres = [p or _place(cible, lignes, j, k, stricte=False) for p, (j, _), k in zip(propres, siens, bornes)]
        if siens and all(propres):
            rang = {s: n for n, (_, s) in enumerate(siens)}
            servies: list[list[tuple[Section, bool]]] = [[] for _ in siens]
            dernier = 0
            for s in chapitre.sections:
                dernier = rang.get(s, dernier)
                servies[dernier].append((s, s not in rang))
            for p, (j, _), k, sections in zip(propres, siens, bornes, servies):
                places += servir(p, j, k, chapitre, sections)
            continue
        place = _place(cible, lignes, i, fin, stricte=False)
        if place is None:
            raise CadreInadapte(chapitre.titre)
        places += servir(place, i, fin, chapitre, [(s, True) for s in chapitre.sections])
    return places


def _encadres(cible, lignes: list[_Ligne], debut: int, fin: int) -> list[tuple[frozenset[str], Any]]:
    """Les encadrés d'un même titre, et de quoi parle la question écrite dans chacun, ou juste au-dessus : « Mesures prévues pour la sécurité
    des agents | (vide) », puis « Moyens mis en œuvre pour la signalisation | (vide) »."""
    trouves, question, vu = [], list(lignes[debut].cles), lignes[debut].tableau
    for ligne in lignes[debut + 1:fin]:
        if ligne.tableau is None:
            question += ligne.cles
        elif ligne.tableau is not vu:
            vu = ligne.tableau
            rangees = [l for l in lignes if l.tableau is vu]
            case, siennes = _encadre(rangees), [cle for rangee in rangees for cle in rangee.cles]
            place = _cellule_vide(cible, case) if case is not None and all(len(_cellules(rangee.el)) == 1 for rangee in rangees) else None
            question += siennes
            if place is not None and any(question):
                trouves.append((_racines_precises(" ".join(question)), place.el))
                question = []
    return trouves


def _qui_repondent(blocs: Iterable, encadres: list[tuple[frozenset[str], Any]], rang: int) -> Iterator:
    """Ce qui revient à l'encadré `rang` : une sous-partie dont le titre a plus de mots de sa question que de celle du premier ; tout le reste
    va au premier."""
    ici = niveau = 0
    for bloc in blocs:
        if isinstance(bloc, md.Titre) and (not ici or bloc.niveau <= niveau):
            dit = _racines_precises("".join(s.texte for s in bloc.segments))
            communs = [len(dit & question) for question, _ in encadres]
            ici, niveau = communs.index(max(communs)), bloc.niveau
        elif bloc is exporteur.CARTE or hasattr(bloc, "largeur_cm"):            # un dessin suit toute la partie
            ici = 0
        if ici == rang:
            yield bloc


def _fin(lignes: list[_Ligne], debut: int, suivant: int) -> int:
    """Où finit la place d'un chapitre : au titre du suivant, ou à l'intitulé de groupe qui le précède (« Thématiques : », puis « 1. » ;
    « VALEUR ENVIRONNEMENTALE », détaché de ce qui le précède)."""
    if suivant == len(lignes):
        return suivant
    dernier = next((k for k in range(suivant - 1, debut, -1) if not lignes[k].vide), debut)
    if dernier == debut:
        return suivant
    if lignes[dernier].groupe:
        return dernier
    texte, titre = _texte(lignes[dernier].el).strip(), _texte(lignes[suivant].el)
    detache = lignes[dernier].tableau is None and lignes[dernier - 1].muette and not lignes[dernier].vierge
    en_grand = detache and len(texte) <= INTITULE_MAX and en_capitales(texte) and not en_capitales(titre) and not a_remplir(texte)
    return dernier if en_grand or intitule_de_groupe(texte, reperes_de(titre)[0]) else suivant


def _place(cible, lignes: list[_Ligne], debut: int, fin: int, *, stricte: bool) -> _Place | None:
    """La place entre le titre et le suivant. `stricte` : seulement si le cadre en a laissé une visible."""
    titre, dessous = lignes[debut], lignes[debut + 1:fin]
    if titre.tableau is not None:
        rangees = [titre, *(l for l in dessous if l.tableau is titre.tableau)]
        for rangee in rangees:
            if (cellule := _cellule_vide(cible, rangee)) is not None:
                return cellule
        if len(rangees) > 1:
            return _Place("rangee", rangees[-1].el, _largeur_tableau(titre.tableau))
        if (petite := _petite_case(titre)) is not None:
            return _Place("apres", titre.tableau, _largeur_page(cible, titre.tableau), petite=petite)
        if not dessous or dessous[0].tableau is not None:       # une liste de titres, sans rien dessous
            return None
        dessous = [l for l in dessous if l.tableau is not titre.tableau]
    for ligne in dessous:
        if ligne.tableau is not None and (case := _encadre([l for l in lignes if l.tableau is ligne.tableau])) is not None:
            return _cellule_vide(cible, case)
    corps = []
    for ligne in dessous:
        if ligne.tableau is None and fin == len(lignes) and any(se_signe(cle) for cle in ligne.cles):
            break                                               # « Fait à…, le… », sous la dernière partie
        corps.append(ligne)
    pointilles = _pointilles(corps)
    pleines = [k for k, ligne in enumerate(corps[:pointilles]) if not ligne.muette]
    dernier = pleines[-1] + 1 if pleines else 0
    apres = corps[dernier - 1] if dernier else titre
    petite = _petite_case(apres) if apres.tableau is not None else None
    if stricte and pointilles is None and petite is None and len(corps) - dernier < _VIDES_POUR_ECRIRE:
        return None
    return _Place("apres", apres.tableau if apres.tableau is not None else apres.el, _largeur_page(cible, apres.el), petite=petite)


def _encadre(rangees: list[_Ligne]) -> _Ligne | None:
    """La rangée où répondre : la première d'un tableau vide, ou la seule vide sous les consignes, quand il n'a qu'une colonne."""
    vides = [rangee for rangee in rangees if rangee.vide]
    if len(vides) == len(rangees) or len(vides) == 1 and vides[0] is rangees[-1] and all(len(_cellules(rangee.el)) == 1 for rangee in rangees):
        return vides[0]
    return None


def _petite_case(ligne: _Ligne) -> Any:
    """« Nombre de personnes prévues sur le chantier | (vide) », seule rangée de son tableau. Trop étroite pour le renvoi, elle n'est que le
    bord d'un bandeau."""
    cellules, colonnes = _cellules(ligne.el), _colonnes(ligne.tableau)
    seule = len(ligne.tableau.findall(_TR)) == 1 and len(cellules) == 2 and not (len(colonnes) == 2 and 0 < colonnes[1] < _RENVOI)
    return cellules[1] if seule and not _vierge(cellules[0]) and _vierge(cellules[1]) and not _porte(cellules[1]) else None


def _pointilles(corps: list[_Ligne]) -> int | None:
    """La première des lignes de « …………… » où l'acheteur fait écrire à la main, ou le champ où Word invite à entrer du texte ; ce qui les
    suit reste dessous."""
    debut = points = 0
    for k, ligne in enumerate(corps):
        texte = _texte(ligne.el) if ligne.tableau is None and ligne.muette else None
        if texte is None:
            debut, points = k + 1, 0
            continue
        if invite_a_ecrire(texte):
            return debut
        points += 3 * texte.count("…") + 2 * texte.count("_") + texte.count(".")
        if points >= _POINTILLES:
            return debut
    return None


def se_signe(cle: str) -> bool:
    mots = set(cle.split())
    return cle.startswith("fait a ") or cle in ("fait a", "a le", "le candidat", "l entreprise") or bool(mots & _SIGNER) and mots <= _AUTOUR_DE_SIGNER


def _largeur_tableau(tableau) -> float:
    return _en_cm(sum(_colonnes(tableau)) or _entier(tableau.find(f"{qn('w:tblPr')}/{qn('w:tblW')}")))


def _en_cm(twips: int) -> float:
    return min(max((twips - _MARGES_CELLULE) * Twips(1) / Cm(1), 4.0), exporteur.LARGEUR_UTILE_CM) if twips else 12.0


def _cellule_vide(cible, ligne: _Ligne) -> _Place | None:
    """La cellule vide de cette rangée où un texte tient, la plus large. Vide à gauche du texte, elle attend un numéro."""
    colonnes, vues, rang, cellules = _colonnes(ligne.tableau), [], 0, _cellules(ligne.el)
    premier_texte = next((n for n, tc in enumerate(cellules) if not _vierge(tc)), 0)
    for n, tc in enumerate(cellules):
        etendue = _entier(tc.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}"), "w:val") or 1
        largeur = sum(colonnes[rang:rang + etendue]) or _entier(tc.find(f"{qn('w:tcPr')}/{qn('w:tcW')}"))
        rang += etendue
        fusion = tc.find(f"{qn('w:tcPr')}/{qn('w:vMerge')}")
        if n >= premier_texte and (_vierge(tc) or _attend(tc)) and not _porte(tc) and (fusion is None or fusion.get(qn("w:val")) == "restart"):
            vues.append((largeur, tc))
    if not vues:
        return None
    largeur, tc = max(vues, key=lambda v: v[0])
    if largeur < (_NOMMEE if len(vues) == 1 and _nommee_pour_repondre(ligne, tc) else _LARGE) * (sum(colonnes) or largeur):
        return None
    donner_de_la_place(cible, ligne.tableau, tc, round(exporteur.LARGEUR_UTILE_CM * Cm(1) / Twips(1)) + _MARGES_CELLULE)
    return _Place("cellule", tc, _en_cm(max(largeur, _entier(tc.find(f"{qn('w:tcPr')}/{qn('w:tcW')}")))))


def _nommee_pour_repondre(ligne: _Ligne, tc) -> bool:
    """« Critères | Ce qui est attendu | Réponse du candidat | Points », quatre colonnes égales : l'acheteur dit laquelle est la nôtre."""
    cases, tete = _cellules(ligne.el), _cellules(next(ligne.tableau.iter(_TR)))
    return len(tete) == len(cases) and bool(_LA_NOTRE.search(cle_de(_texte(tete[cases.index(tc)]))))


def _attend(tc) -> bool:
    """« A COMPLETER PAR LE CANDIDAT », sans crochets : sur la première rangée du tableau, c'est le nom de la colonne."""
    rangee = next(a for a in tc.iterancestors() if a.tag == _TR)
    return a_remplir(_texte(tc)) and next(rangee.itersiblings(_TR, preceding=True), None) is not None


def _largeur_page(cible, el) -> float:
    return min(_page_en_twips(cible, el) * Twips(1) / Cm(1), exporteur.LARGEUR_UTILE_CM)


def _page_en_twips(cible, el) -> int:
    """La largeur du texte sur la page où se trouve cet élément du corps."""
    corps = cible.element.body
    while el.getparent() is not corps:
        el = el.getparent()
    suivants = chain([el], el.itersiblings())
    sect = next(s for e in suivants for s in ([e] if e.tag == _SECT else e.iter(_SECT)))
    page, marges = sect.find(qn("w:pgSz")), sect.find(qn("w:pgMar"))
    largeur = _entier(page) - _entier(marges, "w:left") - _entier(marges, "w:right")
    return largeur if largeur > 2000 else round(exporteur.LARGEUR_UTILE_CM * Cm(1) / Twips(1))


# ─── Se nommer ────────────────────────────────────────────────────────────────────

_NUMERO, _INTITULE = r"(?:n|no|numero)", r"(?:intitule|designation|nom|libelle|objet)"
CHAMPS = (("nom", re.compile(r"(?:nom |raison sociale |denomination |identite )?(?:et adresse )?(?:sociale )?(?:du |de l |de la )?"
                              r"(?:candidat|entreprise|societe|soumissionnaire|raison sociale)(?: candidate?| soumissionnaire)?$")),
           ("siret", re.compile(r"(?:n |no |numero )?(?:de )?siret$")),
           ("representant", re.compile(r"(?:(?:nom|identite) (?:et (?:qualite|fonction) )?(?:du |de son )?)?representant(?: legal)?(?: (?:du |de l |de la )(?:candidat|entreprise|societe|soumissionnaire))?$")),
           ("adresse", re.compile(r"adresse(?: (?:du |de l |de la )(?:candidat|entreprise|societe|siege))?$")),
           ("effectif", re.compile(r"(?:nombre|effectif) (?:total )?(?:de |d )?(?:salarie(?: ?e)?(?: ?s)?|employe(?: ?e)?(?: ?s)?|collaborateurs)(?: (?:dans|de) (?:l entreprise|la societe))?$")),
           ("lot", re.compile(rf"(?:offre |(?:(?:le |ce )?cadre (?:de (?:reponse|memoire) )?)?concerne )?(?:pour )?(?:le )?lot(?: concerne| vise)?(?: {_NUMERO} et {_INTITULE})?$|"
                              rf"(?:{_NUMERO} et {_INTITULE}|{_INTITULE} et {_NUMERO}) (?:de |du )?lot(?: concerne| vise)?$")),
           ("numero", re.compile(rf"{_NUMERO} (?:de |du )?lot$|(?:offre )?(?:pour )?(?:le )?lot {_NUMERO}$")),
           ("intitule", re.compile(rf"{_INTITULE} du lot$")))

# « Identification du candidat », puis « Nom : » : celui de l'entreprise, et non d'une personne
_IDENTITE = re.compile(r"(?:\w+ )?(?:identification|identite|coordonnees|presentation) (?:du |de l |de la )?(?:candidat|entreprise|societe|soumissionnaire)$")
_NOM_SEUL = ("nom", re.compile(r"nom$"))
# « Insérer le nom de l'Entreprise », en grand sur la couverture : la consigne laisse sa place au nom
_NOM_A_INSERER = re.compile(r"(?:a )?(?:inserer|indiquer|saisir|renseigner|inscrire|mentionner|preciser) (?:ici )?(?:le |la |votre )?(?:nom|raison sociale|denomination)(?: sociale)?"
                            r" (?:du |de l |de la |de votre )(?:candidat|entreprise|societe|soumissionnaire)(?: candidate?| soumissionnaire)?(?: ici)?$")


def champs_du_lot(lot: str | None) -> dict[str, str]:
    """« Lot 2 — Maçonnerie », tel que l'attendent « Lot : », « Lot n° » et « Intitulé du lot »."""
    entier = re.sub(r"(?i)^lot\s*(?=\S)", "", lot or "")
    numero, _, intitule = entier.partition(" — ")
    return {"lot": entier, "numero": numero, "intitule": intitule or numero}


def _marges(cible) -> Iterator[list[_Ligne]]:
    """Les en-têtes et les pieds que l'acheteur répète à chaque page : « Offre pour le lot : », « Entreprise : » s'y remplissent aussi."""
    return (list(islice(_lignes(rel.target_part.element), _LIGNES_MAX)) for rel in cible.part.rels.values() if rel.reltype in (RT.HEADER, RT.FOOTER))


def _se_nommer(lignes: list[_Ligne], debut: int, candidat: Sequence[tuple[str, str]], lot: str | None) -> bool:
    """Remplit « Nom du candidat », « Lot n° »… en tête du cadre (avant la ligne `debut`), et chaque fois que cet en-tête revient, d'une page
    à l'autre ; faux si l'entreprise n'y est nommée nulle part."""
    valeurs = {**dict(candidat), **champs_du_lot(lot)}
    nomme, en_tete, dessus = False, set(), ""
    for i, ligne in enumerate(lignes):
        ecrit, au_dessus = _texte(ligne.el), dessus
        dessus = " ".join(filter(None, ligne.cles)) or dessus
        if i >= debut and ecrit not in en_tete:
            continue
        if valeurs.get("nom") and ligne.tableau is None and _NOM_A_INSERER.match(cle_de(ecrit)):
            _remplacer(ligne.el, 0, len(ecrit), valeurs["nom"])
            _n_est_plus_une_invite(ligne.el)
            nomme = True
            continue
        cles = (*ligne.cles, *(ligne.debuts if places_a_remplir(ecrit) else ()))        # « Entreprise : [À compléter] (en capitales) »
        for champ, motif in (_NOM_SEUL, *CHAMPS) if _IDENTITE.match(au_dessus) else CHAMPS:
            valeur = valeurs.get(champ)
            if not valeur or not any(motif.match(cle) for cle in cles):
                continue
            if _remplir_le_champ(ligne, motif, valeur, valeurs["intitule"] if champ == "numero" else "", valeurs["numero"] if champ == "lot" else ""):
                en_tete.add(ecrit)
                nomme = nomme or champ == "nom"
                if champ == "nom" and ligne.tableau is None:
                    _dire_ou(lignes[i + 1:debut], valeurs)
    return nomme


def _n_est_plus_une_invite(p) -> None:
    """Word effacerait le nom au premier clic s'il le prenait encore pour l'invite de son champ."""
    for champ in chain(p.iterancestors(qn("w:sdt")), p.iter(qn("w:sdt"))):
        for el in champ.findall(f"{qn('w:sdtPr')}/{qn('w:showingPlcHdr')}"):
            el.getparent().remove(el)


def _dire_ou(suivantes: list[_Ligne], valeurs: Mapping[str, str]) -> None:
    """« Entreprise : …… », puis des lignes de points seuls : l'adresse y continue, la rue puis la ville. Une ligne de trop garde ses points."""
    if any(motif.match(cle) for ligne in suivantes for cle in ligne.cles for champ, motif in CHAMPS if champ == "adresse"):
        return
    dites = [*re.split(r"\s*,\s*(?=\d{5}\b)", valeurs.get("adresse") or ""), f"SIRET {valeurs['siret']}" if valeurs.get("siret") else ""]
    pointillees = takewhile(lambda ligne: ligne.tableau is None and _rien(ecrit := _texte(ligne.el)) and re.search(r"…|[._]{3}", ecrit), suivantes)
    for ligne, valeur in zip(pointillees, filter(None, dites)):
        _ajouter_au_paragraphe(ligne.el, valeur)


def _dire_les_annexes(lignes: list[_Ligne], annexes: Sequence[str]) -> None:
    """« Annexes associées : [À compléter ou indiquer « Sans objet »] » : la réponse est dans le cadre, seules les annexes choisies par
    l'entreprise s'y ajoutent."""
    for p in (p for ligne in lignes for p in ligne.el.iter(_P)):
        for debut, fin in places_a_remplir(texte := _texte(p)):
            if "sans objet" in fond(texte[debut:fin]) and "annexe" in fond(texte):
                _remplacer(p, debut, fin, ", ".join(annexes) or "Sans objet")
                break


def _blancs(lignes: Iterable[_Ligne]) -> Iterator[tuple[Any, str]]:
    """« Intervention urgente : __________ » : (le paragraphe, son libellé). Une date et une signature restent à la main ; « Réponse : ____ »
    attend celle du chapitre."""
    for p in (p for ligne in lignes for p in ligne.el.iter(_P)):
        if (m := _BLANC.fullmatch(_texte(p))) and not se_signe(cle_de(m["libelle"])) and not a_remplir(f"{m['libelle']} :"):
            yield p, m["libelle"].strip()


def _dire_les_valeurs(lignes: list[_Ligne], reperes: list[Repere], contenu: dict[str, Any]) -> None:
    """Sous un titre du plan, chaque blanc prend la valeur que le mémoire donne sous le même mot, dans ce chapitre."""
    titres = [(i, chapitre) for i, chapitre, section in reperes if section is None]
    for (i, chapitre), suivant in zip(titres, [*(i for i, _ in titres[1:]), len(lignes)]):
        if blancs := list(_blancs(lignes[i + (lignes[i].tableau is None):suivant])):
            valeurs = _valeurs(contenu, chapitre)
            for p, libelle in blancs:
                if valeur := valeurs.get(cle_de(libelle)):
                    _ajouter_au_paragraphe(p, f" {valeur}")


def _valeurs(contenu: dict[str, Any], chapitre: Chapitre) -> dict[str, str]:
    """« Intervention urgente | porte palière bloquée | sous 24 heures » et « Intervention urgente : sous 24 heures » : la valeur de chaque
    mot, quand elle est brève et que l'entreprise n'a plus à la compléter. Le premier dit l'emporte."""
    dites: dict[str, str] = {}
    for bloc in chain.from_iterable(md.analyser(texte_de(contenu, section)) for section in chapitre.sections):
        if isinstance(bloc, md.Tableau):
            paires = [(_dit(rangee[0]), _dit(rangee[-1])) for rangee in bloc.lignes if len(rangee) > 1]
        else:
            textes = [e.segments for e in bloc.elements] if isinstance(bloc, md.Liste) else [bloc.segments]
            paires = [(mot, valeur) for mot, _, valeur in (_dit(segments).partition(":") for segments in textes)]
        for mot, valeur in paires:
            if 0 < len(valeur := valeur.strip(" \u00a0.;")) <= _VALEUR and "[" not in valeur:
                dites.setdefault(cle_de(mot), valeur)
    return dites


def _dit(segments: Iterable) -> str:
    return "".join(s.texte for s in segments)


def _restes(lignes: list[_Ligne], du_plan: list[_Ligne], ecrites: list) -> list[str]:
    """Les « [À compléter] » que rien ne remplit, et les blancs laissés sous les titres du plan, chacun par ce que l'acheteur écrit devant :
    sur la ligne, dans la première case de la rangée, à défaut au-dessus."""
    restes: dict[str, None] = {}
    blancs = {p: libelle for p, libelle in _blancs(du_plan)}
    dessus = ""
    for ligne in lignes:
        restes |= dict.fromkeys(blancs[p][:_RESTE_MAX] for p in ligne.el.iter(_P) if p in blancs)
        dit = ""
        for el in _cellules(ligne.el) if ligne.tableau is not None else [ligne.el]:
            texte = " ".join(chain.from_iterable(_en_lignes(p).split() for p in el.iter(_P)))
            place = next((d for d, _ in places_a_remplir(texte) if texte[d] == "["), None)
            if place is not None and not any(el is ecrite for ecrite in ecrites):
                restes[titre_et_consigne(texte[:place].strip() or dit or dessus)[0].strip(" :–—-")[:_RESTE_MAX]] = None
            dit = dit or texte
        dessus = dit or dessus
    return [r for r in restes if r]


def _remplir_le_champ(ligne: _Ligne, motif: re.Pattern[str], valeur: str, ensuite: str = "", court: str = "") -> bool:
    """``court`` : ce que dit une case où la valeur ne tiendrait pas en deux lignes."""
    if ligne.tableau is None:
        ecrit = ligne.el
        if ":" not in _texte(ecrit):
            return _remplir_le_blanc(ecrit, valeur, ensuite)
        if next(ecrit.iter(qn("w:fldChar"), qn("w:fldSimple")), None) is not None:
            _ecrire_apres_le_libelle(ecrit, valeur)
        else:
            _ajouter_au_paragraphe(ecrit, f" {valeur}")
        return True
    cellules = _cellules(ligne.el)
    for tc, suivante in zip(cellules, cellules[1:]):
        if motif.match(cle_de(_texte(tc))) and _vierge(suivante) and not _porte(suivante):
            large = _entier(suivante.find(f"{qn('w:tcPr')}/{qn('w:tcW')}"))
            trop_long = court and large and len(valeur) * _LETTRE > 2 * (large - _MARGES_CELLULE)
            _ajouter_au_paragraphe(next(suivante.iter(_P)), court if trop_long else valeur)
            return True
    return False


def _remplir_le_blanc(p, valeur: str, ensuite: str) -> bool:
    """« LOT N° _____ », sans deux-points ; « LOT N° _____ - ______________ » attend le numéro, puis l'intitulé."""
    texte = _texte(p)
    blancs = [m.span() for m in re.finditer(r"[._…]{3,}", texte)]
    if not blancs or len(blancs) > (2 if ensuite else 1):
        return False
    for (debut, fin), dit in reversed(list(zip(blancs, (valeur, ensuite)))):
        _remplacer(p, debut, fin, f"{'' if texte[debut - 1:debut].isspace() else ' '}{dit}{' ' if texte[fin:fin + 1] in tuple('-–—') else ''}")
    return True


def _ecrire_apres_le_libelle(p, valeur: str) -> None:
    """« Entreprise :⇥⇥⇥⇥ 3/12 » au bas d'une page : la valeur suit les deux points, et prend la place des tabulations qu'elle couvre, sinon
    le numéro de la page passerait à la ligne."""
    libelle = next(t for t in p.iter(_T) if ":" in (t.text or ""))
    avant, _, apres = libelle.text.partition(":")
    libelle.text = f"{avant}: {valeur}{apres.rstrip()}"
    taille = p.find(f".//{qn('w:sz')}")
    lettre = (int(taille.get(qn("w:val"))) if taille is not None else 22) * 5                 # une lettre : la moitié de sa hauteur, en twips
    arrets = [_entier(tab, "w:pos") for tab in p.iterfind(f"{qn('w:pPr')}/{qn('w:tabs')}/{_TAB}")] or range(708, 11000, 708)
    couverts = sum(lettre * len(avant) < arret <= lettre * len(libelle.text) for arret in arrets)
    for tab in list(islice((el for el in libelle.itersiblings() if el.tag == _TAB), couverts)):
        tab.getparent().remove(tab)


def _remplacer(p, debut: int, fin: int, texte: str) -> None:
    """Les lettres de `debut` à `fin` du paragraphe, dans la police de la première ; sans le gris ou l'italique dont l'acheteur marque ce
    qui est à remplir."""
    place = 0
    for t in list(p.iter(_T)):
        ecrit = t.text or ""
        a, b = max(debut - place, 0), min(fin - place, len(ecrit))
        place += len(ecrit)
        if a < b:
            if b - a == len(ecrit) and (proprietes := t.getparent().find(qn("w:rPr"))) is not None:
                for marque in [el for el in proprietes if el.tag in _MARQUES]:
                    proprietes.remove(marque)
            t.text, texte = ecrit[:a] + texte + ecrit[b:], ""
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _ajouter_au_paragraphe(p, texte: str) -> None:
    """À la suite, dans la police de ce paragraphe ; les points ou les tirets à remplacer s'en vont, « [À compléter] » cède sa place."""
    if places := places_a_remplir(_texte(p)):
        _remplacer(p, *places[0], texte.strip())
        return
    pointille = re.search(r"[._…]{3,}[\s._…]*$|…$", _texte(p))
    for t in p.iter(_T):
        t.text = re.sub(r"[\s._…]{3,}$|[…_]+$", "", t.text or "")
    for t in reversed(list(p.iter(_T)) if pointille else []):                 # « …… » puis « .. », dans un autre morceau du même paragraphe
        if (t.text or "").strip(" ._…\xa0"):
            break
        t.text = re.sub(r"[._…]+", "", t.text or "")
    if (restent := [el for el in p.iter(_T, _TAB) if el.tag == _TAB or el.text]) and (restent[-1].tag == _TAB or restent[-1].text[-1].isspace()):
        texte = texte.lstrip()
    run = OxmlElement("w:r")
    ecrits = [r for r in p.iter(qn("w:r")) if r.find(qn("w:rPr")) is not None]
    marque = p.find(f"{qn('w:pPr')}/{qn('w:rPr')}")
    if ecrits or marque is not None:
        proprietes = deepcopy(ecrits[-1].find(qn("w:rPr")) if ecrits else marque)
        run.append(proprietes)
    t = OxmlElement("w:t")
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = texte
    run.append(t)
    p.append(run)


def _carte_de_visite(candidat: Sequence[tuple[str, str]], lot: str | None) -> list:
    """Le cadre n'a pas de case pour se nommer : une ligne le dit, avant le préambule."""
    valeurs = dict(candidat)
    suite = ", ".join(v for v in (valeurs.get("adresse"), f"SIRET {valeurs['siret']}" if valeurs.get("siret") else "", lot) if v)
    nom = valeurs.get("nom") or exporteur.passage_a_completer("raison sociale", "En-tête du cadre")
    return [md.Paragraphe([md.Segment("Candidat : ", gras=True), md.Segment(nom, gras=True), md.Segment(f", {suite}" if suite else "")])]


# ─── Écrire ───────────────────────────────────────────────────────────────────────

def _preambule(contenu: dict[str, Any]) -> Iterator:
    """Le cadre n'a pas de rubrique pour lui : en quelques lignes, il vient sous le nom du candidat, sans titre à nous."""
    return exporteur.derouler_preambule(contenu, avec_titre=len(str(contenu.get("preambule") or "").split()) > _BREF)


def _a_la_largeur(blocs: Iterable, largeur: float) -> Iterator:
    """Un dessin prévu pour une page couchée, ou plus large que la place, s'écrit à la largeur de celle-ci."""
    for bloc in blocs:
        if hasattr(bloc, "largeur_cm"):
            tableau = bloc.tableau
            if tableau and sum(tableau["largeurs_cm"]) > largeur:
                part = largeur / sum(tableau["largeurs_cm"])
                tableau = {**tableau, "largeurs_cm": [l * part for l in tableau["largeurs_cm"]]}
            bloc = replace(bloc, largeur_cm=largeur if bloc.paysage else min(bloc.largeur_cm, largeur), paysage=False, tableau=tableau)
        yield bloc


def _places_dessous(el) -> list:
    """« [À compléter par l'entreprise] », seul sous le titre ou la consigne : la réponse le remplace. La puce vide qui finissait la liste de
    l'acheteur s'en va aussi : elle se lirait seule, sous la réponse."""
    return [p for p in takewhile(_vide_ou_champ, el.itersiblings())
            if p.tag == qn("w:sdt") or not _rien(_texte(p)) or p.find(f"{qn('w:pPr')}/{qn('w:numPr')}") is not None and not _texte(p).strip() and not _porte(p)]


def _vide_ou_champ(el) -> bool:
    """Un paragraphe où rien n'est écrit, ou le champ de Word qui n'a que son invite."""
    return el.tag == _P and _vierge(el) or el.tag == qn("w:sdt") and invite_a_ecrire(_texte(el))


def _hors_du_champ(el, bord: int) -> Any:
    """Un titre seul dans son champ de Word : la réponse s'écrit devant (`bord` 0) ou après (-1) le champ, pas dedans."""
    while el.getparent().tag == qn("w:sdtContent") and el.getparent()[bord] is el:
        el = el.getparent().getparent()
    return el


def _ecrire(greffe: Greffe, place: _Place, map_image: bytes | None, map_caption: str | None, caracteres: Caracteres) -> None:
    def rendre(doc) -> None:
        exporteur.poser(doc, _a_la_largeur(chain.from_iterable(place.blocs), place.largeur_cm), map_image=map_image, map_caption=map_caption,
                        caracteres=caracteres)
        exporteur.passer_en([doc.element.body], caracteres)

    ecrits = greffe.ecrire(rendre, place.largeur_cm)
    if not ecrits:
        return
    if place.genre == "avant":
        if place.el.tag == _P and (pr := place.el.pPr) is not None and pr.pageBreakBefore_val:      # la page tourne avant eux, pas après
            pr.pageBreakBefore_val = None
            if ecrits[0].tag != _P:
                ecrits.insert(0, OxmlElement("w:p"))
            ecrits[0].get_or_add_pPr().pageBreakBefore_val = True
        _hors_du_champ(place.el, 0).addprevious(ecrits[0])
        for avant, el in zip(ecrits, ecrits[1:]):
            avant.addnext(el)
        ecrits[-1].addnext(OxmlElement("w:p"))                  # sans elle, le premier titre de l'acheteur touchait le préambule
        return
    if place.genre == "apres":
        apres = _hors_du_champ(place.el, -1)
        if place.petite is not None:
            _ajouter_au_paragraphe(place.petite.find(_P), CI_DESSOUS)
            if ecrits[0].tag == _P and ecrits[0].get_or_add_pPr().spacing_before is None:
                ecrits[0].pPr.spacing_before = Pt(SOUS_LA_CASE)
        if touche_la_suite(apres):
            _eloigner(ecrits[-1])
        for p in pointilles_dessous(apres):
            sans_pointilles(p)
        for p in _places_dessous(apres):
            p.getparent().remove(p)
        for el in ecrits:
            apres.addnext(el)
            apres = el
        if apres.tag == _TBL and (suivant := apres.getnext()) is not None and suivant.tag == _TBL:
            apres.addnext(OxmlElement("w:p"))                   # Word réunirait les deux tableaux
        return
    cellule = place.el
    if place.genre == "rangee":
        cellule = _nouvelle_rangee(place.el)
    for p in [p for p in cellule if p.tag == _P or _vide_ou_champ(p)]:
        cellule.remove(p)
    cellule.extend(ecrits)
    _sans_en_tete_repete(cellule)
    if ecrits[-1].tag != _P:
        cellule.append(OxmlElement("w:p"))                      # une cellule finit par un paragraphe
    if ecrits[0].tag == _P:
        # LibreOffice tient d'un bloc un tableau dont la première ligne se dit « solidaire de la suivante » : une page restait blanche
        _solidaire(ecrits[0], False)
    _aerer(cellule)
    _laisser_grandir(cellule.getparent())


def pointilles_dessous(el) -> list:
    """Des lignes, ou des pages, de « …………… » pour écrire à la main sous cet élément."""
    return [p for p in takewhile(lambda suivant: suivant.tag == _P and _vierge(suivant), el.itersiblings()) if _texte(p) and _rien(_texte(p))]


def sans_pointilles(p) -> None:
    """Le paragraphe reste, vide, et le saut de page qu'il porte aussi."""
    for run in p.iter(qn("w:r")):
        for x in [x for x in run if x.tag in (_T, _TAB) or x.tag == qn("w:br") and x.get(qn("w:type")) not in ("page", "column")]:
            run.remove(x)


def touche_la_suite(el) -> bool:
    """Le titre suivant de l'acheteur vient sans une ligne vide après l'endroit où l'on écrit."""
    suivant = [el, *_places_dessous(el)][-1].getnext()
    if suivant is not None and suivant.tag == qn("w:sdt"):       # « PERFORMANCES ENVIRONNEMENTALES », dans un champ de Word
        suivant = next(_corps([suivant]), None)
    return suivant is not None and suivant.tag == _P and not _rien(_texte(suivant)) and not saut_de_page(suivant)


def _eloigner(dernier) -> None:
    if dernier.tag == _P:
        dernier.get_or_add_pPr().spacing_after = Pt(AIR)


def _solidaire(p, oui: bool) -> None:
    """« Paragraphes solidaires » : celui-ci reste sur la page du suivant."""
    pr = p.get_or_add_pPr()
    for deja in pr.findall(qn("w:keepNext")):
        pr.remove(deja)
    solidaire = OxmlElement("w:keepNext")
    solidaire.set(qn("w:val"), "1" if oui else "0")
    pr.append(solidaire)                                        # `enregistrer` range les propriétés dans leur ordre


def _aerer(cellule) -> None:
    """Un peu d'air entre le texte et les filets, si le cadre n'en a pas prévu. Un .rtf converti met les marges du tableau à zéro : les puces
    tombaient sur le filet de gauche."""
    pr = cellule.find(qn("w:tcPr"))
    if pr is None:
        pr = OxmlElement("w:tcPr")
        cellule.insert(0, pr)
    marges, tableau = pr.find(qn("w:tcMar")), next(a for a in cellule.iterancestors() if a.tag == _TBL).find(f"{qn('w:tblPr')}/{qn('w:tblCellMar')}")
    a_poser = {} if marges is not None else {"w:top": 80, "w:bottom": 80}
    for cote, autre_nom in (("w:left", "w:start"), ("w:right", "w:end")):
        dites = [m for ou in (marges, tableau) if ou is not None for nom in (cote, autre_nom) if (m := ou.find(qn(nom))) is not None]
        if dites and _entier(dites[0]) < _MARGES_CELLULE // 4:
            a_poser[cote] = _MARGES_CELLULE // 2
            if marges is not None and dites[0].getparent() is marges:
                marges.remove(dites[0])
    if a_poser and marges is None:
        marges = OxmlElement("w:tcMar")
        pr.append(marges)
    for cote, twips in a_poser.items():
        marge = OxmlElement(cote)
        marge.set(qn("w:w"), str(twips))
        marge.set(qn("w:type"), "dxa")
        marges.append(marge)


def _sans_en_tete_repete(cellule) -> None:
    """Dans une case, Word ne répète pas l'en-tête d'un tableau ; LibreOffice, qui fait le PDF, le répétait, et perdait parfois toutes les
    rangées d'après au bas de la page (`tests/test_tableaux_dans_le_pdf.py`)."""
    for en_tete in list(cellule.iter(qn("w:tblHeader"))):
        en_tete.getparent().remove(en_tete)


def _detacher_des_proprietes(doc) -> None:
    """Un grand titre de l'acheteur écrit dans le champ « Titre » ou « Objet » du fichier : Word y remettrait les nôtres (vu : « PERFORMANCES
    ENVIRONNEMENTALES » devenu « Lot 01 », sur sa page et dans l'en-tête des suivantes)."""
    for partie in (doc.part, *(rel.target_part for rel in doc.part.rels.values() if rel.reltype in (RT.HEADER, RT.FOOTER))):
        for lien in [x for x in partie.element.iter(qn("w:dataBinding")) if "coreProperties" in (x.get(qn("w:xpath")) or "")]:
            lien.getparent().remove(lien)


def _oublier_les_proprietes(doc) -> None:
    """Le titre, l'auteur et les dates du modèle de l'acheteur. LibreOffice en range la partie sous un autre type de lien, que
    python-docx ne reconnaît pas : le fichier en portait deux du même nom."""
    liens = doc.part.package.rels
    for ident in [i for i, lien in liens.items() if not lien.is_external and lien.target_part.partname == "/docProps/core.xml"]:
        del liens[ident]


def _nouvelle_rangee(modele):
    """Une rangée d'une seule cellule, sur toute la largeur, après `modele`, avec ses filets."""
    tableau = next(a for a in modele.iterancestors() if a.tag == _TBL)
    colonnes = _colonnes(tableau)
    etendues = sum(_entier(tc.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}"), "w:val") or 1 for tc in _cellules(modele))
    tr, tc, pr = OxmlElement("w:tr"), OxmlElement("w:tc"), OxmlElement("w:tcPr")
    largeur, etendue = OxmlElement("w:tcW"), OxmlElement("w:gridSpan")
    largeur.set(qn("w:w"), str(sum(colonnes)))
    largeur.set(qn("w:type"), "dxa" if any(colonnes) else "auto")
    etendue.set(qn("w:val"), str(max(len(colonnes), etendues, 1)))
    pr.extend((largeur, etendue))
    if (filets := _cellules(modele)[-1].find(f"{qn('w:tcPr')}/{qn('w:tcBorders')}")) is not None:
        pr.append(deepcopy(filets))
    tc.append(pr)
    tr.append(tc)
    modele.addnext(tr)
    return tc


def _laisser_grandir(tr) -> None:
    """La rangée prend la hauteur de son texte, et passe d'une page à l'autre."""
    pr = tr.find(qn("w:trPr"))
    for nom in ("w:trHeight", "w:cantSplit"):
        for el in pr.findall(qn(nom)) if pr is not None else ():
            pr.remove(el)


def _tenir_sur_sa_page(lignes: list[_Ligne], reperes: list[Repere], chapitres: Collection[str]) -> None:
    """Un chapitre dont l'acheteur compte les pages, dans une rangée de son tableau : elle passe tout entière à la page suivante plutôt que de
    se couper. Plus longue que la page, elle se coupe quand même."""
    for i, chapitre, section in reperes:
        if section is None and lignes[i].tableau is not None and chapitre.id in chapitres:
            pr = lignes[i].el.get_or_add_trPr()
            if pr.find(qn("w:cantSplit")) is None:
                pr.insert(0, OxmlElement("w:cantSplit"))


def _resserrer(lignes: list[_Ligne], reperes: list[Repere], ecrites: set[int]) -> None:
    """La place laissée pour écrire à la main (lignes vides, hauteurs de rangée) n'a plus d'objet sous chaque titre du plan."""
    serrees = _a_resserrer(lignes, reperes)
    for ligne in serrees:
        if ligne.tableau is not None:
            _laisser_grandir(ligne.el)
    for p in _vides_de_trop(lignes, serrees, ecrites):
        p.getparent().remove(p)
    for ligne in _avec_leur_reponse(lignes, reperes, ecrites):
        for p in ligne.el.iter(_P):
            _solidaire(p, True)


def _a_resserrer(lignes: list[_Ligne], reperes: list[Repere]) -> list[_Ligne]:
    """Du premier titre du plan jusqu'à l'endroit où l'on signe."""
    debut, dernier = min(i for i, _, _ in reperes), max(i for i, _, _ in reperes)
    signature = next((i for i in range(dernier + 1, len(lignes)) if any(se_signe(cle) for cle in lignes[i].cles)), len(lignes))
    return lignes[debut:signature]


def _avec_leur_reponse(lignes: list[_Ligne], reperes: list[Repere], ecrites: set[int]) -> list[_Ligne]:
    """Chaque titre et ses consignes, jusqu'à celle qui précède la réponse : ils restent sur la page de celle-ci. Une question dans sa rangée
    (`cadre_questions`) tient à celle d'après ; pas la première d'un tableau, que LibreOffice ne couperait plus. L'image que l'acheteur met
    juste au-dessus de son titre reste avec lui : elle finissait seule en bas de la page d'avant."""
    solidaires = []
    for i, _, _ in reperes:
        au_dessus = lignes[i - 1] if i else None
        if au_dessus is not None and lignes[i].tableau is au_dessus.tableau is None and au_dessus.vierge and _dessine(au_dessus.el):
            solidaires.append(au_dessus)
        for ligne in takewhile(lambda ligne: ligne.tableau is None, lignes[i:i + _CONSIGNES]):
            solidaires.append(ligne)
            if id(ligne.el) in ecrites:
                break
        tableau, ecrite = lignes[i].tableau, [any(id(tc) in ecrites for tc in _cellules(ligne.el)) for ligne in lignes[i:i + 2]]
        if tableau is not None and i and lignes[i - 1].tableau is tableau and ecrite == [False, True] and lignes[i + 1].tableau is tableau:
            solidaires.append(lignes[i])
    return solidaires


def _vides_de_trop(lignes: list[_Ligne], serrees: list[_Ligne], ecrites: set[int]) -> list:
    """Les lignes vides à retirer : une au plus entre deux textes ; dans une cellule, aucune au début ni à la fin ; aucune en fin de document,
    où la réponse la pousserait sur une feuille de plus."""
    lignes, serrees = ([x for x in ici if x.el.getparent() is not None] for ici in (lignes, serrees))       # « [À compléter] » est déjà parti
    retirees, suite = [], []
    for ligne in [*serrees, _Ligne(None, tableau=serrees)]:
        if ligne.tableau is None:
            suite.append(ligne.el)
            continue
        retirees += _en_trop(suite, garder_un=False)            # un tableau : la ligne vide qui le suit l'éloigne du titre d'après
        suite = []
        for tc in _cellules(ligne.el) if ligne.el is not None else ():
            if id(tc) not in ecrites:
                retirees += _en_trop([p for p in tc if p.tag == _P], garder_un=True)
    # poussée seule sur la page suivante, une ligne vide y laisserait une feuille blanche avant celle qui tourne
    seules = [avant.el for avant, ligne in pairwise(serrees) if ligne.tableau is avant.tableau is None and saut_de_page(ligne.el) == "avant"]
    if serrees and serrees[-1] is lignes[-1]:
        seules += [ligne.el for ligne, avant in takewhile(lambda deux: deux[0].tableau is deux[1].tableau is None and deux[0].vide,
                                                          pairwise(reversed(serrees)))]
    return retirees + [p for p in seules if _rien(_texte(p)) and not _porte(p) and not any(p is deja for deja in retirees)]


def _en_trop(paragraphes: list, *, garder_un: bool) -> list:
    precedent_vide, retires = garder_un, []
    for p in paragraphes:
        vide = _rien(_texte(p)) and not _porte(p)
        suivant, avant = p.getnext(), next((x for x in p.itersiblings(preceding=True) if x not in retires), None)
        if vide and (precedent_vide and suivant is not None or garder_un and suivant is None and avant is not None and avant.tag == _P):
            retires.append(p)
        else:
            precedent_vide = vide
    return retires
