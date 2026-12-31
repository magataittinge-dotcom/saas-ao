"""La structure d'un mémoire : ses chapitres, leurs sections, et les titres qu'ils portent.

Une seule lecture pour le Word, le compte des passages à compléter, la relecture et les sous-critères servis :

- au plan habituel, trois chapitres, les parties A, B et C, et leurs sections numérotées dans chacune ;
- au plan de l'acheteur, ses chapitres à lui, dans son ordre, sous ses numéros et ses titres. Chaque partie du plan suivi (``_plan``,
  rangé avec le mémoire) porte alors son ``numero`` et son ``chapitre`` (``numeroter``).

Les clés du contenu (``partie_a.references``…) sont les mêmes dans les deux cas. Module pur : ni base, ni fichier, ni modèle.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Les 25 sections du modèle, dans l'ordre du document.
MODELE: dict[str, tuple[tuple[str, str], ...]] = {
    "partie_a": (
        ("implantation", "Implantation géographique"),
        ("historique", "Historique"),
        ("engagement_qualitatif", "Engagement qualitatif"),
        ("activites", "Nos activités"),
        ("organigramme", "Organigramme"),
        ("roles_missions", "Rôles et missions de l'équipe d'encadrement"),
        ("moyens_informatiques", "Moyens informatiques"),
        ("vehicules", "Véhicules"),
        ("materiel", "Matériel"),
        ("references", "Références chantiers"),
        ("fournisseurs", "Fournisseurs"),
    ),
    "partie_b": (
        ("demarrage", "Démarrage du chantier"),
        ("interlocuteur", "Interlocuteur dédié"),
        ("qualite_ouvrages", "Qualité des ouvrages"),
        ("respect_planning", "Respect du planning"),
        ("securite", "Dispositions relatives à la sécurité"),
        ("dechets", "Traitement des déchets"),
        ("environnement", "Environnement"),
    ),
    "partie_c": (
        ("methodologie", "Méthodologie détaillée"),
        ("effectifs", "Effectifs dédiés au chantier"),
        ("materiels", "Matériels dédiés"),
        ("hygiene_securite", "Hygiène et sécurité"),
        ("mesures_environnementales", "Mesures environnementales"),
        ("gpa", "Garantie de parfait achèvement (GPA)"),
        ("delai", "Délai de travaux"),
    ),
}
_TITRES_DES_PARTIES = {
    "partie_a": "PARTIE A — PRÉSENTATION GÉNÉRALE",
    "partie_b": "PARTIE B — PRÉSENTATION DE LA PRESTATION",
    "partie_c": "PARTIE C — MÉTHODOLOGIE MISE EN ŒUVRE",
}


def cle_entiere(partie: dict) -> str:
    """Le nom d'une section dans tout le mémoire : « partie_b.dechets », « partie_c.ajout_1 »."""
    return f"{partie['partie']}.{partie['sous_cle']}"


@dataclass(frozen=True)
class Section:
    partie: str          # « partie_a »
    cle: str             # « references », « ajout_2 »
    intitule: str        # « 10. Références chantiers », « 2.1 Références » ; vide quand le texte vient droit sous le titre du chapitre
    lisible: str         # le nom de la section à l'écran : « Partie A · Références chantiers », « 2.1 Références »


@dataclass(frozen=True)
class Chapitre:
    id: str              # « partie_a », ou l'identifiant du chapitre du plan
    titre: str           # « PARTIE A — PRÉSENTATION GÉNÉRALE », « 2. Moyens humains et matériels »
    sections: tuple[Section, ...]

    @property
    def habituel(self) -> bool:
        """Une partie du plan habituel, pas un chapitre de l'acheteur."""
        return self.id in MODELE

    @property
    def imprime(self) -> str:
        """Le titre dans le Word, en minuscules comme tous les autres : « Partie A — Présentation générale »."""
        lettre, _, nom = self.titre.removeprefix("PARTIE ").partition(" — ")
        return f"Partie {lettre} — {nom.capitalize()}" if self.habituel else self.titre


def parties_suivies(contenu: Any) -> list[dict] | None:
    """Les parties du plan suivi à la rédaction, dans l'ordre ; None pour un mémoire écrit sans plan."""
    plan = contenu.get("_plan") if isinstance(contenu, dict) else None
    parties = plan.get("parties") if isinstance(plan, dict) else None
    if not isinstance(parties, list):
        return None
    return [p for p in parties if isinstance(p, dict)
            and all(isinstance(p.get(k), str) for k in ("partie", "sous_cle", "titre")) and p["partie"] in MODELE]


def chapitre_de(partie: dict) -> dict | None:
    """Le chapitre de l'acheteur qui porte cette partie d'un plan suivi ; None au plan habituel."""
    chapitre = partie.get("chapitre")
    entier = (isinstance(chapitre, dict) and isinstance(partie.get("numero"), str)
              and all(isinstance(chapitre.get(k), str) for k in ("id", "titre", "numero")))
    return chapitre if entier else None


def parties_par_chapitres(contenu: Any) -> list[dict] | None:
    """De même, quand elles sont rangées dans les chapitres de l'acheteur ; None au plan habituel."""
    suivies = parties_suivies(contenu)
    return suivies if suivies and all(chapitre_de(p) for p in suivies) else None


def plan_range(plan: list[dict]) -> dict:
    """Le plan suivi, tel qu'il se range avec le mémoire (``_plan``) : l'export, le sommaire et « Refaire » y lisent les titres, l'ordre et
    les numéros, même si le plan du dossier change ensuite ; le sommaire, les sous-critères que chaque partie devait servir."""
    parties = []
    for p in plan:
        rangee = {k: p[k] for k in ("partie", "sous_cle", "titre")}
        if chapitre := chapitre_de(p):
            rangee.update(numero=p["numero"], chapitre={k: chapitre[k] for k in ("id", "titre", "numero")})
        if criteres := [c["id"] for c in p.get("criteres") or () if c.get("id")]:
            rangee["criteres"] = criteres
        parties.append(rangee)
    return {"parties": parties}


def plan_redige(contenu: Any, plan: list[dict] | None) -> list[dict]:
    """Le plan d'un mémoire déjà écrit, pour en refaire une partie à sa place et sous son titre.

    ``plan`` : celui du dossier aujourd'hui (``plan_fiches.pour_generation``), pour ce qu'il dit de ces parties (fiche, sous-critères,
    demandes de l'acheteur), même si l'entreprise en a changé l'ordre, les titres ou les chapitres. Il vaut aussi, sans ses chapitres,
    pour un mémoire écrit sans plan."""
    dites = {(p["partie"], p["sous_cle"]): {k: v for k, v in p.items() if k not in ("chapitre", "numero")} for p in plan or ()}
    demandes = {p["chapitre"]["id"]: p["chapitre"].get("demande") for p in plan or () if p.get("chapitre")}
    suivies = parties_suivies(contenu)
    if suivies is None:
        return [p for p in dites.values() if not p.get("ajout")]
    par_chapitres = parties_par_chapitres(contenu) is not None
    sortie = []
    for p in suivies:
        rangee = {k: p[k] for k in ("partie", "sous_cle", "titre")}
        ajout = p["sous_cle"].startswith("ajout_")
        dite = dites.get((p["partie"], p["sous_cle"])) or {}
        if ajout and dite.get("titre") != p["titre"]:
            dite = {}                       # ce numéro d'ajout est celui d'une autre partie dans le plan d'aujourd'hui
        if par_chapitres:
            rangee.update(numero=p["numero"], chapitre={**p["chapitre"], "demande": demandes.get(p["chapitre"]["id"])})
        sortie.append({**dite, **rangee, "ajout": ajout})
    return sortie


def _partie_habituelle(partie: str, suivies: list[dict] | None) -> Chapitre:
    titres = MODELE[partie] if suivies is None else [(p["sous_cle"], p["titre"]) for p in suivies if p["partie"] == partie]
    sections = []
    for n, (cle, titre) in enumerate(titres, 1):
        intitule = f"{n}. {titre}"
        sections.append(Section(partie, cle, intitule, f"Partie {partie[-1].upper()} · {intitule if suivies is None else titre}"))
    return Chapitre(partie, _TITRES_DES_PARTIES[partie], tuple(sections))


def _chapitres_de_l_acheteur(suivies: list[dict]) -> list[Chapitre]:
    parties: dict[str, list[dict]] = {}
    for p in suivies:
        parties.setdefault(p["chapitre"]["id"], []).append(p)
    chapitres = []
    for identifiant, siennes in parties.items():
        chapitre = siennes[0]["chapitre"]
        titre = f"{chapitre['numero']}. {chapitre['titre']}"
        intitules = [f"{p['numero']} {p['titre']}" if p["numero"] else "" for p in siennes]
        chapitres.append(Chapitre(identifiant, titre, tuple(
            Section(p["partie"], p["sous_cle"], intitule, intitule or titre) for p, intitule in zip(siennes, intitules))))
    return chapitres


def chapitres_du_memoire(contenu: Any) -> list[Chapitre]:
    """Les chapitres d'un mémoire et leurs sections, rédigées ou non, dans l'ordre du document (sans le préambule)."""
    if suivies := parties_par_chapitres(contenu):
        return _chapitres_de_l_acheteur(suivies)
    suivies = parties_suivies(contenu)
    return [_partie_habituelle(partie, suivies) for partie in MODELE]


def texte_de(contenu: Any, section: Section) -> str:
    """Le texte rédigé d'une section ; vide s'il n'y en a pas."""
    partie = contenu.get(section.partie) if isinstance(contenu, dict) else None
    texte = partie.get(section.cle) if isinstance(partie, dict) else None
    return texte if isinstance(texte, str) and texte.strip() else ""


A_REGENERER = "[À COMPLÉTER : partie à rédiger, avec « Refaire cette partie »]"     # ce que porte une section dont la rédaction a échoué
_NON_REDIGEE = (A_REGENERER, "[SECTION À RÉGÉNÉRER")                                # le second : les mémoires écrits avant


def texte_utile(valeur: Any) -> str:
    """Un texte rédigé ; vide si ce n'en est pas un, ou si sa rédaction a échoué."""
    return valeur if isinstance(valeur, str) and valeur.strip() and not valeur.lstrip().startswith(_NON_REDIGEE) else ""


def sections_a_rediger(contenu: Any) -> tuple[list[str], int]:
    """(« partie_b.dechets », … : celles dont la rédaction a échoué, combien sont écrites), préambule à part."""
    sections = [(f"{partie}.{cle}", texte) for partie in MODELE for cle, texte in ((contenu or {}).get(partie) or {}).items() if isinstance(texte, str)]
    return [s for s, texte in sections if texte.strip() and not texte_utile(texte)], sum(bool(texte_utile(texte)) for _, texte in sections)


# ── Les numéros ───────────────────────────────────────────────────────────────

_ROMAINS = [d + u for d in ("", "X", "XX", "XXX") for u in ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX")][1:]
_LETTRES = [chr(c) for c in range(ord("A"), ord("Z") + 1)]
_ECRITURES = ([str(n) for n in range(1, 100)], _ROMAINS, [r.lower() for r in _ROMAINS], _LETTRES, [x.lower() for x in _LETTRES])


def _suite(reperes: list[str]) -> list[str]:
    """Les numéros d'une suite de titres. ``reperes`` : ceux de l'acheteur, vides pour un titre qu'il n'a pas numéroté. Les siens
    sont gardés, dans son écriture (« 2 », « II », « B »), tant qu'ils se suivent : le chapitre que son cadre numérote 4 reste le 4,
    même sans le 3. Les autres prennent le numéro suivant ; et si l'entreprise a changé l'ordre, tout est renuméroté."""
    ecriture = next((e for e in _ECRITURES if all(r in e for r in reperes if r)), _ECRITURES[0])
    rangs = [ecriture.index(r) + 1 if r in ecriture else 0 for r in reperes]
    connus = [r for r in rangs if r]
    if connus != sorted(connus):
        rangs = [0] * len(rangs)
    sortie, dernier = [], 0
    for rang in rangs:
        dernier = max(rang, dernier + 1)
        sortie.append(ecriture[dernier - 1] if dernier <= len(ecriture) else str(dernier))
    return sortie


def numeroter(parties: list[dict], numeros: dict[str, str]) -> list[dict]:
    """Les parties d'un plan par chapitres, avec leur ``numero`` (« 2.1 ») et celui de leur chapitre (« 2 »). ``numeros`` : ceux que
    l'acheteur donne, par identifiant de rubrique (« 2 », « 2.1 », « II.B »). La partie qui ouvre un chapitre sous le même titre que lui
    n'a pas de numéro : son texte vient droit sous le titre du chapitre."""
    chapitres: dict[str, list[dict]] = {}
    for p in parties:
        chapitres.setdefault(p["chapitre"]["id"], []).append(p)
    de_l_acheteur = [numeros.get(identifiant) or "" for identifiant in chapitres]
    sortie = []
    for siennes, sien, numero in zip(chapitres.values(), de_l_acheteur, _suite([n.rpartition(".")[2] for n in de_l_acheteur])):
        introduction = siennes[0]["titre"] == siennes[0]["chapitre"]["titre"]
        reperes = []
        for p in siennes[introduction:]:
            parent, _, dernier = (numeros.get(p.get("attendue") or "") or "").rpartition(".")
            reperes.append(dernier if sien and parent == sien else "")        # venue d'un autre chapitre, elle prend la suite de celui-ci
        les_numeros = ([""] if introduction else []) + [f"{numero}.{n}" for n in _suite(reperes)]
        sortie += [{**p, "numero": n, "chapitre": {**p["chapitre"], "numero": numero}} for p, n in zip(siennes, les_numeros)]
    return sortie
