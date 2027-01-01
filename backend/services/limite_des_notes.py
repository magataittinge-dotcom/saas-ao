"""La limite de pages d'une note que le règlement demande à côté du mémoire : « Le mémoire environnemental du candidat doit respecter un nombre
de pages maximum de HUIT (8) ».

`limite_pages` ne garde que la limite du mémoire technique et passe celle-là. Or la note reprend des parties du mémoire (`notes_remises`) :
trop longue, c'est elle que l'acheteur pénalise. La phrase doit nommer la note, et elle seule ; dans le doute, rien. Sans IA, pur."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import islice

from services.limite_pages import (
    _BORNES, _INDICE, _MAX_PAGES, _MAX_PHRASES, _NOM, _PAGES, _POUR, _VERBE, MAX_EXTRAIT, _comptes, _longueur, _lots, _precision, depassement,
)
from services.listes_texte import FIN_FORTE, Texte, debut_de_phrase, fin_de_phrase
from services.lots_cites import lots_cites
from services.notes_remises import cles_de

_NOMS = re.compile(rf"{_NOM.pattern}|\bso[gs]ed\b")


def limite_de_la_note(nom: str, textes: Iterable[dict], lot: str | None = None) -> dict | None:
    """``{nom, pages, sans, avec, conseil, precision, source}``, ou None si le dossier n'en dit rien. ``textes`` : ceux de `limite_de_pages`, le premier qui
    répond l'emporte ; entre deux valeurs d'un même texte, la plus petite."""
    if not (cles := cles_de(nom)):
        return None
    siens = frozenset(lots_cites(lot or ""))
    for e in textes:
        dites = [lue for lue in _dites(Texte(e.get("texte") or ""), cles) if not lue["lots"] or not siens or lue["lots"] & siens]
        if dites:
            lue = min(dites, key=lambda dite: (dite["conseil"], dite["pages"]))
            source = e.get("source")
            return {"nom": nom, **{cle: lue[cle] for cle in ("pages", "sans", "avec", "conseil", "precision")},
                    "source": {**source, "extrait": source.get("extrait") or lue["extrait"]} if source else None}
    return None


def _dites(t: Texte, cles: frozenset[str]) -> Iterator[dict]:
    """Les longueurs que ce texte fixe à une note qui traite de ``cles``."""
    candidats = (m for m in islice(_PAGES.finditer(t.plie), _MAX_PAGES) if _INDICE.search(t.plie, max(0, m.start() - 160), m.end() + 160))
    for m in islice(candidats, _MAX_PHRASES):
        debut, fin = debut_de_phrase(t, m.start(), FIN_FORTE), fin_de_phrase(t, m.end())
        avant, _, apres = " ".join(f"{t.plie[debut:m.start()]} \0 {t.plie[m.end():fin]}".split()).partition("\0")
        entiere, sans, avec = _comptes(f"{avant}\0{apres}")
        avant, _, apres = (" ".join(x.split()) for x in entiere.partition("\0"))
        lue = _longueur(avant, m.group(0), apres)
        if lue and lue.ferme and lue.pages in _BORNES and cles_de(_nommee(lue.devant, apres)) == cles:
            yield {"pages": lue.pages, "conseil": lue.conseil, "sans": sorted(sans), "avec": sorted(avec), "precision": _precision(sans, avec),
                   "lots": _lots(lue.devant, apres), "extrait": " ".join(t.brut[debut:fin].split())[:MAX_EXTRAIT]}


def _nommee(devant: str, apres: str) -> str:
    """Le document dont parle la phrase, tel qu'elle le nomme ; vide quand elle en nomme plusieurs, ou aucun."""
    if pour := _POUR.match(apres):                              # « 8 pages maximum pour le mémoire environnemental »
        devant = apres[pour.end():]
    noms = list(_NOMS.finditer(devant))
    if len(noms) != 1:
        return ""
    dit = devant[noms[0].start():]
    verbe = _VERBE.search(dit)
    return dit[:verbe.start() if verbe else 90]


def note_trop_longue(pages: int, limite: dict) -> str | None:
    """« « Mémoire environnemental » : 10 pages pour 8 au plus »."""
    dit = depassement(pages, {**limite, "nom": None, "source": limite["source"] or {}})
    return dit and f"«\u00a0{limite['nom']}\u00a0»\u00a0: {dit}"
