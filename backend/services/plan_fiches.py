"""La fiche de chaque partie du plan (B2) : ce que le dossier exige, ce que l'entreprise peut mettre en avant.

Tout est déterministe, sans IA, et recalculé à chaque lecture. Trois règles simples, testées :

1. Exigences (RC, CCTP, CCAP déjà lues par l'analyse) : une exigence va à une partie quand elle emploie au moins DEUX
   mots du thème de la partie, ou un mot du thème ET un mot du titre de la partie. Les exigences de candidature
   (pièces administratives) et celles qui parlent de prix ne sont jamais rattachées (frontière chiffrage). Huit au plus.
2. Cases : une référence, une personne ou un matériel est PROPOSÉ là où il parle du thème de la partie, et COCHÉ D'AVANCE là où il la
   sert vraiment : les références du métier du lot, les personnes d'après leur fonction, le matériel dans ses propres parties.
3. L'écran dit vrai : ce qu'il montre coché est ce que la rédaction reçoit, choisi par l'entreprise ou coché d'avance. Décoché, rien
   ne part.

Le texte libre n'est jamais une consigne : voir ``texte_libre`` (délimité, nettoyé).
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Optional

from services.accords import accord
from services.corps_metier import classer, engin_hors_metier
from services.memoire_criteres import _COURANTES, _est_prix, _racines, _racines_precises, id_du_critere, theme_de
from services.nom_client import nom_du_client
from services.plan_memoire import chapitres_du_plan, demandes
from services.structure_memoire import numeroter
from services.texte_libre import abreger, texte_libre_propre
from services.visuels.organigramme import CHANTIER, DIRECTION, ENCADREMENT, SUPPORT, TERRAIN, classer_poste

MAX_EXIGENCES = 8
MAX_REFERENCES = 35
MAX_PERSONNES = 20
MAX_MATERIEL = 30
_TEXTE_EXIGENCE = 400


# ── Exigences ─────────────────────────────────────────────────────────────────

def exigences_par_partie(plan: list[dict], exigences: list[dict]) -> dict[str, list[dict]]:
    """``exigences`` : ``[{"id", "texte", "categorie", "source"}]``. Rend ``{cle de partie: [exigence…]}`` (gardées seulement)."""
    candidates = []
    for e in exigences:
        texte = (e.get("texte") or "").strip()
        if not texte or e.get("categorie") == "candidature" or _est_prix(texte):
            continue
        candidates.append((e, _racines(texte)))
    sortie: dict[str, list[dict]] = {}
    for p in plan:
        if p.get("retiree"):
            continue
        theme = theme_de(p["cle"], p["titre"]) - _COURANTES
        titre = _racines_precises(p["titre"])
        notes = []
        for rang, (e, racines) in enumerate(candidates):
            communs = racines & theme
            if len(communs) >= 2 or (communs and racines & titre):
                notes.append((-len(communs), rang, e))
        notes.sort(key=lambda n: (n[0], n[1]))
        sortie[p["cle"]] = [{"id": e.get("id"), "texte": e["texte"].strip()[:_TEXTE_EXIGENCE], "source": e.get("source")}
                            for _s, _r, e in notes[:MAX_EXIGENCES]]
    return sortie


# ── Ce que « Mon entreprise » peut mettre en avant ────────────────────────────

@dataclass(frozen=True)
class Moyens:
    """Lus pour SON organisation, et pour elle seule : ce qui n'y est pas n'est jamais ni proposé ni transmis."""
    references: Sequence[Any] = ()          # models.reference.Reference
    equipe: Sequence[Any] = ()              # models.team_member.TeamMember
    materiel: Sequence[dict] = ()           # MemoireConfig.materiel_liste
    lot: Optional[str] = None               # le nom du lot, qui dit son métier


class Case(NamedTuple):
    id: str
    quoi: Any                               # la référence, la personne ou la ligne de matériel
    coche: bool


REFERENCES, METHODOLOGIE = "partie_a.references", "partie_c.methodologie"
ORGANIGRAMME, ROLES, EFFECTIFS, INTERLOCUTEUR = (
    "partie_a.organigramme", "partie_a.roles_missions", "partie_c.effectifs", "partie_b.interlocuteur")
_DE_L_EQUIPE = (ROLES, EFFECTIFS, ORGANIGRAMME, INTERLOCUTEUR)      # dans l'ordre où une personne s'y présente en entier
_DU_MATERIEL = frozenset({"partie_a.materiel", "partie_c.materiels"})

_REFERENCES_COCHEES = 8                     # dans « Références » : cinq à huit, comme un acheteur en attend
_EXEMPLES_COCHES = 3                        # ailleurs : des exemples, à l'appui de ce que la partie dit
_AILLEURS = 8

# Des mots du thème d'une partie qui, dans le nom d'un chantier ou d'un matériel, ne la concernent pas : « équipement public », « mise en
# œuvre », « outils », « eaux pluviales » (un réseau, pas l'environnement), « couche de base » (pas la base vie).
_TROP_COURANTS = _racines("mise en œuvre, équipement, outils, réalisation, gestion, eaux, base")

_RANG = {categorie: rang for rang, categorie in enumerate((DIRECTION, ENCADREMENT, CHANTIER, SUPPORT, TERRAIN))}


def _mots(*textes: Any) -> frozenset[str]:
    return _racines(" ".join(str(x) for x in textes if x)) - _TROP_COURANTS


def _references(cle: str, theme: frozenset[str], refs: list[tuple]) -> list[Case]:
    """``refs`` : (référence, du métier du lot ?, tous ses mots, ceux de sa description), de la plus proche du lot à la moins proche."""
    if cle == REFERENCES:
        return [Case(r.id, r, rang < _REFERENCES_COCHEES) for rang, (r, *_) in enumerate(refs[:MAX_REFERENCES])]
    if cle == METHODOLOGIE:
        return [Case(r.id, r, du_metier and rang < _EXEMPLES_COCHES) for rang, (r, du_metier, *_) in enumerate(refs[:_AILLEURS])]
    # Une référence prouve quelque chose sur la façon de mener un chantier (parties B et C) quand sa description en parle.
    prouve = not cle.startswith("partie_a.") and cle not in _DU_MATERIEL and cle not in _DE_L_EQUIPE
    cases: list[Case] = []
    for r, du_metier, mots, description in [ref for ref in refs if ref[2] & theme][:_AILLEURS]:
        coche = prouve and du_metier and bool(description & theme) and sum(c.coche for c in cases) < _EXEMPLES_COCHES
        cases.append(Case(r.id, r, coche))
    return cases


def _equipe_cochee(cle: str, categories: list[str]) -> Collection[int]:
    """Les rangs des personnes qu'une partie de l'équipe présente d'avance, d'après leur fonction ; tout le monde, faute de mieux."""
    def de(*voulues: str) -> list[int]:
        return [rang for rang, categorie in enumerate(categories) if categorie in voulues]

    tous = range(len(categories))
    if cle == INTERLOCUTEUR:
        return (de(ENCADREMENT) or de(DIRECTION) or de(CHANTIER) or tous)[:1]
    if cle == ROLES:
        return de(DIRECTION, ENCADREMENT, CHANTIER, SUPPORT) or tous
    if cle == EFFECTIFS:                    # sans conducteur de travaux, c'est le dirigeant qui mène le chantier
        return de(ENCADREMENT, CHANTIER, TERRAIN) if de(ENCADREMENT) else de(DIRECTION, CHANTIER, TERRAIN) or tous
    return tous


def _personnes(cle: str, theme: frozenset[str], gens: list[tuple]) -> list[Case]:
    """``gens`` : (personne, sa catégorie, les mots de sa fonction, tous ses mots), du dirigeant aux compagnons."""
    if cle in _DE_L_EQUIPE:
        gens = gens[:MAX_PERSONNES]
        coches = _equipe_cochee(cle, [categorie for _m, categorie, *_ in gens])
        return [Case(m.id, m, rang in coches) for rang, (m, *_) in enumerate(gens)]
    return [Case(m.id, m, bool(fonction & theme)) for m, _categorie, fonction, mots in gens if mots & theme][:MAX_PERSONNES]


def _materiel(cle: str, theme: frozenset[str], lignes: list[tuple]) -> list[Case]:
    """``lignes`` : (identifiant, ligne, ses mots, d'un autre métier que le lot ?), dans l'ordre de « Mon entreprise »."""
    return [Case(i, ligne, not ailleurs) for i, ligne, mots, ailleurs in lignes if cle in _DU_MATERIEL or mots & theme][:MAX_MATERIEL]


def _cases(plan: list[dict], moyens: Moyens) -> dict[str, dict[str, list[Case]]]:
    """Pour chaque partie gardée, les cases que montre sa fiche. Ce que l'entreprise a choisi prime sur ce qui est coché d'avance, et
    reste montré même quand mieux se propose depuis."""
    refs = [(r, du_metier, _mots(r.intitule, r.lot, r.description), _mots(r.description)) for r, du_metier in classer(moyens.references, moyens.lot)]
    gens = [(m, classer_poste(m.role), _mots(m.role, m.specialite), _mots(m.role, m.specialite, m.certifications, m.experience_resume))
            for m in moyens.equipe]
    gens.sort(key=lambda g: _RANG[g[1]])
    lignes = [(nom[:160], ligne, _mots(nom, ligne.get("famille")), engin_hors_metier(nom, moyens.lot))
              for ligne in moyens.materiel if (nom := str(ligne.get("designation") or "").strip())]
    sortes = {"references": (_references, refs, {r.id: r for r, *_ in refs}), "personnes": (_personnes, gens, {m.id: m for m, *_ in gens}),
              "materiel": (_materiel, lignes, {i: ligne for i, ligne, *_ in lignes})}
    sortie = {}
    for p in plan:
        if p.get("retiree"):
            continue
        theme = theme_de(p["cle"], p["titre"]) - _COURANTES
        fiche = p.get("fiche") or {}
        sortie[p["cle"]] = cases = {}
        for sorte, (proposer, connus, par_id) in sortes.items():
            cases[sorte] = proposer(p["cle"], theme, connus)
            if (choix := fiche.get(sorte)) is not None:
                proposees = {c.id for c in cases[sorte]}
                cases[sorte] = [*(c._replace(coche=c.id in choix) for c in cases[sorte]),
                                *(Case(i, par_id[i], True) for i in choix if i in par_id and i not in proposees)]
    return sortie


# ── Pour l'écran ──────────────────────────────────────────────────────────────

def _quantite(ligne: dict) -> str:
    quantite = ligne.get("quantite")
    return "" if quantite in (None, "") else f"{quantite} {ligne.get('unite') or ''}".strip()


_A_L_ECRAN = {
    "references": lambda r: (r.intitule, " · ".join(str(x) for x in (r.maitre_ouvrage, r.annee) if x)),
    "personnes": lambda m: (m.name, m.role),
    "materiel": lambda ligne: (str(ligne["designation"]).strip(), _quantite(ligne)),
}


def propositions(plan: list[dict], moyens: Moyens) -> dict[str, dict]:
    """Les cases de chaque partie gardée : ``{cle: {references, personnes, materiel}}``, chacune cochée ou non."""
    def montree(sorte: str, case: Case) -> dict:
        libelle, detail = _A_L_ECRAN[sorte](case.quoi)
        return {"id": case.id, "libelle": libelle, "detail": detail or None, "coche": case.coche}

    return {cle: {sorte: [montree(sorte, c) for c in cases] for sorte, cases in sortes.items()}
            for cle, sortes in _cases(plan, moyens).items()}


def references_cochees(plan: list[dict], moyens: Moyens) -> list[str]:
    """Les références que le plan présente, dans son ordre."""
    return list(dict.fromkeys(c.id for sortes in _cases(plan, moyens).values() for c in sortes["references"] if c.coche))


def ecartes(plan: list[dict], moyens: Moyens, sorte: str) -> list[str]:
    """Le matériel (ou les personnes) que des fiches montrent et qu'aucune ne coche : décoché partout, rien n'en part dans le mémoire."""
    cases = [c for sortes in _cases(plan, moyens).values() for c in sortes[sorte]]
    coches = {c.id for c in cases if c.coche}
    return list(dict.fromkeys(c.id for c in cases if c.id not in coches))


# ── Vers le générateur ────────────────────────────────────────────────────────

_RESUME_AU_PLUS = 300


def _reference_dite(r: Any) -> str:
    details = ", ".join(str(x) for x in (nom_du_client(r), r.annee) if x)
    return f"{r.intitule} ({details})" if details else r.intitule


def _personne_dite(m: Any) -> str:
    parcours = (m.specialite, accord(m.experience_years, "an d'expérience", "ans d'expérience") if m.experience_years else None,
                m.certifications, abreger(m.experience_resume, _RESUME_AU_PLUS))
    return " — ".join(filter(None, (f"{m.name}, {m.role}", " ; ".join(x.strip() for x in parcours if x and x.strip()))))


def _materiel_dit(ligne: dict) -> str:
    return " : ".join(filter(None, (str(ligne["designation"]).strip(), _quantite(ligne))))


def _presentees(cases: dict[str, dict[str, list[Case]]]) -> dict[str, str]:
    """La partie où chaque personne se présente en entier : une seule, pour que son parcours ne soit pas écrit trois fois."""
    ordre = sorted(cases, key=lambda cle: _DE_L_EQUIPE.index(cle) if cle in _DE_L_EQUIPE else len(_DE_L_EQUIPE))
    ou: dict[str, str] = {}
    for cle in ordre:
        for c in cases[cle]["personnes"]:
            if c.coche:
                ou.setdefault(c.id, cle)
    return ou


def pour_generation(plan: list[dict], rattachement: dict, moyens: Moyens = Moyens(), attendues: Iterable[dict] = (),
                    retenues: Optional[Collection[str]] = None) -> list[dict]:
    """Le plan tel que la rédaction le lit : les parties GARDÉES, dans l'ordre, avec titre, sous-critères servis (hors prix, par le
    thème), ce qui est coché dans la fiche, ligne libre et ce que le dossier demande pour elles, dans les mots de l'acheteur. Au plan de
    l'acheteur, chacune porte aussi son numéro et son chapitre, avec ce qu'il y demande.

    ``rattachement`` : ``rattacher_criteres(plan, …)`` ; ``attendues`` : ``parties_annoncees.parties_des_listes`` ; ``retenues`` : les
    références choisies à l'étape « Rédiger » (None : celles du plan). Décochée là, une référence du plan ne part pas ; ajoutée là, elle
    rejoint la partie des références."""
    par_id, par_partie = demandes(plan, list(attendues))
    parts = rattachement.get("parts") or {}
    cases = _cases(plan, moyens)
    ou = _presentees(cases)
    ajoutees = set(retenues or ()) - {c.id for sortes in cases.values() for c in sortes["references"] if c.coche}

    def mots(demande: dict | None) -> dict | None:
        return demande and {k: demande[k] for k in ("libelle", "details")}

    def lignes(cle: str) -> list[str]:
        """Ce qui est coché dans une partie, une ligne chacun."""
        coches = {sorte: [c for c in siennes if c.coche or (cle == REFERENCES and c.id in ajoutees)] for sorte, siennes in cases[cle].items()}
        dites = {
            "Références à mettre en avant :": [_reference_dite(c.quoi) for c in coches["references"] if retenues is None or c.id in retenues],
            "Personnes à présenter :": [_personne_dite(c.quoi) for c in coches["personnes"] if ou[c.id] == cle],
            "Personnes à nommer, présentées dans une autre partie :": [
                f"{c.quoi.name}, {c.quoi.role}" for c in coches["personnes"] if ou[c.id] != cle],
            "Matériel à citer :": [_materiel_dit(c.quoi) for c in coches["materiel"]],
        }
        return [ligne for titre, siennes in dites.items() if siennes for ligne in (titre, *(f"- {x}" for x in siennes))]

    sortie = []
    for p in plan:
        if p.get("retiree"):
            continue
        partie = {
            "partie": p["partie"], "sous_cle": p["cle"].split(".", 1)[1], "titre": p["titre"],
            "ajout": ".ajout_" in p["cle"],
            "criteres": [{"id": id_du_critere(s["critere"], s["nom"]), "nom": s["nom"], "poids": s["poids"]} | (
                {"critere": s["critere"], "part": parts[s["critere"], s["nom"]]} if (s["critere"], s["nom"]) in parts else {}) for s in rattachement["par_partie"].get(p["cle"], [])],
            "lignes": lignes(p["cle"]),
            "voulu": texte_libre_propre((p.get("fiche") or {}).get("voulu")),
            "demandes": [mots(d) for d in par_partie.get(p["cle"], [])],
        }
        if chapitre := p.get("chapitre"):
            partie.update(attendue=p.get("attendue"), chapitre={**chapitre, "demande": mots(par_id.get(chapitre["id"]))})
        sortie.append(partie)
    return numeroter(sortie, {i: d["numero"] for i, d in par_id.items()}) if chapitres_du_plan(plan) else sortie
