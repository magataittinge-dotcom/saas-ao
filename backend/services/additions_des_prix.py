"""Ce que le total d'un tableau de prix n'additionne pas, ou additionne deux fois. L'acheteur écrit les formules de son cadre, et se trompe :
« =SUM(F71:F85) » quand le chapitre commence à la ligne 65, un total qui saute l'installation de chantier. L'entreprise s'engage sur ce total,
à prix forfaitaire : la ligne oubliée serait faite sans être payée.

Des faits, lus dans les formules, avant même qu'un prix y soit : quelles lignes, sous quel total. Jamais un avis sur un prix. Une formule qui
n'est pas une simple addition (une condition, une somme divisée par deux) couvre tout ce qu'elle cite, et ne compte rien deux fois : dans le
doute, rien n'est dit. Une option, une variante, une tranche qui a son propre total ne sont pas des oublis ; son total qui reprend au
passage celui du marché (« =SUM(E258:E275) », le total du marché à la ligne 262) est une erreur. À l'inverse, une prestation supplémentaire
rangée dans les lignes que le seul total additionne entre dans le prix de base : l'entreprise paraîtrait plus chère que celle qui l'a vu.

Un mot à la place d'une quantité (« PM ») que la formule multiplie met la ligne, puis le total, en erreur dès que le prix y est : cela se dit
aussi, parce que l'entreprise ne peut pas corriger une feuille que l'acheteur a verrouillée. De même un montant qui reprend le prix unitaire
(« =J16 ») à côté d'une quantité de 12 : le total en est faussé pour tous les candidats."""
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import islice, permutations
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

from openpyxl.utils import column_index_from_string, get_column_letter

from services.accords import enumerer
from services.dpgf_ouvrages import norm, onglets_du_lot
from services.garde_archives import controler_tableur
from services.lecture_ods import onglets_ods
from services.lecture_xls import feuilles_xls, formules_xls, ouvrir_xls
from services.lecture_xlsx import ouvrir_xlsx
from services.texte_libre import abreger

TABLEURS = (".xlsx", ".xlsm", ".xls", ".ods")
_LIGNES, _COLONNES = 5_000, 40      # lues par onglet
_FORMULES = 12_000                  # par classeur
_PAS = 3_000_000                    # additions suivies, au plus : un fichier hostile en enchaînerait sans fin
_CASES = 500_000                    # cases parcourues, au plus, pour chercher les options qu'un total compte
_MIN_LIGNES = 3                     # en deçà, un tableau n'a rien à oublier
_UNITE = 12                         # caractères, au plus : « m² », « Ens. », « Forfait »
_NOMMEES = 4                        # groupes de lignes nommés dans une phrase

_REF = r"(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?\$?([A-Z]{1,3})\$?(\d{1,7})(?::\$?([A-Z]{1,3})\$?(\d{1,7}))?(?![\w(])"
_PLAGE = re.compile(_REF)
_CASE = r"[A-Z]{1,3}\d{1,7}"
_PRODUIT = re.compile(rf"(?:IF\({_CASE}=\"\",(?:\"\"|0),)?(?:ROUND\()?({_CASE}(?:\*{_CASE})+)(?:,\d\))?\)?")        # « =D9*E9 », « =IF(E9="","",D9*E9) »
_NOMBRE = re.compile(r"[-+]?[\d\s.,]+%?")                                     # un nombre saisi en texte se multiplie quand même
_LIEN = re.compile(r"\s*(?:SUM\s*\(|SUBTOTAL\s*\(\s*(?:10)?9\s*,|[+,()\s])")
# « =C175 », « =CONCATENATE("Sous total : ",B16) » : le titre d'un chapitre, recopié devant son total ou au récapitulatif
_MORCEAU = re.compile(r'"([^"]*)"|\$?([A-Z]{1,3})\$?(\d{1,7})(?![\w(:])')
_TITRE_RECOPIE = re.compile(rf"\+?(?:CONCAT(?:ENATE)?\()?(?:{_MORCEAU.pattern})(?:\s*[&,]\s*(?:{_MORCEAU.pattern}))*\)?")
_ARRONDI = re.compile(r"^\s*ROUND\s*\((.*),\s*\d\s*\)\s*$", re.S)
_TOTAL = re.compile(r"\btota(?:l|ux)\b|^montant (?:h ?t|hors taxes?|global|du lot|des travaux)\b")
_SOUS_TOTAL = re.compile(r"\b(?:sous|s) tota(?:l|ux)\b|\btotal (?:h ?t )?\d+(?: \d+)*$")            # « TOTAL 2.4 » : celui du chapitre 2.4
_TVA, _TTC = re.compile(r"\bt ?v ?a\b"), re.compile(r"\bt ?t ?c\b|\btoutes taxes\b")
_HT, _SANS_NOM = re.compile(r"\bh ?t\b|\bhors taxes?\b"), re.compile(r"\b(?:sous|s|total|h ?t|hors|taxes?|du|de|des|la|le|chapitre|partie|poste)\b|[^a-z]")
_A_PART = re.compile(r"\b(?:options?|optionnel\w*|variantes?|p ?s ?e ?\d*|(?:plus|moins) values?|non compris\w*|facultati\w*|eventuel\w*|supplementaires?|alternati\w*|"
                     r"pour memoire|p ?m|bpu|bordereau)\b")
# « PSE 1 : vernissage… », « Option n°1 : Luminaires », « Reprise des tableaux (Option) » ; pas l'isolant en polystyrène expansé, lui aussi « PSE »
_EN_OPTION = re.compile(r"^[\W\d]*(?:P\.?S\.?E\b\.?|options?\b|variantes?\b|prestations?\s+suppl[ée]mentaires?\b)(?!\s+d(?:e|es|u)\b|\s+d['’])"
                        r"|\((?:en\s+)?(?:option|PSE|variante)(?:\s*n?\s*[°o]?\s*\d+)?\)", re.I)
_PAS_UNE_OPTION = re.compile(r"\b(?:voir|hors|sans|non compris\w*|pour m[ée]moire|isolant\w*|polystyr\w*|[ée]p(?:aisseur)?|mm)\b", re.I)

Case = tuple[str, int, int]         # onglet, colonne, ligne


class Additions(NamedTuple):
    onglet: str
    rang: int                               # celui de l'onglet dans le classeur
    total: int                              # la ligne du total
    oubliees: list[tuple[str, list[int]]]   # désignation, ses lignes
    repetees: list[int]
    ttc: list[tuple[int, tuple[int, ...]]]  # la ligne d'un total TTC, celles qu'il additionne à la place des siennes
    mots: dict[tuple[str, int], list[int]]  # un mot là où il faut un nombre, la ligne du total qu'il met en erreur (0 : aucun) → ses lignes
    chiffres: frozenset[int]                # le rang de tous les onglets de prix du classeur
    recapitulatif: str = ""                 # l'onglet où s'écrit ce total, quand ce n'est pas celui des prix
    chacune: int = 0                        # combien de fois, au moins, il compte chaque ligne, quand il les répète toutes
    options: list[tuple[int, int, int]] = []    # le total d'une option, la ligne où son addition commence, le total du marché pris au passage
    melees: tuple[int, list[tuple[str, list[int]]]] = (0, [])       # le total de base, et les options qu'il compte avec le reste
    sans_quantite: dict[str, list[int]] = {}    # la colonne où un montant reprend le prix unitaire sans sa quantité → ses lignes


class _Trop(Exception):
    """Un classeur que personne n'a écrit à la main."""


def relire(chemin: str) -> list[Additions]:
    """Par onglet de prix dont un total ne tombe pas sur ses lignes. Vide : rien à dire, ou rien de sûr. À jouer hors de l'API."""
    fichier = Path(chemin)
    if fichier.suffix.lower() not in TABLEURS:
        return []
    controler_tableur(fichier)
    try:
        return _Classeur(fichier).relire()
    except _Trop:
        return []


def a_dire(chemin: str, cible: Optional[str] = None, libelle_lot: Optional[str] = None, cite: bool = False) -> list[str]:
    """Les phrases du tableau vierge de l'acheteur. `cible` : dans un classeur de plusieurs lots, les onglets de ce lot seulement."""
    lues = relire(chemin)
    chiffres = lues[0].chiffres if lues else frozenset()
    if lues and cible is not None:
        chiffres &= (du_lot := set(onglets_du_lot(Path(chemin), cible, libelle_lot, cite)))
        lues = [a for a in lues if a.rang in du_lot]
    return [f"Onglet « {a.onglet} » : {p}" if len(chiffres) > 1 else p for a in lues for p in phrases(a)]


def phrases(a: Additions) -> list[str]:
    """« Le total de la ligne 47 n'additionne pas « Installation de chantier » (ligne 9) »."""
    dites = []
    total = f"Le total de la ligne {a.total}" + (f" de l'onglet « {a.recapitulatif} »" if a.recapitulatif else "")
    if a.oubliees:
        noms = [(f"« {nom} » " if nom else "") + f"({_lignes(lignes)})" for nom, lignes in a.oubliees[:_NOMMEES]]
        reste = sum(len(lignes) for _, lignes in a.oubliees[_NOMMEES:])
        dites.append(f"{total} n'additionne pas " + enumerer(noms + ([f"{reste} autre{'s' * (reste > 1)} ligne{'s' * (reste > 1)}"] if reste else [])))
    if a.chacune:
        dites.append(f"{total} compte au moins {a.chacune} fois chacune des {len(a.repetees)} lignes qu'il additionne")
    elif a.repetees:
        dites.append(f"{total} compte plusieurs fois {'la' if len(a.repetees) == 1 else 'les'} {_lignes(a.repetees)}")
    ailleurs: dict[tuple[int, ...], list[int]] = defaultdict(list)
    for ligne, prises in a.ttc:
        ailleurs[prises].append(ligne)
    for prises, lignes in ailleurs.items():
        dites.append(f"{'Le total TTC de la' if len(lignes) == 1 else 'Les totaux TTC des'} {_lignes(lignes)} {'additionne' if len(lignes) == 1 else 'additionnent'} {'la' if len(prises) == 1 else 'les'} "
                     f"{_lignes(list(prises))}, pas le hors taxes et la TVA écrits juste au-dessus")
    for option, debut, general in a.options:
        dites.append(f"Le total de la ligne {option} additionne depuis la ligne {debut} : il ajoute à ses propres lignes le total de la ligne {general}")
    if a.melees[1]:
        noms = [f"« {nom} » ({_lignes(lignes)})" for nom, lignes in a.melees[1][:_NOMMEES]]
        reste = sum(len(lignes) for _, lignes in a.melees[1][_NOMMEES:])
        dites.append(f"Le total de la ligne {a.melees[0]} compte aussi " + enumerer(noms + ([f"{reste} autre{'s' * (reste > 1)} ligne{'s' * (reste > 1)} en option"] if reste else []))
                     + " : ce n'est pas celui de l'offre de base seule")
    for colonne, lignes in a.sans_quantite.items():
        seule = len(lignes) == 1
        dites.append(f"{'Le montant de la' if seule else 'Les montants des'} {_lignes(lignes)}, colonne {colonne}, {'reprend' if seule else 'reprennent'} le prix unitaire "
                     f"sans le multiplier par la quantité : le total ne compte qu'une unité de {'cet ouvrage' if seule else 'chacun de ces ouvrages'}")
    for (mot, total), lignes in a.mots.items():
        seule = len(lignes) == 1
        dites.append(f"« {mot} » est écrit {'à la' if seule else 'aux'} {_lignes(lignes)}, là où la formule attend un nombre : une fois {'son' if seule else 'leur'} prix rempli, "
                     + (f"{'elle' if seule else 'elles'} et le total de la ligne {total} affichent une erreur de calcul" if total
                        else f"{'elle affiche' if seule else 'elles affichent'} une erreur de calcul"))
    return dites


def _lignes(numeros: list[int]) -> str:
    suites: list[list[int]] = []
    for n in numeros:
        suites[-1].append(n) if suites and n == suites[-1][-1] + 1 else suites.append([n])
    dites = [d for s in suites for d in ([f"{s[0]} à {s[-1]}"] if len(s) > 2 else map(str, s))]
    return ("ligne " if len(numeros) == 1 else "lignes ") + (enumerer(dites) if len(dites) <= 8 else ", ".join(dites[:8]) + "…")


def _onglets_xlsx(chemin: Path) -> Iterator[tuple[str, Iterator[list]]]:
    with open(chemin, "rb") as fichier:
        classeur = ouvrir_xlsx(fichier, data_only=False)
        try:
            for feuille in classeur.worksheets:
                rangees = feuille.iter_rows(min_row=1, max_row=_LIGNES, max_col=_COLONNES, values_only=True)
                yield feuille.title, ([getattr(v, "text", v) for v in valeurs] for valeurs in rangees)         # `text` : une formule matricielle
        finally:
            classeur.close()


def _onglets_xls(chemin: Path) -> Iterator[tuple[str, Iterator[list]]]:
    classeur = ouvrir_xls(chemin)
    for rang, feuille in enumerate(feuilles_xls(classeur)):
        formules = formules_xls(classeur, rang)
        if None in formules.values():
            raise _Trop                 # une seule qui ne se relit pas, et une ligne passerait pour oubliée
        yield feuille.name, ([f"={formules[n + 1, k + 1]}" if (n + 1, k + 1) in formules else c.value for k, c in enumerate(feuille.row(n)[:_COLONNES])]
                             for n in range(min(feuille.nrows, _LIGNES)))


def _onglets_ods(chemin: Path) -> Iterator[tuple[str, Iterator[list]]]:
    for nom, lignes in onglets_ods(chemin, lignes_vides_exactes=True, formules=True):
        yield nom, (valeurs[:_COLONNES] for valeurs in islice(lignes, _LIGNES))


class _Classeur:
    def __init__(self, chemin: Path):
        self.formules: dict[Case, str] = {}
        self.textes: dict[tuple[str, int], dict[int, str]] = defaultdict(dict)       # onglet, ligne → colonne → texte
        self.nombres: set[Case] = set()                                              # les quantités de l'acheteur
        self.uns: set[Case] = set()
        self.onglets: list[str] = []
        self._lire(chemin)
        self.additions = {c: p for c, f in self.formules.items() if (p := _additionnees(f))}
        self.prix = self._les_prix()
        self.chiffres = frozenset(r for r, o in enumerate(self.onglets) if o in {p[0] for p in self.prix})
        self.rangs: dict[tuple[str, int], list[int]] = defaultdict(list)            # onglet, colonne → les lignes qui comptent
        for onglet, colonne, ligne in sorted(self.formules):
            self.rangs[onglet, colonne].append(ligne)
        self.vus: dict[Case, tuple[Counter, frozenset]] = {}
        self.pas = self.cases = 0

    def _lire(self, chemin: Path) -> None:
        with open(chemin, "rb") as fichier:
            zippe = fichier.read(2) == b"PK"         # un .xlsx renommé .xls reste un .xlsx
        for titre, lignes in (_onglets_ods if zippe and chemin.suffix.lower() == ".ods" else _onglets_xlsx if zippe else _onglets_xls)(chemin):
            self.onglets.append(titre)
            for n, valeurs in enumerate(lignes, 1):
                for k, valeur in enumerate(valeurs, 1):
                    if isinstance(valeur, (int, float)) and valeur:
                        self.nombres.add((titre, k, n))
                        if valeur == 1:
                            self.uns.add((titre, k, n))
                    if not isinstance(valeur, str) or not valeur.strip():
                        continue
                    if not valeur.startswith("="):
                        self.textes[titre, n][k] = valeur.strip()
                        if _NOMBRE.fullmatch(valeur) and re.search(r"[1-9]", valeur):
                            self.nombres.add((titre, k, n))
                    elif len(valeur) <= 2_000:
                        self.formules[titre, k, n] = valeur[1:]
                        if len(self.formules) > _FORMULES:
                            raise _Trop
        for (titre, k, n), formule in self.formules.items():
            if _TITRE_RECOPIE.fullmatch(formule):
                dits = [cite or self.textes.get((titre, int(ligne or 0)), {}).get(column_index_from_string(colonne or "A"), "")
                        for cite, colonne, ligne in _MORCEAU.findall(formule)]
                if dit := " ".join("".join(dits).split()):
                    self.textes[titre, n][k] = dit

    def _les_prix(self) -> set[Case]:
        """« =F9*D9 » : la quantité par le prix unitaire, sur la même ligne. Une surface calculée (« =L×l ») sert à une autre case : pas elle."""
        produits: dict[Case, set[int]] = {}
        for case, formule in self.formules.items():
            onglet, colonne, ligne = case
            citees = [(m[1] or m[2], m[3], int(m[4]), m[5]) for m in _PLAGE.finditer(formule)]
            colonnes = {column_index_from_string(c) for o, c, l, _ in citees if l == ligne and not o}
            if ("*" in formule or "PRODUCT" in formule) and len(colonnes) >= 2 and all(l == ligne and not o for o, _, l, _ in citees):
                produits[case] = colonnes
                if len(colonnes) == 2 and (repris := self._repris(onglet, ligne, colonnes)):
                    self.additions[case] = [repris]
                    del produits[case]
        servent = {(onglet, c, ligne) for (onglet, _, ligne), colonnes in produits.items() for c in colonnes}
        prix = set(produits) - servent
        forfaits = {(o, c, l) for (o, c, l), f in self.formules.items()                    # « =E9 » : au forfait, le prix unitaire est le montant
                    if (m := _PLAGE.fullmatch(f.strip().lstrip("+"))) and not (m[1] or m[2] or m[5]) and int(m[4]) == l}
        colonnes = {p[:2] for p in prix}
        return {p for p in prix | {f for f in forfaits if f[:2] in colonnes} if self._se_chiffre(p, produits.get(p, ()))}

    def _repris(self, onglet: str, ligne: int, colonnes: set[int]) -> Optional[tuple]:
        """Au récapitulatif, « 1 Ens × le total du chapitre, repris de sa ligne » (« =D244*C244 », « =E9 » en D244) : un total repris, pas un prix."""
        for repris, fois in (sorted(colonnes), sorted(colonnes, reverse=True)):
            m = _PLAGE.fullmatch(self.formules.get((onglet, repris, ligne), "").strip().lstrip("+"))
            if m and not (m[1] or m[2] or m[5]) and int(m[4]) != ligne and (onglet, fois, ligne) in self.uns:
                if (onglet, column_index_from_string(m[3]), int(m[4])) in self.formules:
                    return None, repris, ligne, repris, ligne
        return None

    def _se_chiffre(self, prix: Case, citees) -> bool:
        """Une unité, ou une quantité de l'acheteur : la même formule, recopiée jusque sur les titres et les lignes vides, n'y chiffre rien."""
        onglet, colonne, ligne = prix
        textes = self.textes.get((onglet, ligne), {})
        designation = max(textes, key=lambda c: len(textes[c]), default=0)
        return (any(designation < c < colonne and len(t) <= _UNITE and not t[0].isdigit() for c, t in textes.items())
                or any((onglet, c, ligne) in self.nombres or (onglet, c, ligne) in self.formules for c in citees))

    # ── Ce qu'une case additionne ─────────────────────────────────────────

    def _dans(self, onglet: str, plage: tuple) -> Iterator[Case]:
        autre, c1, r1, c2, r2 = plage
        nom = autre.replace("''", "'") if autre else onglet
        for c in range(c1, min(c2, _COLONNES) + 1):
            lignes = self.rangs.get((nom, c), ())
            for i in range(bisect_left(lignes, r1), bisect_right(lignes, r2)):
                yield nom, c, lignes[i]

    def compte(self, case: Case, pile: tuple = (), sauf: frozenset = frozenset()) -> tuple[Counter, frozenset]:
        """(combien de fois chaque prix, les prix que couvre une formule dont le calcul ne se suit pas)."""
        if case in self.prix:
            return Counter((case,)), frozenset()
        if case in pile or case in sauf or len(pile) > 60:
            return Counter(), frozenset()
        if case in self.vus and not sauf:
            return self.vus[case]
        fois, couverts = Counter(), set()
        addition = self.additions.get(case)
        sous_total = "SUBTOTAL" in self.formules[case]                                     # il saute les sous-totaux de sa plage
        for plage in addition or _plages(self.formules[case]):
            for autre in self._dans(case[0], plage):
                if sous_total and "SUBTOTAL" in self.formules[autre]:
                    continue
                siens, vus = self.compte(autre, (*pile, case), sauf)
                self.pas += len(siens) + len(vus) + 1
                if self.pas > _PAS:
                    raise _Trop
                couverts |= vus
                if addition:
                    fois.update(siens)
                else:
                    couverts |= siens.keys()
        resultat = fois, frozenset(couverts)
        if not sauf and not pile:
            self.vus[case] = resultat
        return resultat

    # ── Le total de chaque onglet ─────────────────────────────────────────

    def relire(self) -> list[Additions]:
        totaux = {c for c in self.formules if c not in self.prix and self._est_un_total(c)}
        rendues = []
        for rang, onglet in enumerate(self.onglets):
            a, melees = self._de(onglet, rang, totaux) or self._du_recapitulatif(onglet, rang, totaux), self._options_au_total(onglet, totaux)
            seuls = self._sans_quantite(onglet)
            if a or melees[1] or seuls:
                rendues.append((a or Additions(onglet, rang, 0, [], [], [], {}, self.chiffres))._replace(melees=melees, sans_quantite=seuls))
        return rendues

    def _sans_quantite(self, onglet: str) -> dict[str, list[int]]:
        """Les montants écrits « =J16 » quand leurs voisins sont « =J16*O16 », à côté d'une quantité de l'acheteur qui n'est pas 1. La colonne
        de cette quantité : celle que multiplie la même colonne de montants, sinon celle qui la précède d'autant que chez les autres bâtiments."""
        multiplies: dict[tuple[int, int], Counter] = defaultdict(Counter)           # montant, prix unitaire → quantités
        ecarts: dict[int, Counter] = defaultdict(Counter)                           # prix unitaire → de la quantité au montant
        for o, colonne, ligne in self.prix:
            if o == onglet and len(cites := {c for _, c, l, *_ in _plages(self.formules[o, colonne, ligne]) if l == ligne}) == 2:
                for quantite, unitaire in permutations(cites):
                    multiplies[colonne, unitaire][quantite] += 1
                    ecarts[unitaire][colonne - quantite] += 1
        trouves: dict[str, list[int]] = defaultdict(list)
        for colonne, ligne in sorted((c, n) for (o, c), lignes in self.rangs.items() if o == onglet and ecarts for n in lignes):
            m = _PLAGE.fullmatch(self.formules[o := onglet, colonne, ligne].strip().lstrip("+"))
            if m is None or m[1] or m[2] or m[5] or int(m[4]) != ligne or not ecarts[unitaire := column_index_from_string(m[3])]:
                continue
            siennes = multiplies[colonne, unitaire]
            quantite = siennes.most_common(1)[0][0] if siennes else colonne - ecarts[unitaire].most_common(1)[0][0]
            if (o, quantite, ligne) in self.nombres - self.uns:
                trouves[get_column_letter(colonne)].append(ligne)
        return dict(trouves)

    def _options_au_total(self, onglet: str, totaux: set[Case]) -> tuple[int, list[tuple[str, list[int]]]]:
        """Les lignes en option que compte chaque total de l'onglet : un autre total, qui les laisse de côté, est celui de la base. Elles se
        reconnaissent aussi quand l'acheteur n'a mis aucune formule sur ses lignes, et laisse l'entreprise écrire ses montants."""
        candidats = sorted((c for c in totaux if c[0] == onglet and c in self.additions and not _A_PART.search(self._texte(onglet, c[2]))), key=lambda c: (c[2], c[1]))
        comptees = {c: self._lignes_comptees(c) for c in candidats}
        large = max(map(len, comptees.values()), default=0)
        entiers = [c for c in candidats if len(comptees[c]) * 2 >= large]
        if large < _MIN_LIGNES:
            return 0, []
        les_leurs = [{(o, n) for o, _, n in comptees[c]} for c in entiers]            # le hors taxes et le TTC ont parfois chacun sa colonne
        noms: dict[str, list[int]] = defaultdict(list)
        for ligne in sorted({c[2] for c in comptees[entiers[0]] if c[0] == onglet and all((onglet, c[2]) in lignes for lignes in les_leurs)}):
            if nom := self._en_option(onglet, ligne):
                noms[nom].append(ligne)
        return (entiers[0][2], list(noms.items())) if sum(map(len, noms.values())) * 2 < len(comptees[entiers[0]]) else (0, [])

    def _lignes_comptees(self, total: Case) -> set[Case]:
        """Les cases à chiffrer qu'un total additionne, sous-totaux dépliés."""
        vues, pile = set(), [total]
        while pile:
            case = pile.pop()
            for autre, c1, r1, c2, r2 in self.additions[case]:
                onglet = autre.replace("''", "'") if autre else case[0]
                for c in range(c1, min(c2, _COLONNES) + 1):
                    for ligne in range(r1, min(r2, _LIGNES) + 1):
                        self.cases += 1
                        if self.cases > _CASES:
                            return set()
                        if (vue := (onglet, c, ligne)) not in vues:
                            vues.add(vue)
                            if vue in self.additions:
                                pile.append(vue)
        return {c for c in vues if c in self.prix or c not in self.formules and self._se_chiffre(c, ())}

    def _en_option(self, onglet: str, ligne: int) -> str:
        """Son nom si la ligne se dit en option, ou celui du titre juste au-dessus d'elle."""
        for n in range(ligne, max(0, ligne - 30), -1):
            titre = max(self.textes.get((onglet, n), {}).values(), key=len, default="")
            chiffree = n < ligne and any((onglet, c, n) in self.prix or self._se_chiffre((onglet, c, n), ()) for c in range(1, _COLONNES + 1))
            if chiffree or not re.search(r"[^\W\d_]{3}", titre):
                continue
            if _EN_OPTION.search(titre) and not _PAS_UNE_OPTION.search(titre):
                return abreger(" ".join(titre.split()), 70)
            if n < ligne:
                break
        return ""

    def _du_recapitulatif(self, onglet: str, rang: int, totaux: set[Case]) -> Optional[Additions]:
        """Les prix dans un onglet qui n'a pas de total, et le total dans un autre, qui n'a pas de prix : « Récap DQE »."""
        siens = {p for p in self.prix if p[0] == onglet}
        a_part = {p[0] for p in self.prix}
        candidats = sorted((c for c in totaux if c[0] not in a_part and not _A_PART.search(self._texte(c[0], c[2]))), key=lambda c: (self.onglets.index(c[0]), c[2], c[1]))
        if len(siens) < _MIN_LIGNES or not candidats or any(c[0] == onglet for c in totaux):
            return None
        couverture = {c: fois.keys() | vus for c in candidats for fois, vus in (self.compte(c),)}
        total = max(candidats, key=lambda c: len(couverture[c] & siens))
        pris, ailleurs = couverture[total], set().union(*(vus for c, vus in couverture.items() if c != total))
        attendus = {p for p in siens if p[1] in {c for o, c, _ in pris if o == onglet}}
        if len(pris & siens) * 2 < len(attendus) or len(pris & siens) < _MIN_LIGNES:
            return None
        oubliees, repetees, chacune = self._ecarts_du_total(onglet, total, attendus - pris - ailleurs)
        mots = self._en_mots(onglet, totaux)
        return Additions(onglet, rang, total[2], oubliees, repetees, [], mots, self.chiffres, total[0], chacune) if oubliees or repetees else None

    def _texte(self, onglet: str, ligne: int) -> str:
        return norm(" ".join(self.textes.get((onglet, ligne), {}).values()))

    def _est_un_total(self, case: Case) -> bool:
        dit = self._texte(case[0], case[2])
        return bool(_TOTAL.search(dit)) and not _SOUS_TOTAL.search(dit)

    def _de(self, onglet: str, rang: int, totaux: set[Case]) -> Optional[Additions]:
        siens, ttc, mots = {p for p in self.prix if p[0] == onglet}, self._ttc_d_ailleurs(onglet), self._en_mots(onglet, totaux)
        sans_total = Additions(onglet, rang, 0, [], [], ttc, mots, self.chiffres) if ttc or mots else None
        candidats = sorted((c for c in totaux if c[0] == onglet and not _A_PART.search(self._texte(onglet, c[2]))), key=lambda c: (c[2], c[1]))
        if len(siens) < _MIN_LIGNES or not candidats:
            return sans_total
        couverture = {c: fois.keys() | vus for c in candidats for fois, vus in (self.compte(c),)}
        total = max(candidats, key=lambda c: len(couverture[c] & siens))                   # à égalité le premier : le hors taxes
        pris = couverture[total]
        attendus = {p for p in siens if p[1] in {c for _, c, _ in pris}}
        if len(pris & siens) * 2 < len(attendus) or len(pris & siens) < _MIN_LIGNES - 1:
            return sans_total
        ailleurs = set().union(*(fois.keys() | vus for c in totaux if c != total and self._a_son_compte(c, total, totaux) for fois, vus in (self.compte(c),)))
        oubliees, repetees, chacune = self._ecarts_du_total(onglet, total, attendus - pris - ailleurs)
        options = self._options_qui_enjambent(total, totaux)
        if not (oubliees or repetees or options):
            return sans_total
        return Additions(onglet, rang, total[2], oubliees, repetees, ttc, mots, self.chiffres, "", chacune, options)

    def _options_qui_enjambent(self, total: Case, totaux: set[Case]) -> list[tuple[int, int, int]]:
        """« Total HT PSE » qui additionne de la ligne 258 à la ligne 275, quand le total du marché est à la 262. Partie de ce total même, ce serait
        « le marché, option comprise »."""
        return sorted((ligne, debut, total[2]) for onglet, colonne, ligne in totaux if onglet == total[0] and _A_PART.search(self._texte(onglet, ligne))
                      for autre, c1, debut, c2, fin in self.additions.get((onglet, colonne, ligne), ()) if not autre and c1 == c2 == total[1] and debut < total[2] <= fin)

    def _ecarts_du_total(self, onglet: str, total: Case, absents: set[Case]) -> tuple[list[tuple[str, list[int]]], list[int], int]:
        oubliees = self._nommer(onglet, {p for p in absents if not self._a_part(p, total)}, total)
        fois = {ligne: n for (o, _, ligne), n in self.compte(total)[0].items() if o == onglet}
        repetees = sorted(ligne for ligne, n in fois.items() if n > 1)
        return oubliees, repetees, min(fois.values()) if repetees and len(repetees) == len(fois) >= _MIN_LIGNES else 0

    def _en_mots(self, onglet: str, totaux: set[Case]) -> dict[tuple[str, int], list[int]]:
        trouves: dict[tuple[str, int], list[int]] = defaultdict(list)
        for prix in sorted(p for p in self.prix if p[0] == onglet):
            produit = _PRODUIT.fullmatch(re.sub(r"[$\s]", "", self.formules[prix]))
            textes = self.textes.get((onglet, prix[2]), {})
            mot = next((t for _, c, *_ in _plages(produit[1]) if (t := textes.get(c)) and not _NOMBRE.fullmatch(t)), None) if produit else None
            if mot:
                touches = (c for c in totaux if c[0] == onglet for fois, vus in (self.compte(c),) if prix in fois or prix in vus)
                trouves[abreger(mot, 30), min((c[2] for c in touches), default=0)].append(prix[2])
        return dict(trouves)

    def _ttc_d_ailleurs(self, onglet: str) -> list[tuple[int, tuple[int, ...]]]:
        """« TOTAL TTC » recopié d'un autre bloc avec ses lignes figées (« =SUM(F$160:F$161) » trois tableaux plus bas)."""
        trouves = []
        for (o, colonne, ligne), plages in self.additions.items():
            if o != onglet or not _TTC.search(self._texte(o, ligne)):
                continue
            ht, tva = (o, colonne, ligne - 2), (o, colonne, ligne - 1)
            if not (ht in self.formules and tva in self.formules and _TVA.search(self._texte(o, ligne - 1)) and _HT.search(self._texte(o, ligne - 2))):
                continue
            prises = tuple(sorted({n for autre, c1, r1, c2, r2 in plages if not autre and c1 == c2 == colonne for n in range(r1, min(r2, r1 + 9) + 1)}))
            if prises and all(not p[0] for p in plages) and not {ligne - 1, ligne - 2} & set(prises):
                trouves.append((ligne, prises))
        return sorted(trouves)

    def _a_son_compte(self, autre: Case, total: Case, totaux: set[Case]) -> bool:
        """Un second total (une tranche, un bâtiment, l'autre feuille), pas celui d'un chapitre que le total général devrait reprendre."""
        def chapitres(case: Case) -> int:
            return sum(1 for plage in self.additions.get(case, ()) for c in self._dans(case[0], plage) if c in totaux)
        return autre[0] != total[0] or chapitres(total) < 2 or chapitres(autre) >= 2 or bool(_A_PART.search(self._texte(autre[0], autre[2])))

    def _a_part(self, prix: Case, total: Case) -> bool:
        """Une option le dit elle-même, ou sous un titre qui ouvre, après le total, ce qui n'est pas dedans (« TRANCHE OPTIONNELLE »)."""
        return bool(_A_PART.search(self._titre(prix)) or any(
            _A_PART.search(self._texte(total[0], n)) for n in range(total[2] + 1, prix[2]) if not any((total[0], c, n) in self.prix for c in range(1, _COLONNES + 1))))

    def _titre(self, prix: Case) -> str:
        """Tout ce qui dit de quoi relève cette ligne : elle-même, l'onglet, les titres au-dessus, et le sous-total qui la compte."""
        onglet, _, ligne = prix
        dits, titres = [norm(onglet), self._texte(onglet, ligne)], 0
        for n in range(ligne - 1, max(0, ligne - 60), -1):
            if (texte := self._texte(onglet, n)) and not any((onglet, c, n) in self.prix for c in range(1, _COLONNES + 1)):
                dits.append(texte)
                titres += 1
                if titres == 2:
                    break
        dits += [self._texte(o, l) for (o, c, l) in self.additions if o == onglet and l not in (ligne,) and prix in self.compte((o, c, l))[0]]
        return " ; ".join(dits)

    def _nommer(self, onglet: str, oublies: set[Case], total: Case) -> list[tuple[str, list[int]]]:
        """Le chapitre entier quand tout le chapitre est oublié, sinon la ligne ; une même désignation une seule fois."""
        if not oublies:
            return []
        avec_lui = frozenset(c for c in self.additions if c == total or total in self._citees(c))
        chapitres = []
        for case in self.additions:
            texte = self._texte(onglet, case[2])
            if case[0] == onglet and case not in avec_lui and (not _TOTAL.search(texte) or _SOUS_TOTAL.search(texte) and _SANS_NOM.sub("", texte)):
                siens = self.compte(case, sauf=avec_lui)[0].keys()
                if len(siens) > 0 and siens <= oublies:
                    chapitres.append((case, siens))
        lignes, restent = [], set(oublies)
        for case, siens in sorted(chapitres, key=lambda c: (-len(c[1]), c[0][2])):
            if siens <= restent:
                lignes.append(case[2])
                restent -= siens
        noms: dict[str, list[int]] = defaultdict(list)
        for ligne in sorted({*lignes, *(p[2] for p in restent)}):
            noms[self._designation(onglet, ligne)].append(ligne)
        return list(noms.items())

    def _citees(self, case: Case) -> set[Case]:
        return {c for plage in self.additions[case] if plage[1:3] == plage[3:5] for c in self._dans(case[0], plage)}

    def _designation(self, onglet: str, ligne: int) -> str:
        """Son plus long texte : ni son numéro, ni son unité."""
        textes = [t for t in self.textes.get((onglet, ligne), {}).values() if len(t) > 3 and re.search(r"[^\W\d_]{3}", t)]
        return abreger(" ".join(max(textes, key=len).split()), 70) if textes else ""


def _plages(formule: str) -> list[tuple]:
    return [(m[1] or m[2], column_index_from_string(m[3]), int(m[4]), column_index_from_string(m[5] or m[3]), int(m[6] or m[4])) for m in _PLAGE.finditer(formule)]


def _additionnees(formule: str) -> Optional[list[tuple]]:
    """Les cases d'une formule qui ne fait qu'additionner : « SUM(F9:F30) », « +F8+F12 », « ROUND(SUM(F8,F12),2) ». None : elle fait autre chose."""
    if m := _ARRONDI.match(formule):
        formule = m[1]
    plages, i = [], 0
    while i < len(formule):
        if m := _LIEN.match(formule, i):
            i = m.end()
        elif m := _PLAGE.match(formule, i):
            plages += _plages(m[0])
            i = m.end()
        else:
            return None
    return plages or None
