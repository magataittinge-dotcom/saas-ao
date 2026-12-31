"""Le total du tableau de prix est-il écrit dans l'acte d'engagement ? L'acheteur lit les deux, et un écart entre eux se paie d'une demande
de précisions, parfois d'un rejet. Un fait de forme : Synorix ne dit jamais ce que vaut un prix.

Au dépôt de l'acte d'engagement, ses nombres sont gardés avec le fichier (`ProjectDocument.controle`), sans le texte ; à la lecture de la
liste, ils sont comparés au total que le contrôle du tableau a lu. Rien n'est dit d'un scan, ni d'un marché sans montant à écrire
(accord-cadre au bordereau)."""
import re
from itertools import combinations
from typing import Iterable, Optional

from models.project import TYPE_DPGF
from schemas.compliance import MontantOffre
from services import montant_en_lettres

ACTE = "acte_engagement_template"
_ESTIMATIF = "dqe_template"
# Un nombre d'au moins trois chiffres, ses milliers séparés d'une espace ou d'un point, ou collés.
_NOMBRE = re.compile(r"(?<![\d,])(\d{1,3}(?:[^\S\n]\d{3}|\.\d{3})++|\d{3,12}+)(?:[.,](\d{1,2}))?(?!\d)")
_DEMANDE = re.compile(r"\b(?:montants?|prix)\b[^\n]{0,80}?\b(?:h\.? ?t\b|hors t(?:axes?|\.?v\.?a)\b)", re.I)
# « Aux prix indiqués dans l'annexe financière jointe », et nulle part « ci-dessous » : ce formulaire n'a pas de place pour un montant.
# « … devront correspondre aux prix indiqués dans la DPGF » demande, au contraire, les deux.
_AILLEURS = re.compile(r"(?<!correspondre )(?<!correspondent )(?<!conformes )(?<!conforme )(?<!identiques )(?<!identique )(?<!égaux )(?<!application )"
                       r"\baux prix (?:indiqués |détaillés |figurant |portés |et )*(?:dans|sur|au|du) ", re.I)
_ICI = re.compile(r"\baux prix [^\n]{0,40}\bci[- ](?:dessous|après)\b", re.I)
_NOMBRES_MAX = 300
_ADDITIONNES_MAX = 24           # au-delà, une somme tomberait juste par hasard


def lire(texte: Optional[str], trame: str = "") -> Optional[dict]:
    """Ce qu'il faut garder d'un acte d'engagement rempli : ses nombres, moins ceux que l'acheteur y avait imprimés, et les montants en
    lettres qu'aucun nombre ne redit."""
    if not texte or not texte.strip():
        return None
    imprimes, nombres, serre = set(_nombres(trame)), _nombres(texte), re.sub(r"[^\S\n]+", " ", texte)
    return {"nombres": [n for n in nombres if n not in imprimes][:_NOMBRES_MAX],
            "demande": bool(_DEMANDE.search(serre)) and not (_AILLEURS.search(serre) and not _ICI.search(serre)),
            "lettres": montant_en_lettres.sans_chiffres(texte, trame, nombres)}


def _nombres(texte: str) -> list[float]:
    lus = (float(f"{re.sub(r'[^0-9]', '', entiers)}.{decimales or 0}") for entiers, decimales in _NOMBRE.findall(texte))
    return list(dict.fromkeys(nombre for nombre in lus if nombre >= 100))


def dire(lignes: list) -> list:
    """Pose `montant_offre` sur l'acte d'engagement déposé quand le tableau de prix du même lot l'est aussi."""
    for ligne in lignes:
        if ligne.document_type_required == ACTE and ligne.montants and ligne.status != "non_applicable":
            ligne.montant_offre = _comparer(ligne.montants, [
                (t.document_type_required, t.depot_nom, t.tableau.total_ht) for t in lignes
                if t.tableau and t.tableau.total_ht and t.depot_nom and t.status != "non_applicable" and t.lot in (None, ligne.lot)
                and t.document_type_required in (TYPE_DPGF, _ESTIMATIF)])
    return lignes


def _comparer(lus: dict, tableaux: list[tuple[str, str, float]]) -> Optional[MontantOffre]:
    if not tableaux:
        return None
    total = round(sum(t[2] for t in tableaux), 2)
    nombres = [*lus["nombres"], *lus.get("lettres", ())]
    ecrit = _ecrit(total, nombres) or all(_ecrit(t[2], nombres) for t in tableaux)
    if not ecrit and not (lus["demande"] and any(type_ == TYPE_DPGF for type_, _nom, _total in tableaux)):
        return None                                                          # le total d'un estimatif ne se reporte pas toujours
    return MontantOffre(total_ht=total, tableaux=[nom for _type, nom, _total in tableaux], ecrit=ecrit)


def _ecrit(total: float, nombres: Iterable[float]) -> bool:
    """Tel quel, ou réparti : solution de base et prestations supplémentaires, tranches."""
    centimes = round(total * 100)
    candidats = [c for c in (round(n * 100) for n in nombres) if c <= centimes]
    return centimes in candidats or any(
        sum(parts) == centimes for combien in (2, 3, 4) for parts in combinations(candidats[:_ADDITIONNES_MAX], combien))
