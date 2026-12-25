"""Fabrique un .doc de Word 97 à 2003 ([MS-DOC]) sans aucun fichier réel. Dans le texte, les signes de Word : \\r finit un paragraphe,
\\x07 une cellule (deux, une ligne de tableau), \\x13…\\x14…\\x15 un champ et son résultat, \\x0c une page.

Word ne distingue les fins d'un tableau que par leurs mises en forme. Pour les écrire : \\x1c finit un paragraphe d'une cellule et \\x1d une
rangée ; dans un tableau imbriqué, \\x18 un paragraphe, \\x1a une cellule et \\x19 une rangée. \\x1b finit une rangée de vingt colonnes, dont
les réglages sont ailleurs."""
from struct import pack, pack_into

from tests.ole2_fabrique import ole2

_HUIT_BITS = 0x4000_0000
_GRAS, _SUPPRIME, _SYMBOLE = pack("<HB", 0x0835, 1), pack("<H", 0x0800), pack("<HHH", 0x6A09, 5, 0xF0A8)
_TABLEAU = pack("<HB", 0x2416, 1)
_IMBRIQUE = _TABLEAU + pack("<HI", 0x6649, 2)
_FINS = {"\r": ("\r", pack("<HB", 0x2416, 0)), "\x07": ("\x07", _TABLEAU), "\x1c": ("\r", _TABLEAU),
         "\x1d": ("\x07", _TABLEAU + pack("<HB", 0x2417, 1) + pack("<HH30x", 0xD608, 31)), "\x1b": ("\x07", pack("<HI", 0x6646, 0)),
         "\x18": ("\r", _IMBRIQUE), "\x1a": ("\r", _IMBRIQUE + pack("<HB", 0x244B, 1)),
         "\x19": ("\r", _IMBRIQUE + pack("<HBHB", 0x244B, 1, 0x244C, 1))}
_PAR_PAGE = 7


def word97(corps: str, zones: tuple = (), supprimes: tuple = (), *, symboles: tuple = (), chiffre: bool = False, dans_1table: bool = True,
           morceau: int = 40, supprime: int = 0x81) -> bytes:
    """`zones` : (place dans le corps, texte) de chaque zone de texte ; `supprimes` : (début, fin) de ce que le suivi des modifications
    a supprimé, `supprime` : comment il l'écrit (1 ou 0x81) ; `symboles` : la place des « ( » pris dans une police de symboles. Les
    morceaux du texte sont rangés à l'envers, un sur deux sur huit bits, comme après quelques enregistrements."""
    en_tete, tables = bytearray(0x400), b""
    pack_into("<H", en_tete, 0, 0xA5EC)
    pack_into("<H", en_tete, 0x0A, 0x0200 * dans_1table | 0x0100 * chiffre)
    marque = corps + "".join(contenu for _, contenu in zones)
    texte = "".join(_FINS.get(signe, (signe,))[0] for signe in marque)
    pack_into("<7I", en_tete, 0x4C, len(corps), 0, 0, 0, 0, 0, len(texte) - len(corps))

    flux, places = bytes(en_tete), {}
    for debut in reversed(range(0, len(texte), morceau)):
        part = texte[debut:debut + morceau]
        huit = debut // morceau % 2 == 0 and part.encode("cp1252", "ignore").decode("cp1252") == part
        flux += b"" if huit or len(flux) % 2 == 0 else b"\0"
        places[debut] = (len(flux), 1 if huit else 2)
        flux += part.encode("cp1252" if huit else "utf-16-le")

    # les passages mis en forme, dans l'ordre du fichier, et ce qui les sépare
    formes, vu = [], 0x400
    for debut, fin, reglages in sorted(
            (place + taille * (max(a, debut) - debut), place + taille * (min(b, debut + morceau) - debut), reglages)
            for a, b, reglages in (*((a, b, _GRAS + _SUPPRIME + bytes([supprime])) for a, b in supprimes), *((a, a + 1, _SYMBOLE) for a in symboles))
            for debut, (place, taille) in places.items() if a < debut + morceau and b > debut):
        formes += [(debut, _SUPPRIME + bytes([supprime ^ 1]))] * (debut > vu) + [(fin, reglages)]
        vu = fin
    fins = sorted((places[cp // morceau * morceau][0] + places[cp // morceau * morceau][1] * (cp % morceau + 1), _FINS[signe][1])
                  for cp, signe in enumerate(marque) if signe in _FINS)
    flux, caracteres = _pages(flux, formes, de_paragraphe=False)
    flux, paragraphes = _pages(flux, fins if any(signe in marque for signe in "\x1c\x1d\x18\x1a\x19\x1b") else [], de_paragraphe=True)

    debuts = sorted(places)
    pcd = b"".join(pack("<HIH", 0, 2 * places[d][0] | _HUIT_BITS if places[d][1] == 1 else places[d][0], 0) for d in debuts)
    plc = pack(f"<{len(debuts) + 1}I", *debuts, len(texte)) + pcd
    clx = b"\x01" + pack("<H", len(_GRAS)) + _GRAS + b"\x02" + pack("<I", len(plc)) + plc

    n, bornes = len(zones), [sum(len(contenu) for _, contenu in zones[:k]) for k in range(len(zones) + 1)]
    ancres = pack(f"<{n + 1}I", *(ancre for ancre, _ in zones), len(corps)) + b"".join(pack("<I22x", 1025 + k) for k in range(n)) if n else b""
    ou = pack(f"<{n + 1}I", *bornes) + b"".join(pack("<14xI4x", 1025 + k) for k in range(n)) if n else b""

    en_tete = bytearray(flux[:0x400])
    for place, table in ((0xFA, caracteres), (0x102, paragraphes), (0x1A2, clx), (0x1DA, ancres), (0x25A, ou)):
        pack_into("<II", en_tete, place, len(tables), len(table))
        tables += table
    return ole2({"1Table" if dans_1table else "0Table": tables, "WordDocument": (bytes(en_tete) + flux[0x400:]).ljust(4096, b"\0")})


def _pages(flux: bytes, passages: list, de_paragraphe: bool) -> tuple:
    """(le flux, avec ses pages de mises en forme, leur table) ; un passage : (fin, réglages), le premier commence avec le texte."""
    if not passages:
        return flux, b""
    flux, largeur, debuts, numeros = flux.ljust(-(-len(flux) // 512) * 512, b"\0"), 13 if de_paragraphe else 1, [0x400], []
    for i in range(0, len(passages), _PAR_PAGE):
        ceux_la, page, libre = passages[i:i + _PAR_PAGE], bytearray(512), 510
        pack_into(f"<{len(ceux_la) + 1}I", page, 0, debuts[-1], *(fin for fin, _ in ceux_la))
        for k, (_, reglages) in enumerate(ceux_la):
            if de_paragraphe:                               # le numéro du style, puis les réglages ; une longueur impaire s'écrit autrement
                reglages = b"\0\0" + reglages
                contenu = (bytes([len(reglages) // 2 + 1]) if len(reglages) % 2 else bytes([0, len(reglages) // 2])) + reglages
            else:
                contenu = bytes([len(reglages)]) + reglages
            libre = (libre - len(contenu)) // 2 * 2
            page[libre:libre + len(contenu)] = contenu
            page[4 * (len(ceux_la) + 1) + largeur * k] = libre // 2
        page[511] = len(ceux_la)
        numeros.append(len(flux) // 512)
        debuts.append(ceux_la[-1][0])
        flux += page
    return flux, pack(f"<{len(debuts)}I", *debuts) + pack(f"<{len(numeros)}I", *numeros)
