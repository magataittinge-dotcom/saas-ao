"""Les flux d'un conteneur OLE2 (.doc, .xls), lus sans se fier à ce que le fichier annonce ([MS-CFB]).

xlrd ouvre ces conteneurs, mais une chaîne de petits secteurs qui revient sur elle-même l'occupe sans fin, un répertoire entrelacé
aussi (4 Ko suffisent), et au-delà de 249 objets incorporés il échoue. Ici, un secteur ou une entrée ne se lit qu'une fois."""
from struct import unpack, unpack_from
from typing import Optional

SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENTETE = 512
_ENTREE = 128          # une entrée du répertoire
_PETIT = 64            # un secteur du petit flux, où vivent les flux courts
_FLUX = 2              # la sorte d'une entrée qui porte un flux (1 : un dossier, 5 : la racine)


class Ole2Illisible(ValueError):
    """Pas un conteneur OLE2, ou un en-tête abîmé."""


def _entiers(bloc: bytes) -> tuple:
    n = len(bloc) // 4
    return unpack(f"<{n}I", bloc[:4 * n])


def _chaine(table: list, debut: int) -> list:
    """Les secteurs qui se suivent à partir de celui-là, chacun une seule fois."""
    vus: dict = {}
    while debut < len(table) and debut not in vus:
        vus[debut] = None
        debut = table[debut]
    return list(vus)


class Ole2:
    """Les flux que porte la racine d'un conteneur, par leur nom ; pas ceux d'un objet incorporé."""

    def __init__(self, octets: bytes):
        if octets[:8] != SIGNATURE or len(octets) < _ENTETE:
            raise Ole2Illisible("pas un conteneur OLE2")
        puissance, petite_puissance = unpack_from("<HH", octets, 0x1E)
        if puissance not in (9, 12) or 1 << petite_puissance != _PETIT:
            raise Ole2Illisible("taille de secteur inconnue")
        self._octets, self._secteur = octets, 1 << puissance
        repertoire, _, self._seuil, petite_table, _, suite = unpack_from("<6I", octets, 0x30)

        # La table des secteurs : ses 109 premières places dans l'en-tête, les autres de secteur en secteur, tant qu'il en faut pour
        # décrire tout le fichier. Au-delà, la même place répétée ferait lire des Go
        secteurs = -(-len(octets) // self._secteur)
        utiles = secteurs * 4 // self._secteur + 1
        places, vus = [p for p in unpack_from("<109I", octets, 0x4C) if p < secteurs], set()
        while len(places) < utiles and suite < secteurs and suite not in vus:
            vus.add(suite)
            *autres, suite = _entiers(self._lire(suite)) or (secteurs,)
            places += (p for p in autres if p < secteurs)
        self._table = [n for place in places for n in _entiers(self._lire(place))]
        self._petite_table = [n for s in _chaine(self._table, petite_table) for n in _entiers(self._lire(s))]

        self._flux: dict = {}
        self._petit_flux = b""
        self._ranger(self._suite(repertoire))

    def flux(self, *noms: str) -> Optional[bytes]:
        """Le premier de ces flux que porte la racine, None si aucun n'y est."""
        place = next((self._flux[nom.lower()] for nom in noms if nom.lower() in self._flux), None)
        if place is None:
            return None
        debut, taille = place
        if taille >= self._seuil:
            return self._suite(debut)[:taille]
        return b"".join(self._petit_flux[_PETIT * n:_PETIT * (n + 1)] for n in _chaine(self._petite_table, debut))[:taille]

    def _lire(self, n: int) -> bytes:
        return self._octets[self._secteur * (n + 1):self._secteur * (n + 2)]

    def _suite(self, debut: int) -> bytes:
        return b"".join(map(self._lire, _chaine(self._table, debut)))

    def _ranger(self, repertoire: bytes) -> None:
        """Les flux de la racine : ses enfants forment un arbre, chaque entrée mène à deux autres."""
        entrees = [unpack_from("<64sHBxIII36xII", repertoire, i) for i in range(0, len(repertoire) - _ENTREE + 1, _ENTREE)]
        if not entrees:
            raise Ole2Illisible("répertoire introuvable")
        *_, premier, debut, taille = entrees[0]
        self._petit_flux = self._suite(debut)[:taille]
        a_voir, vus = [premier], set()
        while a_voir:
            i = a_voir.pop()
            if i >= len(entrees) or i in vus:
                continue
            vus.add(i)
            nom, longueur, sorte, gauche, droite, _, debut, taille = entrees[i]
            a_voir += (gauche, droite)
            if sorte == _FLUX:
                self._flux[nom[:max(longueur - 2, 0)].decode("utf-16-le", "replace").lower()] = (debut, taille)
