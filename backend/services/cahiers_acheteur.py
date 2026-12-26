"""Le CCAP, le CCTP ou le CCP que le règlement range dans les pièces de l'offre.

C'est un fichier de l'acheteur, déjà dans le dossier : il part tel quel avec l'offre, sans rien demander au client. Rendu signé ou
paraphé, il se dépose comme un formulaire. Fonctions pures, sans base."""
from __future__ import annotations

import re
from typing import Optional

from services.signature_demandee import extrait_exige_signature, normaliser

CAHIER = "cahier"       # le type de ces lignes dans la liste des pièces : leur nom et leur fichier disent lequel
TYPES = ("ccap", "cctp", "ccp")
CADRE = "cadre_reponse"

_CAHIER = r"c ?c ?[at]? ?[pg]\b|cahiers? des (?:clauses|charges)\b"
_EN_TETE = re.compile(rf"\W*(?:l[ea]s? |un |une )?(?:{_CAHIER})")
_PASSAGE = re.compile(rf"\b(?:{_CAHIER})[^;]*")
_GENERAL = re.compile(r"\bc ?c ?[at] ?g\b|\bgenerales\b")
_PARTIES = (("ccap", re.compile(r"\bc ?c ?a ?p\b|\badministrati")), ("cctp", re.compile(r"\bc ?c ?t ?p\b|\btechniques?\b")))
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


def fichier_joint(ligne) -> Optional[str]:
    """Le fichier du dossier qui part pour cette ligne de la liste : le document déposé ; à défaut le cahier de l'acheteur, tel quel
    (`services/checklist_builder.statut_sans_depot`), ou son cadre de réponse, rempli à l'export (`services/cadre_tableur.py`)."""
    sans_depot = ligne.document_type_required in (CAHIER, CADRE) and ligne.status == "present"
    return ligne.completed_project_doc_id or (ligne.template_project_doc_id if sans_depot else None)


def _normer(texte: Optional[str]) -> str:
    """« C.C.A.P. » s'écrit aussi « CCAP »."""
    return re.sub(r"(?<=\b\w)\.(?=\w\b)", "", normaliser(texte or ""))
