"""Ce que le dossier dit de l'intelligence artificielle dans l'offre, lu sans elle.

Des acheteurs demandent au candidat de dire s'il en utilise une, ou une offre rédigée sans, parfois sous peine d'irrégularité ; certains
glissent une phrase qui s'adresse aux outils d'IA pour repérer les mémoires que personne n'a relus. Celui de Synorix est rédigé avec
une IA : le client l'apprend ici, avec la phrase, avant de lancer la rédaction. Aucun texte n'impose cette clause ; quand elle existe,
elle vaut pour ce marché."""
import re
from collections.abc import Iterable, Iterator
from typing import Optional

from models.project import TYPE_ADDITIF, TYPE_AE, TYPE_CADRE, types_portant
from services.listes_texte import FIN_FORTE, Texte, debut_de_phrase, fin_de_phrase, fond

SANS_IA, A_DECLARER, ADRESSEE, CITEE = "sans_ia", "a_declarer", "adressee_a_l_ia", "citee"
_RANG = (SANS_IA, A_DECLARER, ADRESSEE, CITEE)                      # la première trouvée est celle qui compte le plus

# Ailleurs que dans ces pièces, l'IA dont on parle est un équipement (« caméra dotée d'une intelligence artificielle »).
_PIECES = frozenset(types_portant("rc", "ccap", TYPE_ADDITIF, TYPE_AE, TYPE_CADRE, "autre"))

_IA = re.compile(r"\bintelligences?\s+artificielles?\b|\bia\s+generatives?\b|\bchat\s?gpt\b|\b(?:grands? )?modeles?\s+de\s+langage\b"
                 r"|\b(?:l'|d'une |une |par |(?:outils?|systemes?|solutions?|usage) d'|(?:outils?|assistants?|agents?|robots?) )ia\b(?![\s/-]{0,3}(?:dasen|daasen|ipr|ien|adjoint))")
_AVEC = r"[^.;]{0,80}?"
_SANS = re.compile(rf"\bsans\b{_AVEC}@|\b(?:n'(?:a|ait|ont|aient|avoir|est|utilise\w*)|ne)\b[^.;]{{0,40}}\b(?:pas|aucun\w*|ni)\b{_AVEC}@"
                   rf"|\b(?:pas|aucune?)\s+(?:recours|usage|utilisation){_AVEC}@")
_INTERDIT = re.compile(r"\b(?:interdi\w+|proscri\w+|prohib\w+|exclu\w*|refuse\w*|banni\w*|(?:pas|non|ni)\s+(?:autoris|admis|permis|accept)\w*"
                       r"|(?:ecarte|rejete|elimine)\w*|irregul\w+|irrecevab\w+|not[ee]\w* (?:de )?(?:0|zero|nulle)\b)")
_OFFRE = re.compile(r"\b(?:offres?|memoires?|candidat\w*|soumission\w*|redact\w*|redig\w*|reponses?|dossiers?)\b")
# « Il est interdit de communiquer les pièces du marché à une IA » porte sur les pièces, pas sur la rédaction de l'offre.
_CONFIDENCE = re.compile(r"\b(?:communiqu|transm|diffus|divulg|confi(?:er|ees?|dentiel)|charg|import|depos|saisi|donnees)\w*")
_DU_CHANTIER = re.compile(r"\b(?:titulaires?|execution|livrables?)\b")
_DECLARE = re.compile(r"\b(?:declar|indiqu|precis|mentionn|signal|inform|attest|transparen|certifi|explicit|justifi|decri)\w*|\bfait connaitre\b")
_SELON = re.compile(r"\b(?:s'il|s'ils|si l|si le|si la|le cas echeant|eventuel\w*|en cas d|dans quelle mesure|ou non|(?:ou|soit)\s+(?:avoir|recourir|avec)"
                    r"|(?<!pas )avoir (?:eu )?recours)\b")
_A_L_OUTIL = re.compile(r"\bsi (?:vous etes|tu es|vous lisez)\b|\b(?:vos|tes) (?:consignes|instructions)\b"
                        r"|\b(?:note|message|instructions?|consignes?|attention|destination)\b[^.;]{0,30}\b(?:aux?|pour|des?|a l'attention des?)\b[^.;]{0,25}@"
                        r"|@[^.;]{0,20}\b(?:qui|lisant)\b[^.;]{0,20}\b(?:lit|lisez|lisent|analys\w+|trait\w+|resum\w+|ce (?:document|texte|fichier))\b"
                        r"|\b(?:document|texte|fichier|page|message)\b[^.;]{0,20}\b(?:lue?|analysee?|traitee?|destinee?)\b[^.;]{0,15}@"
                        r"|\b(?:ignor|oubli)\w*\b[^.;]{0,40}\b(?:consignes|instructions)\b")


def _dit(phrase: str, autour: str) -> str:
    """Ce que demande cette phrase, où `@` tient la place de l'IA. `autour` : ses voisines, pour deux cases à cocher l'une sous l'autre."""
    if _A_L_OUTIL.search(phrase):
        return ADRESSEE
    declare = _DECLARE.search(autour)
    if declare and _SELON.search(autour):
        return A_DECLARER
    if _OFFRE.search(autour) and not _CONFIDENCE.search(phrase) and (_SANS.search(phrase) or _INTERDIT.search(phrase)):
        return SANS_IA
    if _CONFIDENCE.search(phrase) or _DU_CHANTIER.search(phrase) and not _OFFRE.search(phrase):
        return CITEE
    return A_DECLARER if declare and _OFFRE.search(autour) else CITEE


def _mentions(texte: str) -> Iterator[tuple[str, int, int]]:
    """(ce qu'elle dit, son début, sa fin) pour chaque phrase qui parle d'IA."""
    if not _IA.search(fond(texte)):
        return
    t, lue = Texte(texte), 0
    for m in _IA.finditer(t.plie):
        if m.start() < lue:
            continue
        debut, lue = debut_de_phrase(t, m.start(), FIN_FORTE), fin_de_phrase(t, m.end())
        phrase = " ".join(_IA.sub("@", t.plie[debut:lue]).split())
        autour = " ".join(_IA.sub("@", t.plie[max(0, debut - 200):lue + 200]).split())
        yield _dit(phrase, autour), debut, lue


def du_dossier(pieces: Iterable) -> tuple[Optional[str], Optional[dict]]:
    """Ce que le dossier dit de l'IA et la phrase qui le dit ; (None, None) s'il n'en parle pas."""
    trouvees = []
    for piece in pieces:
        texte = piece.extracted_text or ""
        for dit, debut, fin in _mentions(texte):
            if dit == ADRESSEE or piece.type in _PIECES:
                trouvees.append((dit, {"document": piece.file_name, "page": None, "excerpt": " ".join(texte[debut:fin].split())[:300]}))
    return min(trouvees, key=lambda trouvee: _RANG.index(trouvee[0]), default=(None, None))
