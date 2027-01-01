"""Le CCAP, le CCTP ou le CCP que le règlement range dans les pièces de l'offre.

C'est un fichier de l'acheteur, déjà dans le dossier : il part tel quel avec l'offre, sans rien demander au client. Rendu signé ou
paraphé, il se dépose comme un formulaire. Fonctions pures, sans base."""
from __future__ import annotations

import re
from typing import Optional

from models.project import TYPE_AE
from services.signature_demandee import extrait_exige_signature, normaliser
from services.type_de_piece import cite_une_annexe, clauses_citees, en_mots, est_un_word

CAHIER = "cahier"       # le type de ces lignes dans la liste des pièces : leur nom et leur fichier disent lequel
TYPES = ("ccap", "cctp", "ccp")
CADRE = "cadre_reponse"

_CAHIER = r"c ?c ?[at]? ?[pg]\b|cahiers? des (?:clauses|charges)\b"
_EN_TETE = re.compile(rf"\W*(?:l[ea]s? |un |une )?(?:{_CAHIER})")
_PASSAGE = re.compile(rf"\b(?:{_CAHIER})[^;]*")
_GENERAL = re.compile(r"\bc ?c ?[at] ?g\b|\bgenerales\b")
_PARTIES = (("ccap", re.compile(r"\bc ?c ?a ?p\b|\badministrati")), ("cctp", re.compile(r"\bc ?c ?t ?p\b|\btechniques?\b")))
_ACTE = r"\b(?:vaut|valant|tenant lieu d|faisant office d)\b\W*(?:comme |d\W*|l\W*)*(?:acte d\W*engagement|ae)\b"
_VAUT_ACTE = re.compile(_ACTE)
# « Le présent document qui, signé par les représentants de l'acheteur et du titulaire, vaut acte d'engagement » : à son premier article.
_CE_DOCUMENT_VAUT_ACTE = re.compile(r"\b(?:le present (?:document|contrat|marche|cahier|c ?c ?a? ?p)|ce document)\b(?P<avant>[^.;]{0,200}?)" + _ACTE + r"(?P<apres>[^.;]{0,160})")
_LE_CCAP_VAUT_ACTE = re.compile(r"(?:\bc ?c ?a? ?p\b|\bcahier des clauses (?:administratives )?particulieres\b)\W{0,3}(?:c ?c ?a? ?p\b\W{0,3})?" + _ACTE)
_AUTRE_PIECE = re.compile(r"\n\s*(?=[^\W\d_a-zà-ÿ]|[•*–-])")          # la ligne suivante d'une liste, pas la suite de la phrase
_PARTICULIERES = re.compile(r"\bclauses particulieres\b|\bc ?c ?p\b")
SOUS_LE_TITRE, PREMIER_ARTICLE = 1500, 15_000
_VISER = re.compile(r"\b(?:sign(?:e|ee|es|ees|er|ature|atures|era|eront)|paraph\w+|approuv\w+)\b")


def types_demandes(nom: Optional[str]) -> Optional[tuple[str, ...]]:
    """Les types de pièces du dossier que ce nom désigne. None : pas un cahier de l'acheteur (« Attestations d'assurance reprises dans
    le CCAP ») ; vide : un cahier général, que le dossier ne contient pas."""
    norme = _normer(nom)
    if not _EN_TETE.match(norme):
        return None
    if _GENERAL.search(norme):
        return ()
    return (*([type_ for type_, motif in _PARTIES if motif.search(norme)] or TYPES[:2]), "ccp")


def a_signer(nom: Optional[str], extrait: Optional[str] = None) -> bool:
    """Le règlement le veut-il signé, paraphé, « lu et approuvé » ? Dit par le nom de la pièce, ou par l'extrait à partir du cahier :
    « l'acte d'engagement signé, le CCAP » ne fait signer que l'acte d'engagement."""
    for norme in map(_normer, (nom, extrait)):
        passage = _PASSAGE.search(norme)
        if extrait_exige_signature(passage[0] if passage else norme, _VISER):
            return True
    return False


def vaut_acte(nom: Optional[str], texte: Optional[str]) -> bool:
    """Ce CCAP ou ce CCP est aussi l'acte d'engagement, à compléter et à rendre : son nom (« CCAP valant AE.docx ») ou ce qui suit son titre
    le dit, ou son premier article, de lui-même (« le présent document vaut acte d'engagement »). Ailleurs, la même phrase parlerait d'une
    autre pièce."""
    mots = en_mots(nom or "")
    if TYPE_AE in clauses_citees(mots, est_un_word(nom or "")) and not cite_une_annexe(mots):
        return True
    norme = _normer((texte or "")[:PREMIER_ARTICLE])
    return bool(_VAUT_ACTE.search(_normer((texte or "")[:SOUS_LE_TITRE])) or _CE_DOCUMENT_VAUT_ACTE.search(norme))


def se_dit_acte(texte: Optional[str]) -> Optional[str]:
    """Le type que cette pièce se donne à son premier article, quand ni son nom ni son titre ne le disent : « Le présent contrat (valant acte
    d'engagement et cahier des clauses administratives particulières) » est un CCAP, que l'entreprise complète et rend."""
    dit = _CE_DOCUMENT_VAUT_ACTE.search(_normer(_AUTRE_PIECE.sub(" ; ", (texte or "")[:PREMIER_ARTICLE])))
    if dit is None:
        return None
    parties = [type_ for type_, motif in _PARTIES if motif.search(f"{dit['avant']} {dit['apres']}")]
    return parties[0] if parties == ["ccap"] else "ccp" if parties or _PARTICULIERES.search(dit["apres"]) else TYPE_AE


def ccap_vaut_acte_au_reglement(texte: Optional[str]) -> bool:
    """« Cahier des clauses administratives particulières (CCAP) valant acte d'engagement », dans les pièces que nomme le règlement."""
    return bool(_LE_CCAP_VAUT_ACTE.search(_normer(texte)))


def fichier_joint(ligne) -> Optional[str]:
    """Le fichier du dossier qui part pour cette ligne de la liste : le document déposé ; à défaut le cahier de l'acheteur, tel quel
    (`services/checklist_builder.statut_sans_depot`), ou son cadre de réponse, rempli à l'export (`services/cadre_tableur.py`)."""
    sans_depot = ligne.document_type_required in (CAHIER, CADRE) and ligne.status == "present"
    return ligne.completed_project_doc_id or (ligne.template_project_doc_id if sans_depot else None)


def _normer(texte: Optional[str]) -> str:
    """« C.C.A.P. » s'écrit aussi « CCAP »."""
    return re.sub(r"(?<=\b\w)\.(?=\w\b)", "", normaliser(texte or ""))
