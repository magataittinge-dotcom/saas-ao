"""Fabrique un .doc de Word 97 à 2003 ([MS-DOC]) sans aucun fichier réel. Dans le texte, les signes de Word : \\r finit un paragraphe,
\\x07 une cellule (deux, une ligne de tableau), \\x13…\\x14…\\x15 un champ et son résultat, \\x0c une page."""
from struct import pack, pack_into

from tests.ole2_fabrique import ole2

_HUIT_BITS = 0x4000_0000
_GRAS, _SUPPRIME = pack("<HB", 0x0835, 1), pack("<H", 0x0800)


def word97(corps: str, zones: tuple = (), supprimes: tuple = (), *, chiffre: bool = False, dans_1table: bool = True, morceau: int = 40,
           supprime: int = 0x81) -> bytes:
    """`zones` : (place dans le corps, texte) de chaque zone de texte ; `supprimes` : (début, fin) de ce que le suivi des modifications
    a supprimé, `supprime` : comment il l'écrit (1 ou 0x81). Les morceaux du texte sont rangés à l'envers, un sur deux sur huit bits,
    comme après quelques enregistrements."""
    en_tete, tables = bytearray(0x400), b""
    pack_into("<H", en_tete, 0, 0xA5EC)
    pack_into("<H", en_tete, 0x0A, 0x0200 * dans_1table | 0x0100 * chiffre)
    texte = corps + "".join(contenu for _, contenu in zones)
    pack_into("<7I", en_tete, 0x4C, len(corps), 0, 0, 0, 0, 0, len(texte) - len(corps))

    flux, places = bytes(en_tete), {}
    for debut in reversed(range(0, len(texte), morceau)):
        part = texte[debut:debut + morceau]
        huit = debut // morceau % 2 == 0 and part.encode("cp1252", "ignore").decode("cp1252") == part
        flux += b"" if huit or len(flux) % 2 == 0 else b"\0"
        places[debut] = (len(flux), 1 if huit else 2)
        flux += part.encode("cp1252" if huit else "utf-16-le")

    # ce qui est supprimé, dans le fichier : une page de mises en forme, un passage supprimé sur deux
    bornes = sorted((place + taille * (max(a, debut) - debut), place + taille * (min(b, debut + morceau) - debut))
                    for a, b in supprimes for debut, (place, taille) in places.items() if a < debut + morceau and b > debut)
    formes = b""
    if bornes:
        flux = flux.ljust(-(-len(flux) // 512) * 512, b"\0")
        page, plates = bytearray(512), [x for borne in bornes for x in borne]
        page[470:474] = bytes([3]) + _SUPPRIME + bytes([supprime ^ 1])      # le contraire
        page[480:487] = bytes([6]) + _GRAS + _SUPPRIME + bytes([supprime])
        pack_into(f"<{len(plates)}I", page, 0, *plates)
        page[4 * len(plates):4 * len(plates) + len(plates) - 1] = bytes(235 if k % 2 else 240 for k in range(len(plates) - 1))
        page[511] = len(plates) - 1
        formes = pack("<III", plates[0], plates[-1], len(flux) // 512)
        flux += page

    debuts = sorted(places)
    pcd = b"".join(pack("<HIH", 0, 2 * places[d][0] | _HUIT_BITS if places[d][1] == 1 else places[d][0], 0) for d in debuts)
    plc = pack(f"<{len(debuts) + 1}I", *debuts, len(texte)) + pcd
    clx = b"\x01" + pack("<H", len(_GRAS)) + _GRAS + b"\x02" + pack("<I", len(plc)) + plc

    n, fins = len(zones), [sum(len(contenu) for _, contenu in zones[:k]) for k in range(len(zones) + 1)]
    ancres = pack(f"<{n + 1}I", *(ancre for ancre, _ in zones), len(corps)) + b"".join(pack("<I22x", 1025 + k) for k in range(n)) if n else b""
    ou = pack(f"<{n + 1}I", *fins) + b"".join(pack("<14xI4x", 1025 + k) for k in range(n)) if n else b""

    en_tete = bytearray(flux[:0x400])
    for place, table in ((0xFA, formes), (0x1A2, clx), (0x1DA, ancres), (0x25A, ou)):
        pack_into("<II", en_tete, place, len(tables), len(table))
        tables += table
    return ole2({"1Table" if dans_1table else "0Table": tables, "WordDocument": (bytes(en_tete) + flux[0x400:]).ljust(4096, b"\0")})
