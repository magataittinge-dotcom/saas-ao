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
_AUCUN = 0xFFF


def niveau(modele: str, format_: int = 0, *, depart: int = 1, style: int = _AUCUN, drapeaux: int = 0, limite: int = 0) -> tuple:
    """Un niveau de liste, `modele` comme dans un .docx (« %1.%2 »). `format_` : 0 des chiffres, 1 des chiffres romains, 3 des lettres, 23 une puce."""
    lettres = "".join(chr(int(c[0]) - 1) + c[1:] if k else c for k, c in enumerate(modele.split("%")))
    return style, (pack("<iBB18xBBB", depart, format_, drapeaux, 2, 3, limite) + b"\0") + b"\x31\x24\x01" + b"\x35\x08" + pack("<H", len(lettres)) + lettres.encode("utf-16-le")


def _listes(modeles: list, listes: list) -> tuple:
    """`modeles` : leurs niveaux, un ou neuf ; `listes` : (numéro de son modèle, {niveau: son nouveau départ, ou un niveau entier})."""
    n = len(modeles)
    des_modeles = pack("<H", n) + b"".join(
        pack("<iI9HBB", 1000 + k, 0, *([style for style, _ in niveaux] + [_AUCUN] * 9)[:9], int(len(niveaux) == 1), 0) for k, niveaux in enumerate(modeles))
    suite = b"".join(octets for niveaux in modeles for _, octets in niveaux)
    des_listes = pack("<I", len(listes)) + b"".join(pack("<iIIBBBB", 1000 + k, 0, 0, len(changes), 0, 0, 0) for k, changes in listes)
    for _, changes in listes:
        des_listes += b"\xff" * 4
        for rang, change in changes.items():
            des_listes += pack("<iI", 0, rang | 0x30) + change[1] if isinstance(change, tuple) else pack("<iI", change, rang | 0x10)
    return des_modeles, suite, des_listes


def _styles(styles: list) -> bytes:
    """`styles` : (sa liste, son niveau, le style dont il hérite), ou None pour un style de caractère."""
    sortie = pack("<H", 18) + pack("<HH14x", len(styles), 10)
    for k, style in enumerate(styles):
        liste, rang, base = style or (None, None, None)
        siens = pack("<H", k) + (b"" if liste is None else pack("<HH", 0x460B, liste)) + (b"" if rang is None else pack("<HB", 0x260A, rang))
        contenu = pack("<HHHHH", 0, (_AUCUN if base is None else base) << 4 | (1 if style else 2), 2, 0, 0)
        contenu += pack("<H", 1) + "T".encode("utf-16-le") + b"\0\0" + pack("<H", len(siens)) + siens
        sortie += pack("<H", len(contenu)) + contenu + b"\0" * (len(contenu) % 2)
    return sortie


def word97(corps: str, zones: tuple = (), supprimes: tuple = (), *, symboles: tuple = (), chiffre: bool = False, dans_1table: bool = True,
           morceau: int = 40, supprime: int = 0x81, modeles: list = (), listes: list = (), styles: list = (), rangs: dict = {}) -> bytes:
    """`zones` : (place dans le corps, texte) de chaque zone de texte ; `supprimes` : (début, fin) de ce que le suivi des modifications
    a supprimé, `supprime` : comment il l'écrit (1 ou 0x81) ; `symboles` : la place des « ( » pris dans une police de symboles. Les
    morceaux du texte sont rangés à l'envers, un sur deux sur huit bits, comme après quelques enregistrements. `modeles`, `listes` et `styles` :
    la numérotation (`_listes`, `_styles`), et `rangs` : {ce qui ouvre un paragraphe: (son style, sa liste, son niveau)}, None pour ceux du style."""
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
        flux += part.encode("cp1252") if huit else part.encode("utf-16-le", "surrogatepass")

    # les passages mis en forme, dans l'ordre du fichier, et ce qui les sépare
    formes, vu = [], 0x400
    for debut, fin, reglages in sorted(
            (place + taille * (max(a, debut) - debut), place + taille * (min(b, debut + morceau) - debut), reglages)
            for a, b, reglages in (*((a, b, _GRAS + _SUPPRIME + bytes([supprime])) for a, b in supprimes), *((a, a + 1, _SYMBOLE) for a in symboles))
            for debut, (place, taille) in places.items() if a < debut + morceau and b > debut):
        formes += [(debut, _SUPPRIME + bytes([supprime ^ 1]))] * (debut > vu) + [(fin, reglages)]
        vu = fin
    bouts = [cp for cp, signe in enumerate(marque) if signe in _FINS]
    numerotes = {cp: next((place for debut_de, place in rangs.items() if marque[avant + 1:cp].startswith(debut_de)), (0, None, None))
                 for avant, cp in zip([-1, *bouts], bouts)}
    fins = sorted((places[cp // morceau * morceau][0] + places[cp // morceau * morceau][1] * (cp % morceau + 1),
                   pack("<H", numerotes[cp][0]) + _FINS[marque[cp]][1] + b"".join(
                       pack(f"<H{forme}", reglage, valeur) for reglage, forme, valeur in zip((0x460B, 0x260A), "HB", numerotes[cp][1:]) if valeur is not None))
                  for cp in bouts)
    flux, caracteres = _pages(flux, formes, de_paragraphe=False)
    flux, paragraphes = _pages(flux, fins if rangs or any(signe in marque for signe in "\x1c\x1d\x18\x1a\x19\x1b") else [], de_paragraphe=True)

    debuts = sorted(places)
    pcd = b"".join(pack("<HIH", 0, 2 * places[d][0] | _HUIT_BITS if places[d][1] == 1 else places[d][0], 0) for d in debuts)
    plc = pack(f"<{len(debuts) + 1}I", *debuts, len(texte)) + pcd
    clx = b"\x01" + pack("<H", len(_GRAS)) + _GRAS + b"\x02" + pack("<I", len(plc)) + plc

    n, bornes = len(zones), [sum(len(contenu) for _, contenu in zones[:k]) for k in range(len(zones) + 1)]
    ancres = pack(f"<{n + 1}I", *(ancre for ancre, _ in zones), len(corps)) + b"".join(pack("<I22x", 1025 + k) for k in range(n)) if n else b""
    ou = pack(f"<{n + 1}I", *bornes) + b"".join(pack("<14xI4x", 1025 + k) for k in range(n)) if n else b""

    en_tete = bytearray(flux[:0x400])
    des_modeles, suite, des_listes = _listes(modeles, listes) if listes else (b"", b"", b"")
    for place, table, apres in ((0xFA, caracteres, b""), (0x102, paragraphes, b""), (0x1A2, clx, b""), (0x1DA, ancres, b""), (0x25A, ou, b""),
                                (0xA2, _styles(styles) if styles else b"", b""), (0x2E2, des_modeles, suite), (0x2EA, des_listes, b"")):
        pack_into("<II", en_tete, place, len(tables), len(table))
        tables += table + apres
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
