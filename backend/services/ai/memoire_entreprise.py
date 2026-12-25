"""Ce que l'entreprise a fixé pour ce chantier, dit à la rédaction avec les mots de l'écran : ni nom de champ, ni identifiant, ni option
d'export. Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

from typing import Any

from services.accords import accord
from services.visuels.gantt import phases_valides, semaines

_CHANTIER = {
    "nb_ouvriers": "ouvriers sur le chantier, chefs d'équipe compris",
    "delai": "délai",
    "chef_chantier_nom": "chef de chantier",
    "chef_chantier_qualification": "qualification du chef de chantier",
    "conducteur_travaux_nom": "conducteur de travaux",
    "conducteur_travaux_qualification": "qualification du conducteur de travaux",
    "materiel_specifique": "matériel propre à ce chantier",
    "particularites": "contraintes particulières",
}


def chantier_dit(variables: dict[str, Any]) -> dict[str, Any]:
    """Les réponses données à l'étape « Rédiger », et les semaines de chaque phase, celles du planning que le mémoire porte en dessin."""
    dit = {nom: variables[cle] for cle, nom in _CHANTIER.items() if variables.get(cle)}
    if phases := phases_valides(variables.get("gantt_phases")):
        dit["phases du chantier"] = [f"{semaines(p)} : {p['nom']} ({accord(p['duree'], 'semaine', 'semaines')})" for p in phases]
    return dit
