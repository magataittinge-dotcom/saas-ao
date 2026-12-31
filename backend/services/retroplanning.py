"""
Rétro-planning auto (C20) — déterministe, 0 € API.

Construit la timeline du lot à partir des champs critiques (C5) :
    dernier jour pour demander la visite, pour l'annoncer → visite de site (si obligatoire et datée, ou à faire avant un jour)
    → date limite des questions → dépôt recommandé (le jour ouvré d'avant) → deadline.

Aucune date n'est JAMAIS inventée : une étape sans date n'apparaît pas, ni celle que le dossier ne donne qu'en mots
(« sur rendez-vous », « dix jours ouvrés avant la remise »).
Les dates passées sont marquées (passed=True), pas supprimées.
"""
import re
from datetime import date, timedelta
from typing import List, Optional

from services.echeance import jour_de
from services.heure_paris import aujourdhui, jour_ouvre_d_avant


_A_UNE_HEURE = re.compile(r"à (\d{1,2})\sh(?:\s(\d\d))?")       # une seule : « de 9 h à 12 h » se lit au bloc de la visite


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

    remise = _value("date_limite_remise") or {}
    jour_de_remise = jour_de(remise)

    # ── Visite de site : datée, et obligatoire, ou que l'acheteur dit recommander ou compter dans l'analyse des offres ──
    visite = _value("visite_site") or {}
    conseillee = visite.get("statut") == "facultative" and (visite.get("conseillee") or visite.get("compte"))
    jour = jour_de(visite) if visite.get("statut") == "obligatoire" or conseillee else None
    laquelle = "Visite du site, recommandée" if visite.get("conseillee") else "Visite du site, prise en compte"
    if jour:
        proposes = [j for d in visite.get("jours") or () if (j := jour_de({"date": d}))]
        # Plusieurs jours au choix : le prochain, et le dernier d'une période. Le premier passé, la visite reste à faire.
        jour = next((j for j in proposes if j >= (today or aujourdhui()) and not visite.get("periode")), max(proposes, default=jour))
        dite = _A_UNE_HEURE.fullmatch((visite.get("heures") or {}).get(jour.isoformat()) or "")
        steps.append(_step(
            "visite", laquelle if conseillee else "Dernier jour pour la visite obligatoire" if visite.get("periode") else "Visite de site obligatoire",
            jour, today=today,
            heure=f"{dite[1]}h{dite[2] or '00'}" if dite and not visite.get("periode") else None,
            note="Le règlement propose d’autres jours : voir « Visite du site »." if len(proposes) > 1 and not visite.get("periode") else None,
        ))

    # Jusqu'à quand elle se demande, et se fait : un jour écrit, ou des jours comptés depuis la remise retenue.
    for limite in visite.get("limites") or ():
        if limite["quoi"] == "annonce":                       # comptée depuis la visite : sans elle, l'acheteur ne laisse pas entrer
            if jour and limite.get("jours"):
                steps.append(_step("visite_annonce", "Dernier jour pour annoncer votre visite", jour - timedelta(days=limite["jours"]), today=today,
                                   note=f"Le règlement demande de prévenir l’acheteur {limite['delai']} avant."))
            continue
        jour_limite = jour_de(limite) or (jour_de_remise - timedelta(days=limite["jours"]) if jour_de_remise and limite.get("jours") else None)
        if not jour_limite or limite["quoi"] == "visite" and (visite.get("statut") != "obligatoire" or jour):
            continue
        steps.append(_step(
            limite["quoi"] + "_limite", "Dernier jour pour demander la visite" if limite["quoi"] == "demande" else "Dernier jour pour la visite obligatoire",
            jour_limite, today=today, note="Le règlement ne l’impose pas." if visite.get("statut") == "facultative" else None,
        ))

    # ── Date limite des questions ─────────────────────────────────────────────
    if jour := jour_de({"date": _value("date_limite_questions")}):
        steps.append(_step(
            "questions", "Dernier jour pour poser vos questions", jour, today=today,
        ))

    # ── Dépôt recommandé (une remise un lundi se dépose le vendredi, aide et signataire joignables) puis deadline ──
    if jour := jour_de_remise:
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
