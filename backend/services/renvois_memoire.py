"""Les renvois d'une partie du mémoire à une autre : « voir 3.3 », « détaillé au 2.1 », « chapitre 5 ».

Le mémoire est rédigé sous ses propres numéros, ceux de la mise en page habituelle. Un cadre de l'acheteur a les siens : son « 2.1 » est le
sous-critère de la méthode, quand le nôtre est l'encadrement. Un renvoi y prend donc le titre de la partie. Pur."""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping

from services.structure_memoire import Chapitre

_N = r"\d{1,2}(?:\.\d{1,2})?"
_EN_GRAS = rf"\*{{0,2}}{_N}\*{{0,2}}"
_NOM = r"(?:sous-)?(?:chapitre|partie|rubrique|section|point|paragraphe|titre|tableau(?=\s+\d{1,2}\.\d))s?"
# Le numéro d'un texte du dossier (« 2.1 du CCTP »), une mesure, un nombre plus long
_PAS_UN_RENVOI = (r"(?!\s*(?:(?:du|des|de la|de l['’])\s*+(?!pr[ée]sent|m[ée]moire|offre)|(?:mm|cm|m|kg|t|kw|w|v|a|h|bars?|fois|%|€|m²|m³|mm²)(?!\w))"
                  r"|[\d.,/]*\d)")
_RENVOI = re.compile(rf"(?<![\w-])(?P<mot>(?P<nom>{_NOM})|(?P<lien>aux?|en)|voir(?: aussi)?|cf\.?|selon|dans|sous)(?P<blanc>\s+)"
                     rf"(?P<numeros>(?>{_EN_GRAS}(?:(?:\s*,\s*|\s+(?:et|ou|à|puis)\s+){_EN_GRAS})*)){_PAS_UN_RENVOI}", re.I)

# Un chapitre dit par son seul numéro : « (voir 8) », « le calendrier figure au 3. », jamais « voir 3 exemples » ni « du 2 au 3 »
_DIT_OU = re.compile(r"\b(?:figur|d[ée]cri|d[ée]taill|trait|pr[ée]sent|pr[ée]cis|expos|expliqu|d[ée]velopp|report|repris)\w*\s+$", re.I)
_PHRASE_FINIE = re.compile(r"\s*(?:[).;,:»\n]|$)")

# Une pièce du dossier citée juste avant, dans la même phrase : « le CCTP, au 2.1 »
_CITE = re.compile(r"\b(?:cctp|ccap|ccp|ccag|rc|r[èe]glement|dpgf|pgc|dtu|nf|norme|notice|g[ée]n[ée]ralit[ée]s|cahier)\b[^.;:()|«]{0,25}$", re.I)


def numeros_de(chapitre: Chapitre) -> Iterator[tuple[str, str]]:
    """(son numéro, son titre) : le chapitre, puis chacune de ses parties."""
    numero, _, titre = chapitre.titre.partition(". ")
    yield numero, titre
    for section in chapitre.sections:
        if section.intitule:
            numero, _, titre = section.intitule.partition(" ")
            yield numero, titre


def _un_chapitre(m: re.Match) -> bool:
    if not _PHRASE_FINIE.match(m.string, m.end()):
        return False
    return m["mot"].lower().startswith(("voir", "cf")) or bool(m["lien"] and _DIT_OU.search(m.string, max(0, m.start() - 40), m.start()))


def en_titres(texte: str, titres: Mapping[str, str | None]) -> str:
    """`titres` : ce que dit le document à la place de chaque numéro du plan ; None pour un numéro qu'il porte lui-même."""
    def remplacer(m: re.Match) -> str:
        numeros = re.findall(_N, m["numeros"])
        if any(n not in titres or "." not in n and not (m["nom"] or _un_chapitre(m)) for n in numeros) or not any(titres[n] for n in numeros):
            return m[0]
        if (m["nom"] or "").lower().startswith("sous-") and any("." not in n for n in numeros):
            return m[0]                                         # l'amiante, « en sous-section 4 » : aucune des nôtres n'a un seul chiffre
        if (m["nom"] or m["lien"]) and _CITE.search(m.string, max(0, m.string.rfind("\n", 0, m.start())), m.start()):
            return m[0]
        dits = re.sub(_N, lambda n: titres[n[0]] or n[0], m["numeros"])
        ouvert = m.string.rfind("«", 0, m.start()) > m.string.rfind("»", 0, m.start())
        if ouvert:                                              # déjà entre guillemets : ceux du dedans changent de forme
            dits = re.sub(r"«\s*", "“", re.sub(r"\s*»", "”", dits))
        return ("dans" if m["lien"] else m["mot"]) + m["blanc"] + dits

    return _RENVOI.sub(remplacer, texte)


def dans_le_memoire(contenu: dict, titres: Mapping[str, str | None]) -> dict:
    """Tous les textes du mémoire, leurs renvois dits par les titres."""
    if not any(titres.values()):
        return contenu
    return {cle: en_titres(valeur, titres) if isinstance(valeur, str)
            else {k: en_titres(v, titres) if isinstance(v, str) else v for k, v in valeur.items()} if isinstance(valeur, dict) else valeur
            for cle, valeur in contenu.items()}
