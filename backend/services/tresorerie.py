"""
Traduction trésorerie du CCAP (C19) — déterministe, 0 € API.

On LIT le contrat (faits CCAP déjà extraits par l'analyse + regex ciblées)
et on le traduit « en clair » pour un patron de PME BTP.

FRONTIÈRE FERME (CLAUDE.md) : Synorix ne commente JAMAIS le prix de
l'utilisateur et ne donne AUCUN conseil de chiffrage. Chaque ligne est une
lecture factuelle du contrat, sourcée.

Sortie : liste de lignes {id, label, valeur, explication, formule?, source}.
Champ absent du CCAP → ligne omise (jamais de « non trouvé » anxiogène).
"""
import re
from typing import List, Optional

from services import additifs, penalites, prix_du_marche
from services.critical_fields import _find_in_docs  # helper de sourcing partagé
from services.penalites import pourcentage

_AVANCE_CTX = re.compile(r'avance[^.]{0,150}?(\d{1,2}(?:[.,]\d)?)\s*%', re.DOTALL)
_DELAI_PAIEMENT_CTX = re.compile(
    r'delai\s+(?:global\s+)?de\s+paiement[^.]{0,80}?(\d{1,3})\s*jours', re.DOTALL,
)
_RG_CTX = re.compile(r'retenue\s+de\s+garantie[^.]{0,120}?(\d{1,2}(?:[.,]\d)?)\s*%', re.DOTALL)
_CAUTION_CTX = re.compile(
    r'(?:remplac\w+[^.]{0,80}?)?(?:garantie\s+a\s+premiere\s+demande|caution)', re.DOTALL,
)


def _ligne(lid: str, label: str, valeur: str, explication: str,
           source: Optional[dict] = None, formule: Optional[str] = None) -> dict:
    out = {
        "id": lid, "label": label, "valeur": valeur,
        "explication": explication, "source": source,
    }
    if lid == "revision_prix":
        out["formule"] = formule
    return out


def _dire_le_prix(prix: prix_du_marche.Prix) -> tuple[str, str]:
    """(ce qui est écrit, ce que cela veut dire)."""
    ferme, actualisable, revisable = (r in prix.regimes for r in (prix_du_marche.FERME, prix_du_marche.ACTUALISABLE, prix_du_marche.REVISABLE))
    if ferme and revisable:
        return "Prix fermes ou révisables selon le cas", "Le contrat prévoit les deux : la clause dit lequel s'applique."
    if revisable:
        return "Prix révisables", "Le montant du marché suit l'évolution des index BTP selon la formule du contrat."
    if actualisable:
        return ("Prix fermes et actualisables" if ferme else "Prix actualisables",
                "Une seule mise à jour est prévue, si les travaux commencent plus de trois mois après la date où le prix est fixé ; "
                "ensuite, il ne change plus.")
    if prix_du_marche.ACTUALISABLE in prix.exclus:
        return "Prix fermes", "Le contrat ne prévoit aucun ajustement : le montant signé reste identique quelle que soit l'évolution des coûts."
    return "Prix fermes", "Le montant signé ne suit pas l'évolution des coûts pendant le chantier."


def build_tresorerie(infos_marche: Optional[dict], docs: List) -> List[dict]:
    """Tableau « Trésorerie du marché » — uniquement les faits présents."""
    infos = infos_marche or {}
    paiement = infos.get("conditions_paiement") or {}
    lignes: List[dict] = []

    # ── Avance ────────────────────────────────────────────────────────────────
    avance_pct = paiement.get("avance_pct")
    m, source = _find_in_docs(docs, _AVANCE_CTX, ("ccap", "rc"))
    if avance_pct is None and m:
        avance_pct = m.group(1).replace(",", ".")
    if avance_pct is not None:
        lignes.append(_ligne(
            "avance", "Avance",
            f"{pourcentage(avance_pct)} % du montant du marché",
            "Somme versée au démarrage, avant tout travail facturé — elle se "
            "rembourse ensuite sur vos situations.",
            additifs.source(infos, "conditions_paiement.avance_pct") or source,
        ))

    # ── Délai de paiement ─────────────────────────────────────────────────────
    delai = paiement.get("delai_jours")
    m, source = _find_in_docs(docs, _DELAI_PAIEMENT_CTX, ("ccap", "rc"))
    if delai is None and m:
        delai = int(m.group(1))
    if delai is not None:
        lignes.append(_ligne(
            "delai_paiement", "Délai de paiement",
            f"{delai} jours",
            "Temps maximum entre votre facture (situation) et le virement de "
            "l'acheteur public.",
            additifs.source(infos, "conditions_paiement.delai_jours") or source,
        ))

    # ── Retenue de garantie ───────────────────────────────────────────────────
    rg_pct = infos.get("retenue_garantie_pct")
    m, source = _find_in_docs(docs, _RG_CTX, ("ccap", "rc"))
    if rg_pct is None and m:
        rg_pct = m.group(1).replace(",", ".")
    if rg_pct is not None:
        caution = infos.get("caution_remplacante")
        if caution is None:
            m_caution, _ = _find_in_docs(docs, _CAUTION_CTX, ("ccap",))
            caution = bool(m_caution)
        if caution:
            explication = (
                "Part de chaque paiement bloquée jusqu'à la fin de la garantie "
                "de parfait achèvement — remplaçable par une caution bancaire "
                "pour garder la trésorerie."
            )
        else:
            explication = (
                "Part de chaque paiement bloquée jusqu'à la fin de la garantie "
                "de parfait achèvement. Le CCAP ne prévoit pas de caution de "
                "remplacement."
            )
        lignes.append(_ligne(
            "retenue_garantie", "Retenue de garantie",
            f"{pourcentage(rg_pct)} % de chaque situation",
            explication,
            additifs.source(infos, "retenue_garantie_pct") or source,
        ))

    # ── Pénalités de retard ───────────────────────────────────────────────────
    lues = penalites.du_dossier(docs, infos.get("penalites_retard"))
    retard = infos.get("penalites_retard") or lues.retard
    if retard:
        lignes.append(_ligne(
            "penalites", "Pénalités de retard",
            retard + (f", plafonnées à {lues.plafond} du montant" if lues.plafond else ""),
            "Montant retenu automatiquement par jour de dépassement du délai "
            "contractuel.",
            additifs.source(infos, "penalites_retard") or lues.source or lues.source_du_plafond,
        ))

    # ── Révision de prix ──────────────────────────────────────────────────────
    prix = prix_du_marche.du_dossier(docs)
    if prix:
        lignes.append(_ligne("revision_prix", "Révision de prix", *_dire_le_prix(prix), prix.source, formule=prix.formule))

    return lignes
