"""Une note que le règlement demande à côté du mémoire, et que le mémoire contient : « Note environnementale », « Moyens humains et matériels ».

Même raison que pour le planning (`planning_remis`) : là où une pièce de l'offre est attendue dans son propre fichier, un chapitre du mémoire
n'en tient pas lieu. La note en reprend les parties, telles quelles, dans leur ordre. Le mémoire n'en dit rien : pas de fichier, et l'écran
le dit. Ce qui se lit chez un fabricant ou se calcule (fiche technique, note de calcul) reste à joindre. Pur."""
from __future__ import annotations

import re
from typing import Any, NamedTuple

from services.memoire_criteres import id_du_critere, unites_precises
from services.renvois_memoire import en_titres, numeros_de
from services.sans_accents import sans_accents
from services.structure_memoire import Chapitre, Section, chapitres_du_memoire, parties_suivies, texte_de, texte_utile
from services.sujets_memoire import sujets

EXTRAIT = "extrait_memoire"                 # son type dans la liste des pièces

_NOTE = re.compile(r"(?:(?:une?|la|les?) )?(?:courte |breve )?(?:(?:note|notice|demarche|methodologie|organigramme|memoire(?! (?:technique|justificatif|methodologique)))\b|moyens (?:humains|materiels)\b|"
                   r"organisation d(?:u|es) (?:chantier|travaux)\b|so(?:[gs]ed|gred|paq|pre|pae)\b|schema (?:d'organisation|organisationnel)\b(?=.*\b(?:dechets?|plan d'assurance|plan de respect)\b))")
_D_UN_AUTRE = re.compile(r"\b(?:calculs?|dimensionnement|incendie|fabricants?|produits?|entretien|maintenance|utilisation|montage|pose|incidences?|"
                         r"proposes?|equivalente?s?)\b|^(?:une? |la )?(?:note|notice) technique")
# Ce que le mémoire effleure sans le traiter : une note entière n'en sort pas.
_EFFLEURE = frozenset({"partie_a.fournisseurs", "partie_a.references", "partie_a.engagement_qualitatif", "partie_c.gpa", "partie_c.delai"})
_DECHETS = frozenset({"partie_b.dechets"})
_PLAN_DES_DECHETS = re.compile(r"(?:(?:une?|la|les?) )?(?:so(?:[gs]ed|gred)\b|schema (?:d'organisation|organisationnel)\b.*\bdechets?\b)")      # « organisation » n'y est pas celle du chantier
_ENVIRONNEMENT = frozenset({"partie_c.mesures_environnementales", "partie_b.environnement", "partie_b.dechets"})
_CHANTIER_PROPRE = re.compile(r"\bchantiers? (?:propres?|verts?)\b|\b(?:limitation|maitrise|reduction) des (?:consommations|deplacements|transports)\b|"
                              r"\bconsommations et (?:des )?transports\b")
# Un critère qui note aussi autre chose : « Valeur technique et environnementale ».
_ET_LE_RESTE = re.compile(r"\b(?:techniques?|social\w*|societal\w*)\b")

# Ce qu'un « mémoire environnemental » dit aussi des matériaux, et que le mémoire range avec eux ou dans une partie à part.
_VIE_DES_MATERIAUX = re.compile(r"\bcomposition\b.*\b(?:materiaux|produits|equipements)\b|"
                                r"\b(?:durabilite|reparabilite|longevite|(?:duree|cycle) de vie|pieces de rechange)\b")


class _Partie(NamedTuple):
    chapitre: Chapitre
    sections: list[Section]
    entier: bool


def cles_de(nom: str | None) -> frozenset[str]:
    """Les parties du modèle dont parle cette pièce ; vide : ce n'est pas une note que le mémoire contient."""
    plie = " ".join(sans_accents((nom or "").replace("-", " ")).lower().split())
    if not _NOTE.match(plie) or _D_UN_AUTRE.search(plie):
        return frozenset()
    if _PLAN_DES_DECHETS.match(plie):
        return _DECHETS
    cles = frozenset(c for s in sujets(nom or "") if s.principale not in _EFFLEURE for c in (s.principale, *s.gardees, *s.jumelles))
    return cles | _ENVIRONNEMENT if cles & _ENVIRONNEMENT and "dechet" not in plie else cles


def remplace(ajoutee: str | None, demandee: str | None) -> bool:
    """La pièce que le client ajoute est la note demandée : il donne la sienne."""
    return bool(cles_de(demandee) & frozenset(s.principale for s in sujets((ajoutee or "").replace("_", " "))))


def du_memoire(contenu: dict[str, Any] | None, nom: str | None, criteres: Any = None) -> dict[str, Any] | None:
    """Le contenu d'un mémoire réduit aux parties de cette note, renumérotées. None : il n'en dit rien. `criteres` : ceux du règlement."""
    cles = cles_de(nom)
    notees = _notees_avec(contenu, criteres, cles)
    gardees = [p for chapitre in chapitres_du_memoire(contenu) if cles and (p := _gardees(contenu, chapitre, cles, notees)).sections]
    if not gardees and cles == _DECHETS:    # une rubrique de l'acheteur les réunit : « gestion des déchets, réduction des émissions »
        leurs = frozenset(f"{s.partie}.{s.cle}" for chapitre in chapitres_du_memoire(contenu) for s in chapitre.sections
                          if "partie_b.dechets" in {x.principale for x in sujets(_sans_numero(s.intitule, " "))})
        gardees = [p for chapitre in chapitres_du_memoire(contenu) if leurs and (p := _gardees(contenu, chapitre, cles, leurs)).sections]
    if not gardees and cles == _DECHETS:    # à défaut, son chapitre
        gardees = [p for chapitre in chapitres_du_memoire(contenu) if (p := _gardees(contenu, chapitre, _ENVIRONNEMENT)).sections]
    if not gardees:
        return None
    if len(gardees) == 1:                   # un chapitre du même nom que la note : ses parties en sont les chapitres
        gardees = [gardees[0]._replace(entier=False)]
    note: dict[str, Any] = {}
    parties, titres = [], _titres(contenu, {s for p in gardees for s in p.sections})
    for partie in gardees:
        seule = not partie.entier or len(partie.sections) == 1
        for rang, section in enumerate(partie.sections, 1):
            if seule or rang == 1:
                titre = _sans_numero(section.intitule, " ") if seule and section.intitule else _sans_numero(partie.chapitre.titre, ". ")
                chapitre = {"id": f"{partie.chapitre.id}_{rang}", "titre": titre, "numero": str(len({p["chapitre"]["id"] for p in parties}) + 1)}
            parties.append({"partie": section.partie, "sous_cle": section.cle, "titre": _sans_numero(section.intitule, " ") or chapitre["titre"],
                            "numero": "" if seule else f"{chapitre['numero']}.{rang}", "chapitre": chapitre})
            note.setdefault(section.partie, {})[section.cle] = en_titres(texte_de(contenu, section), titres)
    return {**note, "_plan": {"parties": parties}}


def _notees_avec(contenu: Any, criteres: Any, cles: frozenset[str]) -> frozenset[str]:
    """Les parties écrites pour les seuls sous-critères d'un critère qui note cela : sous « Performance environnementale », le règlement
    range aussi « Consommations et transports », que son titre seul ne rattache à rien. Un sous-critère d'un autre sujet n'en est pas."""
    siens = {id_du_critere(critere, nom) for critere, nom, _poids in unites_precises(criteres)
             if critere != nom and _en_parle(critere, cles) and not _ET_LE_RESTE.search(sans_accents(critere).lower())
             and cles.issuperset(s.principale for s in sujets(nom))}
    return frozenset(f"{p['partie']}.{p['sous_cle']}" for p in parties_suivies(contenu) or ()
                     if p.get("criteres") and siens.issuperset(p["criteres"])) if siens else frozenset()


def _gardees(contenu: Any, chapitre: Chapitre, cles: frozenset[str], notees: frozenset[str] = frozenset()) -> _Partie:
    """Le chapitre entier quand il ne parle que de cela ; sinon celles de ses parties qui en parlent."""
    ecrites = [s for s in chapitre.sections if texte_utile(texte_de(contenu, s))]
    if not chapitre.habituel and (_en_parle(_sans_numero(chapitre.titre, ". "), cles)
                                  or notees.issuperset(f"{s.partie}.{s.cle}" for s in ecrites)):
        return _Partie(chapitre, ecrites, True)
    return _Partie(chapitre, [s for s in ecrites if f"{s.partie}.{s.cle}" in cles | notees
                              or s.cle.startswith("ajout_") and _en_parle(_sans_numero(s.intitule, " "), cles)
                              or cles >= _ENVIRONNEMENT and _VIE_DES_MATERIAUX.search(sans_accents(s.intitule).lower())], False)


def _en_parle(titre: str, cles: frozenset[str]) -> bool:
    dits = {s.principale for s in sujets(titre)}
    return bool(dits & cles) and dits <= cles | {"partie_a.fournisseurs"} or cles >= _ENVIRONNEMENT and bool(
        _CHANTIER_PROPRE.search(sans_accents(titre).lower()))


def _sans_numero(titre: str, coupe: str) -> str:
    return titre.partition(coupe)[2]


def _titres(contenu: Any, gardees: set[Section]) -> dict[str, str | None]:
    """« voir 2.1 » : ce numéro est celui du mémoire. La note dit le titre, et que la partie est restée dans le mémoire."""
    titres: dict[str, str | None] = {}
    for chapitre in chapitres_du_memoire(contenu):
        if not chapitre.habituel:
            entier = gardees.issuperset(chapitre.sections)
            for (numero, titre), ici in zip(numeros_de(chapitre), (entier, *(s in gardees for s in chapitre.sections if s.intitule))):
                titres[numero] = f"« {titre} »" if ici else f"« {titre} » du mémoire technique"
    return titres
