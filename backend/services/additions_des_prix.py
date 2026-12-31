"""Ce que le total d'un tableau de prix n'additionne pas, ou additionne deux fois. L'acheteur écrit les formules de son cadre, et se trompe :
« =SUM(F71:F85) » quand le chapitre commence à la ligne 65, un total qui saute l'installation de chantier. L'entreprise s'engage sur ce total,
à prix forfaitaire : la ligne oubliée serait faite sans être payée.

Des faits, lus dans les formules, avant même qu'un prix y soit : quelles lignes, sous quel total. Jamais un avis sur un prix. Une formule qui
n'est pas une simple addition (une condition, une somme divisée par deux) couvre tout ce qu'elle cite, et ne compte rien deux fois : dans le
doute, rien n'est dit. Une option, une variante, une tranche qui a son propre total ne sont pas des oublis."""
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

from openpyxl.utils import column_index_from_string

from services.accords import enumerer
from services.dpgf_ouvrages import norm, onglets_du_lot
from services.garde_archives import controler_tableur
from services.texte_libre import abreger

TABLEURS = (".xlsx", ".xlsm")
_LIGNES, _COLONNES = 5_000, 40      # lues par onglet
_FORMULES = 12_000                  # par classeur
_PAS = 3_000_000                    # additions suivies, au plus : un fichier hostile en enchaînerait sans fin
_MIN_LIGNES = 3                     # en deçà, un tableau n'a rien à oublier
_UNITE = 12                         # caractères, au plus : « m² », « Ens. », « Forfait »
_NOMMEES = 4                        # groupes de lignes nommés dans une phrase

_REF = r"(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?\$?([A-Z]{1,3})\$?(\d{1,7})(?::\$?([A-Z]{1,3})\$?(\d{1,7}))?(?![\w(])"
_PLAGE = re.compile(_REF)
_LIEN = re.compile(r"\s*(?:SUM\s*\(|SUBTOTAL\s*\(\s*(?:10)?9\s*,|[+,()\s])")
_ARRONDI = re.compile(r"^\s*ROUND\s*\((.*),\s*\d\s*\)\s*$", re.S)
_TOTAL = re.compile(r"\btota(?:l|ux)\b|^montant (?:h ?t|hors taxes?|global|du lot|des travaux)\b")
_SOUS_TOTAL = re.compile(r"\b(?:sous|s) tota(?:l|ux)\b")
_A_PART = re.compile(r"\b(?:options?|optionnel\w*|variantes?|p ?s ?e ?\d*|(?:plus|moins) values?|non compris\w*|facultati\w*|eventuel\w*|supplementaires?|alternati\w*|"
                     r"pour memoire|p ?m|bpu|bordereau)\b")

Case = tuple[str, int, int]         # onglet, colonne, ligne


class Additions(NamedTuple):
    onglet: str
    rang: int                               # celui de l'onglet dans le classeur
    total: int                              # la ligne du total
    oubliees: list[tuple[str, list[int]]]   # désignation, ses lignes
    repetees: list[int]


class _Trop(Exception):
    """Un classeur que personne n'a écrit à la main."""


def relire(chemin: str) -> list[Additions]:
    """Par onglet de prix dont le total ne tombe pas sur ses lignes. Vide : rien à dire, ou rien de sûr. À jouer hors de l'API."""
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
    if lues and cible is not None:
        du_lot = onglets_du_lot(Path(chemin), cible, libelle_lot, cite)
        lues = [a for a in lues if a.rang in du_lot]
    return [f"Onglet « {a.onglet} » : {p}" if len(lues) > 1 else p for a in lues for p in phrases(a)]


def phrases(a: Additions) -> list[str]:
    """« Le total de la ligne 47 n'additionne pas « Installation de chantier » (ligne 9) »."""
    dites = []
    if a.oubliees:
        noms = [(f"« {nom} » " if nom else "") + f"({_lignes(lignes)})" for nom, lignes in a.oubliees[:_NOMMEES]]
        reste = sum(len(lignes) for _, lignes in a.oubliees[_NOMMEES:])
        dites.append(f"Le total de la ligne {a.total} n'additionne pas " + enumerer(noms + ([f"{reste} autre{'s' * (reste > 1)} ligne{'s' * (reste > 1)}"] if reste else [])))
    if a.repetees:
        dites.append(f"Le total de la ligne {a.total} compte plusieurs fois {'la' if len(a.repetees) == 1 else 'les'} {_lignes(a.repetees)}")
    return dites


def _lignes(numeros: list[int]) -> str:
    suites: list[list[int]] = []
    for n in numeros:
        suites[-1].append(n) if suites and n == suites[-1][-1] + 1 else suites.append([n])
    dites = [d for s in suites for d in ([f"{s[0]} à {s[-1]}"] if len(s) > 2 else map(str, s))]
    return ("ligne " if len(numeros) == 1 else "lignes ") + (enumerer(dites) if len(dites) <= 8 else ", ".join(dites[:8]) + "…")


class _Classeur:
    def __init__(self, chemin: Path):
        self.formules: dict[Case, str] = {}
        self.textes: dict[tuple[str, int], dict[int, str]] = defaultdict(dict)       # onglet, ligne → colonne → texte
        self.nombres: set[Case] = set()                                              # les quantités de l'acheteur
        self.onglets: list[str] = []
        self._lire(chemin)
        self.additions = {c: p for c, f in self.formules.items() if (p := _additionnees(f))}
        self.prix = self._les_prix()
        self.rangs: dict[tuple[str, int], list[int]] = defaultdict(list)            # onglet, colonne → les lignes qui comptent
        for onglet, colonne, ligne in sorted(self.formules):
            self.rangs[onglet, colonne].append(ligne)
        self.vus: dict[Case, tuple[Counter, frozenset]] = {}
        self.pas = 0

    def _lire(self, chemin: Path) -> None:
        import openpyxl

        with open(chemin, "rb") as fichier:
            classeur = openpyxl.load_workbook(fichier, read_only=True)
            try:
                for feuille in classeur.worksheets:
                    self.onglets.append(feuille.title)
                    for n, valeurs in enumerate(feuille.iter_rows(min_row=1, max_row=_LIGNES, max_col=_COLONNES, values_only=True), 1):
                        for k, valeur in enumerate(valeurs, 1):
                            valeur = getattr(valeur, "text", valeur)                       # une formule matricielle
                            if isinstance(valeur, (int, float)) and valeur:
                                self.nombres.add((feuille.title, k, n))
                            if not isinstance(valeur, str) or not valeur.strip():
                                continue
                            if not valeur.startswith("="):
                                self.textes[feuille.title, n][k] = valeur.strip()
                            elif len(valeur) <= 2_000:
                                self.formules[feuille.title, k, n] = valeur[1:]
                                if len(self.formules) > _FORMULES:
                                    raise _Trop
            finally:
                classeur.close()

    def _les_prix(self) -> set[Case]:
        """« =F9*D9 » : la quantité par le prix unitaire, sur la même ligne. Une surface calculée (« =L×l ») sert à une autre case : pas elle."""
        produits: dict[Case, set[int]] = {}
        for case, formule in self.formules.items():
            onglet, colonne, ligne = case
            citees = [(m[1] or m[2], m[3], int(m[4]), m[5]) for m in _PLAGE.finditer(formule)]
            colonnes = {column_index_from_string(c) for o, c, l, _ in citees if l == ligne and not o}
            if ("*" in formule or "PRODUCT" in formule) and len(colonnes) >= 2 and all(l == ligne and not o for o, _, l, _ in citees):
                produits[case] = colonnes
        servent = {(onglet, c, ligne) for (onglet, _, ligne), colonnes in produits.items() for c in colonnes}
        prix = set(produits) - servent
        forfaits = {(o, c, l) for (o, c, l), f in self.formules.items()                    # « =E9 » : au forfait, le prix unitaire est le montant
                    if (m := _PLAGE.fullmatch(f.strip().lstrip("+"))) and not (m[1] or m[2] or m[5]) and int(m[4]) == l}
        colonnes = {p[:2] for p in prix}
        return {p for p in prix | {f for f in forfaits if f[:2] in colonnes} if self._se_chiffre(p, produits.get(p, ()))}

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
        return [a for rang, onglet in enumerate(self.onglets) if (a := self._de(onglet, rang, totaux))]

    def _texte(self, onglet: str, ligne: int) -> str:
        return norm(" ".join(self.textes.get((onglet, ligne), {}).values()))

    def _est_un_total(self, case: Case) -> bool:
        dit = self._texte(case[0], case[2])
        return bool(_TOTAL.search(dit)) and not _SOUS_TOTAL.search(dit)

    def _de(self, onglet: str, rang: int, totaux: set[Case]) -> Optional[Additions]:
        siens = {p for p in self.prix if p[0] == onglet}
        candidats = sorted((c for c in totaux if c[0] == onglet and not _A_PART.search(self._texte(onglet, c[2]))), key=lambda c: (c[2], c[1]))
        if len(siens) < _MIN_LIGNES or not candidats:
            return None
        couverture = {c: fois.keys() | vus for c in candidats for fois, vus in (self.compte(c),)}
        total = max(candidats, key=lambda c: len(couverture[c] & siens))                   # à égalité le premier : le hors taxes
        pris = couverture[total]
        attendus = {p for p in siens if p[1] in {c for _, c, _ in pris}}
        if len(pris & siens) * 2 < len(attendus) or len(pris & siens) < _MIN_LIGNES - 1:
            return None
        ailleurs = set().union(*(fois.keys() | vus for c in totaux if c != total and self._a_son_compte(c, total, totaux) for fois, vus in (self.compte(c),)))
        oubliees = self._nommer(onglet, {p for p in attendus - pris - ailleurs if not _A_PART.search(self._titre(p))}, total)
        fois, _ = self.compte(total)
        repetees = sorted({ligne for (o, _, ligne), n in fois.items() if n > 1 and o == onglet})
        return Additions(onglet, rang, total[2], oubliees, repetees) if oubliees or repetees else None

    def _a_son_compte(self, autre: Case, total: Case, totaux: set[Case]) -> bool:
        """Un second total (une tranche, un bâtiment, l'autre feuille), pas celui d'un chapitre que le total général devrait reprendre."""
        def chapitres(case: Case) -> int:
            return sum(1 for plage in self.additions.get(case, ()) for c in self._dans(case[0], plage) if c in totaux)
        return autre[0] != total[0] or chapitres(total) < 2 or chapitres(autre) >= 2 or bool(_A_PART.search(self._texte(autre[0], autre[2])))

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
            if case[0] == onglet and case not in avec_lui and not _TOTAL.search(self._texte(onglet, case[2])):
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
