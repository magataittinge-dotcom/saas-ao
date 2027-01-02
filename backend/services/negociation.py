"""Ce que le règlement dit de la négociation, lu sans IA : l'acheteur la prévoit, se la réserve, ou l'exclut ; avec qui ; et s'il peut attribuer sans elle.

« Après examen des offres, le pouvoir adjudicateur engagera des négociations avec les 3 candidats sélectionnés. Toutefois, il se réserve la
possibilité d'attribuer le marché sur la base des offres initiales, sans négociation. » Des faits et leur passage, jamais un conseil de prix.
Un marché négocié, un différend à régler ou un devis à négocier en cours de chantier n'en sont pas. Dans le doute, rien."""
import re
from collections.abc import Iterable
from itertools import islice
from typing import Optional

from models.project import types_portant
from services.listes_texte import Texte, fond
from services.rc_article import phrase_entiere
from services.texte_libre import abreger

PREVUE, RESERVEE, EXCLUE = "prevue", "reservee", "exclue"

_MOT = re.compile(r"\bnegoci(?:ations?|er|era|es?)\b")
_AUTRE_CHOSE = re.compile(r"\bmarches? negocie|\bprocedures? negociee|\bnegociations? directes?\b|\bdifferend|\blitige|\bdevis\b|\bavenants?\b|\bprestations similaires\b"
                          r"|\bregularis|\bseries de negociation|\breduire le nombre\b|\bphases? successives?\b|\bmontant negocie\b|\bmois zero\b|\bconditions economiques\b|\bclauses?\b"
                          # comment elle se passe, pas qu'elle aura lieu ; et ce qui vient après elle
                          r"|\bnegociations? (?:sera|seront) (?:menee|conduite|organisee)s? (?:dans (?:le respect|les conditions)|selon|en application)\b|\boffres finales ne\b")
_SANS_ELLE = re.compile(r"\bsans (?:\w+ )?negociation|\bsur la (?:seule )?base des offres (?:initiales|remises)\b")
_ATTRIBUER = re.compile(r"\b(?:attribu|selectionn|reten[iu])\w*")
_EXCLUE = re.compile(r"\baucune (?:phase de )?negociation|\bne (?:sera|seront|fera|feront|pourra|pourront|peut|peuvent|negociera|prevoit)\b[^.;]{0,60}\b(?:pas|aucune?)\b[^.;]{0,60}\bnegoci"
                     r"|\bne negociera pas\b|\bn.est pas (?:prevu|negociable)|\bil n.y (?:aura|a) pas\b")
_AU_TABLEAU = re.compile(r"^[^\S\n]*negociations?[^\S\n]*:?[^\S\n]+(?:non|sans)\b[^\n]{0,40}", re.M)        # « Négociation  Sans », au tableau de tête
_RESERVEE = re.compile(r"\bse (?:reserve\w*|laisse) [^.;]{0,90}\bnegoci|\bp(?:ourra|ourront|eut|euvent)\b[^.;]{0,90}\bnegoci|\bnegociation\b[^.;]{0,20}\beventuelle\b|\bpermet la tenue d.une negociation|\bsera possible\b")
_PREVUE = re.compile(r"\b(?:engagera|menera|organisera|conduira|ouvrira|procedera)\b[^.;]{0,50}\bnegociation|\bnegociera\b"
                     r"|\bnegociations? (?:sera|seront) (?:engagee|menee|organisee|conduite|ouverte)s?\b|\bnegociation ne sera (?:engagee|menee|ouverte) qu.avec\b|\bnegociations? (?:s.ouvriront|aura lieu|auront lieu)\b"
                     r"|^(?!si\b|lorsqu|en cas|dans le cas|quand\b)(?:[^.;]*\bnegociations?\b(?: (?:des|avec|sur) [^.;,]{1,60})? (?:est|sont|sera|seront) prevue?s?\b"
                     r"|[^.;]*\bprevoi(?:t|ent) (?:une?|des) (?:phases? de |etapes? de |tours? de )?negociations?\b"
                     r"|[^.;]*\bser(?:a|ont) invitee?s?\b[^.;]{0,30}\b(?:engager|participer a|entrer en|ouvrir) (?:les? |la |une? |des )?negociations?\b)")
_AVEC = re.compile(r"\b(?:avec|aupres de)\s+(?=(?:tou(?:s|te)|les?|l.ensemble|(?:au )?(?:minimum|maximum)|au (?:moins|plus)|un|une|\d|trois|quatre|deux|cinq)\b)")
_AU_MOINS = re.compile(r",\s*(au (?:minimum|maximum|moins|plus)),", re.I)
_EN_CHIFFRES = re.compile(r"\s*\(\s*\d{1,2}\s*\)")                          # « les trois (3) offres »
_CANDIDATS = re.compile(r"\b(?:candidats?|soumissionnaires?|entreprises?|societes?|concurrents?|offres?)\b")
_FIN_DE_QUI = re.compile(r"(?<!\d),|,(?! ?\d{1,2}(?:,| et\b| ou\b))|[;:.(]|\s(?:ayant|dont|sous reserve|conformement|en application|ou d.attribuer|a l.issue|par lot|au vu|au regard|apres|avant|de (?:ce|chaque) lot)\b")
_REGARDEES, _QUI, _PHRASE = 40, 90, 400


def du_dossier(pieces: Iterable) -> tuple[Optional[dict], Optional[dict]]:
    """({"regime": "prevue", "avec": "les 3 candidats sélectionnés", "sans_elle": True}, sa source)."""
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if (getattr(piece, "type", "") or "") not in types_portant("rc") or not texte:
            continue
        t = Texte(texte)
        dits: dict[str, tuple[str, Optional[str]]] = {}
        if exclue := _AU_TABLEAU.search(t.plie):
            dits[EXCLUE] = (t.brut[exclue.start():exclue.end()].strip(), None)
        sans_elle = False
        for m in islice(_MOT.finditer(t.plie), _REGARDEES):
            phrase, _ = phrase_entiere(t, m.start(), m.end())
            pliee = " ".join(fond(phrase).split())
            if _SANS_ELLE.search(pliee) and (attribue := _ATTRIBUER.search(pliee)):
                sans_elle, pliee = True, pliee[:attribue.start()]
            if _AUTRE_CHOSE.search(pliee):
                continue
            regime = EXCLUE if _EXCLUE.search(pliee) else RESERVEE if _RESERVEE.search(pliee) else PREVUE if _PREVUE.search(pliee) else None
            if regime:
                qui = _qui(phrase)
                if regime not in dits or qui and not dits[regime][1]:        # de deux phrases, celle qui dit avec qui
                    dits[regime] = phrase, qui
        if EXCLUE in dits and len(dits) > 1:
            return None, None
        if dits:
            regime = PREVUE if PREVUE in dits else next(iter(dits))
            phrase, avec = dits[regime]
            return ({"regime": regime, "avec": avec or next((qui for _, qui in dits.values() if qui), None), "sans_elle": sans_elle and regime != EXCLUE},
                    {"document": piece.file_name, "page": None, "excerpt": abreger(phrase, _PHRASE)})
    return None, None


def _qui(phrase: str) -> Optional[str]:
    """« les 3 candidats sélectionnés », tel que la phrase le dit ; rien si elle ne nomme pas des candidats."""
    lisse = _AU_MOINS.sub(r" \1", " ".join(_EN_CHIFFRES.sub(" ", phrase).split()))
    if not (m := _AVEC.search(fond(lisse))):
        return None
    suite = lisse[m.end():]
    fin = _FIN_DE_QUI.search(fond(suite))
    qui = suite[:fin.start() if fin else None].strip()
    return qui[:1].lower() + qui[1:] if len(qui) <= _QUI and _CANDIDATS.search(fond(qui)) else None
