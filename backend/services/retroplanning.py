"""
Rétro-planning auto (C20) — déterministe, 0 € API.

Construit la timeline du lot à partir des champs critiques (C5) :
    visite de site (si obligatoire et datée) → date limite des questions
    → dépôt recommandé (le jour ouvré d'avant) → deadline.

Aucune date n'est JAMAIS inventée : une étape sans date n'apparaît pas, ni celle que le dossier ne donne qu'en mots
(« sur rendez-vous », « dix jours avant la remise »).
Les dates passées sont marquées (passed=True), pas supprimées.
"""
from datetime import date
from typing import List, Optional

from services.echeance import jour_de
from services.heure_paris import aujourdhui, jour_ouvre_d_avant


def _step(sid: str, label: str, jour: date, heure: Optional[str] = None,
          note: Optional[str] = None, today: Optional[date] = None) -> dict:
    return {
        "id": sid,
        "label": label,
        "date": jour.isoformat(),
        "heure": heure,
        "note": note,
        "passed": jour < (today or aujourdhui()),
    }


def build_retroplanning(critical_fields: dict, today: Optional[date] = None) -> List[dict]:
    """critical_fields (format C5, un lot) → étapes ordonnées de la timeline."""
    cf = critical_fields or {}
    steps: List[dict] = []

    def _value(key):
        return (cf.get(key) or {}).get("value")

    # ── Visite de site — uniquement si OBLIGATOIRE et datée ──────────────────
    visite = _value("visite_site") or {}
    if visite.get("statut") == "obligatoire" and (jour := jour_de(visite)):
        proposes = [j for d in visite.get("jours") or () if (j := jour_de({"date": d}))]
        # Plusieurs jours au choix : le prochain, et le dernier d'une période. Le premier passé, la visite reste à faire.
        jour = next((j for j in proposes if j >= (today or aujourdhui()) and not visite.get("periode")), max(proposes, default=jour))
        steps.append(_step(
            "visite", "Dernier jour pour la visite obligatoire" if visite.get("periode") else "Visite de site obligatoire", jour, today=today,
            note="Le règlement propose d’autres jours : voir « Visite du site »." if len(proposes) > 1 and not visite.get("periode") else None,
        ))

    # ── Date limite des questions ─────────────────────────────────────────────
    if jour := jour_de({"date": _value("date_limite_questions")}):
        steps.append(_step(
            "questions", "Dernier jour pour poser vos questions", jour, today=today,
        ))

    # ── Dépôt recommandé (une remise un lundi se dépose le vendredi, aide et signataire joignables) puis deadline ──
    remise = _value("date_limite_remise") or {}
    if jour := jour_de(remise):
        steps.append(_step(
            "depot_recommande",
            "Dépôt recommandé",
            jour_ouvre_d_avant(jour),
            note="Les plateformes de dépôt saturent le dernier jour : visez le jour ouvré d’avant.",
            today=today,
        ))
        steps.append(_step(
            "deadline", "Remise des offres", jour,
            heure=remise.get("heure"), today=today,
        ))

    steps.sort(key=lambda s: s["date"])
    return steps
