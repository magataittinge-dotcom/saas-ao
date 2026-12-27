"""Le tableau de prix rendu est-il encore celui de l'acheteur ? Une ligne retirée, une quantité ou un libellé changés, un ancien tableau
rempli après un additif : l'acheteur compare les offres ligne à ligne, et le règlement interdit souvent de toucher à son cadre.

Des faits seulement : une quantité que l'acheteur laisse vide, une désignation que l'entreprise complète (« … - Marque : X ») n'en sont pas.
Les lignes sont celles que `dpgf_checker` a lues (`numero`, `libelle`, `cle`, `numero_de_prix`, `quantites`, `a_chiffrer`)."""
from collections import Counter, defaultdict, deque
from typing import Callable, Iterator, NamedTuple, Optional, Sequence

_TOLERANCE = 0.005          # deux tableurs n'arrondissent pas pareil


class Ecarts(NamedTuple):
    attendues: int                          # lignes à chiffrer de l'acheteur
    reprises: int                           # celles que le tableau rendu porte encore
    retirees: list[tuple[int, str]]
    quantites: list[tuple[int, str]]        # « Fouilles : 150 au lieu de 210 »
    libelles: list[tuple[int, str]]
    ajoutees: list[tuple[int, str]]

    @property
    def un_autre_tableau(self) -> bool:
        return self.reprises * 2 < self.attendues


def comparer(rendu: Sequence, trame: Sequence) -> Ecarts:
    """Numéros de ligne : ceux du tableau rendu, sauf pour les lignes retirées, qui n'y sont plus."""
    paires = _apparier(rendu, trame)
    attendues = [i for i, t in enumerate(trame) if t.a_chiffrer and (t.cle or t.numero_de_prix)]
    retrouvees = [(trame[i], rendu[paires[i]]) for i in attendues if i in paires]
    libelles = [(r.numero, r.libelle) for t, r in retrouvees if not set(t.cle.split()) <= set(r.cle.split())]
    prises = set(paires.values())
    return Ecarts(
        len(attendues), len(retrouvees) - len(libelles),
        retirees=[(trame[i].numero, trame[i].libelle) for i in attendues if i not in paires],
        quantites=[(r.numero, f"{r.libelle} : {dite}") for t, r in retrouvees if (dite := _changee(t.quantites, r.quantites))],
        libelles=libelles,
        ajoutees=[(r.numero, r.libelle) for k, r in enumerate(rendu) if r.a_chiffrer and r.cle and k not in prises])


def la_plus_proche(rendu: Sequence, trames: Sequence[Sequence]) -> Optional[int]:
    """Le rang de la feuille de l'acheteur qui a le plus de libellés en commun avec celle-ci ; None : aucune n'en a."""
    cles = {r.cle for r in rendu if r.a_chiffrer and r.cle}
    communs = [len(cles & {t.cle for t in trame if t.a_chiffrer}) for trame in trames]
    return communs.index(max(communs)) if any(communs) else None


def _apparier(rendu: Sequence, trame: Sequence) -> dict[int, int]:
    """Rang chez l'acheteur → rang dans le tableau rendu. « Fouilles en tranchée » revient dans chaque chapitre : le même chapitre d'abord ;
    aussi souvent des deux côtés, dans l'ordre ; sinon, la même quantité."""
    chapitres = {id(l): titre for lignes in (rendu, trame) for l, titre in zip(lignes, _titres(lignes))}
    paires: dict[int, int] = {}
    prises: set[int] = set()

    def passer(cle: Callable, aussi_souvent: bool = False) -> None:
        restent = [(i, c) for i, t in enumerate(trame) if i not in paires and (c := cle(t))]
        libres = defaultdict(deque)
        for k, r in enumerate(rendu):
            if k not in prises and (c := cle(r)):
                libres[c].append(k)
        fois = Counter(c for _, c in restent)
        inegales = {c for c, n in fois.items() if aussi_souvent and n != len(libres.get(c, ()))}
        for i, c in restent:
            if c not in inegales and libres.get(c):
                paires[i] = libres[c].popleft()
                prises.add(paires[i])

    passer(lambda l: l.cle and (chapitres[id(l)], l.numero_de_prix, l.cle), aussi_souvent=True)
    passer(lambda l: l.cle and (chapitres[id(l)], l.numero_de_prix, l.cle, l.quantites))
    passer(lambda l: l.cle and (chapitres[id(l)], l.numero_de_prix, l.cle))
    passer(lambda l: l.cle and (l.numero_de_prix, l.cle, l.quantites))
    passer(lambda l: l.cle and (l.numero_de_prix, l.cle))
    passer(lambda l: l.cle)
    passer(lambda l: l.numero_de_prix)
    for i in range(1, len(trame)):              # un libellé réécrit, sans numéro : juste après la même voisine
        suivante = paires.get(i - 1, len(rendu)) + 1
        if i not in paires and suivante < len(rendu) and suivante not in prises and rendu[suivante].a_chiffrer and trame[i].a_chiffrer:
            paires[i] = suivante
            prises.add(suivante)
    return paires


def _titres(lignes: Sequence) -> Iterator[tuple[str, str]]:
    """Les deux derniers titres au-dessus de chaque ligne : « Tranche 1 », « Dépose »."""
    titres = ("", "")
    for l in lignes:
        yield titres
        if l.cle and not l.a_chiffrer:
            titres = (titres[1], l.cle)


def _changee(avant: Sequence[Optional[float]], apres: Sequence[Optional[float]]) -> str:
    """« 150 au lieu de 210 », pour la première quantité qui n'est plus celle de l'acheteur."""
    return next((f"{_ecrit(b)} au lieu de {_ecrit(a)}" for a, b in zip(avant, apres)
                 if a and b is not None and abs(a - b) > _TOLERANCE), "")


def _ecrit(n: float) -> str:
    return f"{n:,.3f}".rstrip("0").rstrip(".").replace(",", "\u00a0").replace(".", ",")
