"""Fabrique un conteneur OLE2, celui des .doc et des .xls ([MS-CFB]), sans aucun fichier réel."""
from struct import pack

FIN, LIBRE = 0xFFFF_FFFE, 0xFFFF_FFFF
_SECTEUR_DE_TABLE, _SECTEUR_DE_PLACES = 0xFFFF_FFFD, 0xFFFF_FFFC
_PETIT, _SEUIL = 64, 4096


def _suite(debut: int, n: int) -> list[int]:
    return [*range(debut + 1, debut + n), FIN] if n else []


def ole2(flux: dict[str, bytes], secteur: int = 512) -> bytes:
    """Un conteneur qui porte ces flux ; ceux de moins de 4 096 octets vont dans le petit flux, comme le format l'exige."""
    secteurs, table, par_secteur = [], [], secteur // 4

    def poser(contenu: bytes) -> int:
        n, debut = -(-len(contenu) // secteur), len(secteurs)
        secteurs.extend(contenu[i:i + secteur].ljust(secteur, b"\0") for i in range(0, len(contenu), secteur))
        table.extend(_suite(debut, n))
        return debut if n else FIN

    petits, petite_table, places = b"", [], {}
    for nom, contenu in flux.items():
        if len(contenu) >= _SEUIL:
            places[nom] = poser(contenu)
            continue
        n, debut = -(-len(contenu) // _PETIT), len(petite_table)
        petits += contenu.ljust(n * _PETIT, b"\0")
        petite_table += _suite(debut, n)
        places[nom] = debut if n else FIN

    def entree(nom: str, sorte: int, gauche: int, droite: int, enfant: int, debut: int, taille: int) -> bytes:
        ecrit = (nom + "\0").encode("utf-16-le")
        return pack("<64sHBBIII36xIQ", ecrit, len(ecrit), sorte, 1, gauche, droite, enfant, debut, taille)

    # chaque entrée mène à la suivante, tantôt par sa gauche, tantôt par sa droite
    noms = list(flux)
    repertoire = entree("Root Entry", 5, LIBRE, LIBRE, 1 if noms else LIBRE, poser(petits), len(petits))
    for i, nom in enumerate(noms, start=1):
        voisines = (i + 1 if i < len(noms) else LIBRE, LIBRE)
        repertoire += entree(nom, 2, *(voisines if i % 2 else voisines[::-1]), LIBRE, places[nom], len(flux[nom]))
    debut_repertoire = poser(repertoire)
    n_petite = -(-len(petite_table) // par_secteur)
    debut_petite = poser(pack(f"<{n_petite * par_secteur}I", *petite_table, *[LIBRE] * (n_petite * par_secteur - len(petite_table))))

    # la table se décrit elle-même ; au-delà de 109 secteurs, d'autres secteurs disent où elle est
    n_table = n_places = 0
    while par_secteur * n_table < len(table) + n_table + n_places:
        n_table += 1
        n_places = -(-max(n_table - 109, 0) // (par_secteur - 1))
    a_la_suite = len(secteurs)
    ou = [*range(a_la_suite, a_la_suite + n_table)]
    table += [_SECTEUR_DE_TABLE] * n_table + [_SECTEUR_DE_PLACES] * n_places
    table += [LIBRE] * (par_secteur * n_table - len(table))
    premier = a_la_suite + n_table
    fin = pack(f"<{len(table)}I", *table)
    for k in range(n_places):
        autres = ou[109 + k * (par_secteur - 1):][:par_secteur - 1]
        fin += pack(f"<{par_secteur}I", *autres, *[LIBRE] * (par_secteur - 1 - len(autres)), premier + k + 1 if k + 1 < n_places else FIN)

    puissance = secteur.bit_length() - 1
    entete = pack("<8s16xHHHHH6xIIIIIIIII", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 0x3E, 3 if secteur == 512 else 4, 0xFFFE, puissance, 6,
                  0, n_table, debut_repertoire, 0, _SEUIL, debut_petite, n_petite, premier if n_places else FIN, n_places)
    entete += pack("<109I", *ou[:109], *[LIBRE] * (109 - len(ou[:109])))
    return entete.ljust(secteur, b"\0") + b"".join(secteurs) + fin
