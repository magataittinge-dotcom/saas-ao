"""Un PDF dont une police ne dit pas ses lettres : « 3ŝƐĞgĞŶgƈƵǀƌĞ » à l'écran des programmes, « Mise en œuvre » à l'œil.

Un Word pour Mac enregistré en PDF range certains textes par numéro de glyphe, et leur table des caractères (``/ToUnicode``) est vide ou fausse :
PDFium rend alors le numéro lui-même. La police jointe au fichier, elle, garde d'ordinaire sa propre table (``cmap``), qui dit la lettre de chaque
glyphe : on la relit à l'envers et on la remet en place, dans une copie qui ne sert qu'à lire le texte. Le fichier de l'acheteur n'est pas touché.

``pdf_lecture.copie_lisible`` décide, sur le texte déjà lu, s'il y a lieu d'essayer : aucun autre PDF ne passe par ici."""
from __future__ import annotations

import logging
import os
import struct
from collections.abc import Iterator
from io import BytesIO
from typing import Any, Optional, Union

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, StreamObject

logger = logging.getLogger(__name__)

TAILLE_MAX = 60 * 1024 * 1024           # au-delà, un cahier de plans : pas de copie en mémoire
_PROFONDEUR_MAX = 4                     # formulaires (XObject) imbriqués
_PAR_BLOC = 100                         # correspondances dans un « beginbfchar », au plus (spécification des CMap)


def avec_ses_lettres(source: Union[bytes, str, os.PathLike]) -> Optional[bytes]:
    """Une copie du PDF où les polices composites disent leurs lettres ; None : aucune n'est à reprendre, ou le fichier ne s'y prête pas."""
    try:
        if (len(source) if isinstance(source, bytes) else os.path.getsize(source)) > TAILLE_MAX:
            return None
        ecrit = PdfWriter(clone_from=PdfReader(BytesIO(source) if isinstance(source, bytes) else source))
        if not sum([_reprendre(ecrit, police) for police in _polices(ecrit)]):
            return None
        copie = BytesIO()
        ecrit.write(copie)
        return copie.getvalue()
    except Exception as exc:            # un PDF que pypdf n'ouvre pas garde le texte que PDFium en a lu
        logger.warning("Polices du PDF non reprises : %s", type(exc).__name__)
        return None


def _polices(ecrit: PdfWriter) -> Iterator[DictionaryObject]:
    vues: set[int] = set()

    def dans(ressources: Any, profondeur: int) -> Iterator[DictionaryObject]:
        ressources = _objet(ressources)
        if not isinstance(ressources, DictionaryObject) or id(ressources) in vues:
            return
        vues.add(id(ressources))
        for police in _valeurs(ressources.get("/Font")):
            if id(police) not in vues:
                vues.add(id(police))
                yield police
        if profondeur < _PROFONDEUR_MAX:
            for forme in _valeurs(ressources.get("/XObject")):
                if forme.get("/Subtype") == "/Form":
                    yield from dans(forme.get("/Resources"), profondeur + 1)

    for page in ecrit.pages:
        yield from dans(page.get("/Resources"), 0)


def _reprendre(ecrit: PdfWriter, police: DictionaryObject) -> bool:
    """La police composite reçoit la table tirée de celle qui est jointe au fichier."""
    if police.get("/Subtype") != "/Type0" or _objet(police.get("/Encoding")) != "/Identity-H":
        return False
    enfants = _objet(police.get("/DescendantFonts"))
    enfant = _objet(enfants[0]) if isinstance(enfants, ArrayObject) and enfants else None
    if not isinstance(enfant, DictionaryObject) or enfant.get("/Subtype") != "/CIDFontType2" or _objet(enfant.get("/CIDToGIDMap", "/Identity")) != "/Identity":
        return False
    description = _objet(enfant.get("/FontDescriptor"))
    programme = _objet(description.get("/FontFile2")) if isinstance(description, DictionaryObject) else None
    lettres = lettres_de_la_police(programme.get_data()) if isinstance(programme, StreamObject) else {}
    if not lettres:
        return False
    table = StreamObject()
    table.set_data(_cmap(lettres))
    police[NameObject("/ToUnicode")] = ecrit._add_object(table)
    return True


def _objet(valeur: Any) -> Any:
    return valeur.get_object() if hasattr(valeur, "get_object") else valeur


def _valeurs(dictionnaire: Any) -> Iterator[DictionaryObject]:
    dictionnaire = _objet(dictionnaire)
    for valeur in dictionnaire.values() if isinstance(dictionnaire, DictionaryObject) else ():
        if isinstance(valeur := _objet(valeur), DictionaryObject):
            yield valeur


def _cmap(lettres: dict[int, int]) -> bytes:
    couples = [f"<{glyphe:04x}> <{chr(lettre).encode('utf-16-be').hex()}>" for glyphe, lettre in sorted(lettres.items())]
    blocs = [couples[n:n + _PAR_BLOC] for n in range(0, len(couples), _PAR_BLOC)]
    return "\n".join(["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap", "/CMapName /Synorix-UCS def", "/CMapType 2 def",
                      "1 begincodespacerange", "<0000> <ffff>", "endcodespacerange",
                      *(ligne for bloc in blocs for ligne in (f"{len(bloc)} beginbfchar", *bloc, "endbfchar")),
                      "endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]).encode("ascii")


# ─── La table d'une police TrueType ───────────────────────────────────────────

def lettres_de_la_police(programme: bytes) -> dict[int, int]:
    """Glyphe → lettre, d'après la table Unicode (``cmap``, format 4 ou 12) de la police ; de deux lettres pour un glyphe, la plus courante
    (l'espace avant l'espace insécable). Vide : pas de table Unicode, ou une police abîmée."""
    lettres: dict[int, int] = {}
    try:
        tables = struct.unpack(">H", programme[4:6])[0]
        debut = next(struct.unpack(">I", programme[n + 8:n + 12])[0] for n in range(12, 12 + 16 * tables, 16) if programme[n:n + 4] == b"cmap")
        nombre = struct.unpack(">H", programme[debut + 2:debut + 4])[0]
        for n in range(debut + 4, debut + 4 + 8 * nombre, 8):
            plateforme, codage, place = struct.unpack(">HHI", programme[n:n + 8])
            if plateforme == 0 and codage <= 4 or plateforme == 3 and codage in (1, 10):
                for lettre, glyphe in _couples(programme, debut + place):
                    if glyphe and 32 <= lettre < 0x110000 and not 0xD800 <= lettre <= 0xDFFF and lettre < lettres.get(glyphe, 0x110000):
                        lettres[glyphe] = lettre
    except (struct.error, StopIteration, IndexError):
        return {}
    return lettres


def _couples(octets: bytes, debut: int) -> Iterator[tuple[int, int]]:
    """(lettre, glyphe) d'une table de format 4 ou 12 ; au plus 65 535 : un glyphe n'a pas plus de numéros."""
    genre = struct.unpack(">H", octets[debut:debut + 2])[0]
    if genre == 4:
        segments = struct.unpack(">H", octets[debut + 6:debut + 8])[0] // 2
        colonne = lambda rang: struct.unpack(f">{segments}H", octets[(d := debut + 14 + 2 * segments * rang + (2 if rang else 0)):d + 2 * segments])      # noqa: E731
        fins, debuts, ecarts, renvois = (colonne(rang) for rang in range(4))
        place = debut + 16 + 6 * segments
        for n in range(segments):
            for lettre in range(debuts[n], min(fins[n], 0xFFFE) + 1):
                if not renvois[n]:
                    yield lettre, (lettre + ecarts[n]) & 0xFFFF
                    continue
                ou = place + 2 * n + renvois[n] + 2 * (lettre - debuts[n])
                glyphe = struct.unpack(">H", octets[ou:ou + 2])[0]
                yield lettre, (glyphe + ecarts[n]) & 0xFFFF if glyphe else 0
    elif genre == 12:
        groupes = struct.unpack(">I", octets[debut + 12:debut + 16])[0]
        for n in range(min(groupes, 20_000)):
            premier, dernier, glyphe = struct.unpack(">III", octets[debut + 16 + 12 * n:debut + 28 + 12 * n])
            for rang in range(min(dernier - premier + 1, 0xFFFF) if dernier >= premier else 0):
                if glyphe + rang <= 0xFFFF:
                    yield premier + rang, glyphe + rang
