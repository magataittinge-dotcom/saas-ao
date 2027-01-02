"""Rattachement des sous-critères du RC aux parties du mémoire (E1) — déterministe, sans IA.

Le patron voit, pour chaque partie du mémoire, le ou les sous-critères de notation qu'elle traite (avec leur
poids), et ceux qu'aucune partie ne traite encore : « À couvrir ». Le calcul est un simple recoupement de mots :

1. une table de mots par sous-section (`_THEMES`) dit de quoi parle chaque partie ;
2. un sous-critère est rattaché à une partie quand l'un de ses mots est dans la table de cette partie ET que le
   texte rédigé de cette partie le confirme (le mot lui-même, ou au moins deux mots de la table : la partie
   parle bien de son thème) ; à défaut de table, quand les mots du sous-critère se retrouvent dans le texte
   (`_couvre_par_le_texte`).

Normalisation : accents, casse, ligatures, pluriels et féminins (racine de 7 lettres au plus), mots vides.

Frontière chiffrage (FERME) : le critère prix et tout sous-critère qui parle de prix, de coût ou de tarif sont
écartés AVANT tout calcul — Synorix ne commente jamais les prix. Les mots d'usage courant du BTP (« ouvrage »,
« chantier », « mesure »…) ne rattachent rien à eux seuls.

Un critère général sans détail (« Valeur technique ») se lit sur l'ensemble du mémoire : il n'est ni rattaché ni
« À couvrir ».
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import PurePath
from typing import Any

from services.structure_memoire import MODELE, chapitre_de, parties_suivies, texte_utile
from services.sujets_memoire import _sans_accents, sujets

PARTIES = tuple(MODELE)

_MOTS_VIDES = frozenset(
    "des les aux par pour sur avec dans une qui que ses son sans leur leurs ainsi afin vis visant "
    "prise prises pris cette ces est sont ete etre mis "
    "volet volets aspect aspects consideration considerations".split()     # « volet environnemental », « volet social » : le mot commun ne les rapproche pas
)

# Mots d'usage courant : ils ne désignent aucune partie à eux seuls.
_MOTS_COURANTS = frozenset(
    "mesure moyen valeur critere offre note technique ouvrage travaux chantier entreprise prestation "
    "propose proposee global generale general execution principal principale pertinence pertinent".split()
)

# Deux mots de l'acheteur pour une même chose : « note établie suite à la reconnaissance du chantier », « visite sur site ».
_MEMES = {"reconnaissance": "visite"}

# Un seul mot : écrit en deux, « ses sous-traitants » en comptait deux du même sujet.
_SOUS_TRAITANCE = re.compile(r"\bsous[\s-]?trait\w+")

# « Considérations sociales », « performance en matière sociale » : ce que l'acheteur note ; l'égalité et l'insertion, ce que l'entreprise y répond.
_SOCIAL = re.compile(r"\begalite (?:professionnelle|salariale|entre les (?:femmes|hommes))|\bfemmes?[\s/-]+(?:et )?hommes?\b"
                     r"|\binsertion (?:professionnelle|sociale|des publics|par l'activite)")

# Le chantier, pas l'histoire de l'entreprise.
_MONUMENT = re.compile(r"\b(monument|batiment|edifice|site|centre|patrimoine)s?\s+historiques?\b")

# « (PAE) » : le sigle que l'acheteur donne à la pièce qu'il note
_SIGLE = re.compile(r"\(\s*([A-Z]{3,6})\s*\)")

# « Valeur économique » se note sur le prix ; « insertion par l'activité économique », sur le mémoire.
_PRIX = ("prix", "cout", "tarif", "financ", "chiffr", "montant", "budget", "redevance",
         "valeur economique", "critere economique", "aspect economique", "offre economique")


def _racine(mot: str) -> str:
    if len(mot) > 3 and mot[-1] in "sx":
        mot = mot[:-1]
    if len(mot) > 4 and mot.endswith("e"):
        mot = mot[:-1]
    return mot[:7]


def _dire_autrement(plie: str) -> str:
    return _SOCIAL.sub(r"\g<0> social", _MONUMENT.sub(r"\1", _SOUS_TRAITANCE.sub("soustraitance", plie)))


def _mots(texte: str) -> list[str]:
    """Racines des mots utiles d'un texte, dans l'ordre (doublons conservés)."""
    sortie = []
    for brut in re.findall(r"[a-z0-9]+", _dire_autrement(_sans_accents(texte))):
        if len(brut) < 3 or brut in _MOTS_VIDES:
            continue
        sortie.append(_racine(_MEMES.get(brut, brut)))
    return sortie


def _racines(*mots: str) -> frozenset[str]:
    return frozenset(r for m in mots for r in _mots(m))


_COURANTES = _racines(*_MOTS_COURANTS)

# « Valeur technique appréciée au vu du mémoire justificatif » : ce que l'on juge et sur quelle pièce, pas de quoi parle le mémoire.
_DE_JUGEMENT = _COURANTES | _racines("memoire reponse pertinence dossier document justificatif contenu candidat soumissionnaire marche appreciation")
_DE_L_OFFRE = _racines("offre technique memoire reponse prestation dossier")
# « Respect du nombre de pages du cadre » : une règle de forme. Aucune partie ne l'écrit ; `limite_pages.py` la lit et l'affiche.
DES_PAGES = r"(?:respect|non[- ]respect|nombre|limite|limitation|depassement)s?\b(?: (?:du|de|des|la|nombre|limite|maximal|maximum))* pages?\b"
_DES_PAGES = re.compile(rf"\W*(?:l[ea] )?{DES_PAGES}(?! .*\bet\b)")
_APPUI = re.compile(r"(?<=\w)\W+(?:au vu|au regard|sur (?:la )?base|a partir|d'apres|(?:appreci|jug|evalu)ee?s?|notees?)\b")

# De quoi parle chaque sous-section du mémoire (clé = « partie.sous_section »).
_THEMES: dict[str, frozenset[str]] = {k: _racines(v) for k, v in {
    "partie_a.implantation": "implantation agence siege zone intervention proximite geographique",
    "partie_a.historique": "historique creation histoire experience savoir faire",
    "partie_a.engagement_qualitatif": "qualite certification qualibat engagement demarche amelioration label",
    "partie_a.activites": "activite metier corps competence savoir",
    "partie_a.organigramme": "organigramme organisation equipe direction encadrement humain hierarchique",
    "partie_a.roles_missions": "role mission encadrement conducteur chef responsable equipe humain personnel competence",
    "partie_a.moyens_informatiques": "informatique logiciel numerique outil bim tablette communication",
    "partie_a.vehicules": "vehicule camion utilitaire flotte transport livraison",
    "partie_a.materiel": "materiel engin outillage equipement echafaudage",
    "partie_a.references": "reference realisation similaire",
    "partie_a.fournisseurs": "fournisseur fourniture approvisionnement materiau produit provenance fabricant sous-traitant sous-traitance partenaire equipement",
    "partie_b.demarrage": "demarrage preparation installation etude visa base vie",
    "partie_b.interlocuteur": "interlocuteur contact communication relation suivi coordination reunion responsable",
    "partie_b.qualite_ouvrages": "qualite controle autocontrole reception conformite norme dtu prescription tolerance essai materiau produit equipement",
    "partie_b.respect_planning": "planning delai calendrier phasage jalon retard intemperie",
    "partie_b.securite": "securite prevention risque epi ppsps accident protection hygiene sante",
    "partie_b.dechets": "dechet tri benne evacuation valorisation recyclage bsd decharge gravat",
    "partie_b.environnement": "environnement nuisance bruit poussiere pollution ecologique durable biodiversite",
    "partie_c.methodologie": "methodologie methode procede execution oeuvre phase etape operatoire realisation preparation support application prescription",
    "partie_c.effectifs": "effectif personnel ouvrier oeuvre equipe humain compagnon encadrement qualification mobilise ressource",
    "partie_c.materiels": "materiel equipement engin outillage echafaudage machine nacelle",
    "partie_c.hygiene_securite": "hygiene securite sante prevention risque epi ppsps accident protection base vie",
    "partie_c.mesures_environnementales": "environnement ecologique nuisance bruit poussiere dechet eau energie durable pollution biodiversite",
    "partie_c.gpa": "garantie parfait achevement gpa reserve levee decennale reception",
    "partie_c.delai": "delai calendrier planning duree semaine jalon livraison",
}.items()}


_ECRITE = 10                   # mots (utiles) d'une partie qui répond : « Bonjour. » n'est pas un calendrier

_TITRES = {f"{partie}.{cle}": titre for partie, sections in MODELE.items() for cle, titre in sections}


# « CV avec références chiffrées », « objectifs chiffrés » : des nombres, pas un prix.
_CHIFFRES_SANS_PRIX = re.compile(r"\b(?:references?|experiences?|exemples?|objectifs?|engagements?|donnees?|resultats?|indicateurs?|bilans?) (?:\w+ )?chiffree?s?\b")


def _est_prix(nom: str) -> bool:
    n = _CHIFFRES_SANS_PRIX.sub("", _sans_accents(nom))
    return any(m in n for m in _PRIX)


def _comptes_par_section(contenu: Any) -> dict[str, Counter]:
    """Racines (avec leur nombre d'occurrences) du texte rédigé de chaque sous-section."""
    sortie: dict[str, Counter] = {}
    if not isinstance(contenu, dict):
        return sortie
    for part in PARTIES:
        bloc = contenu.get(part)
        if not isinstance(bloc, dict):
            continue
        for sous, valeur in bloc.items():
            texte = texte_utile(valeur)
            if texte:
                sortie[f"{part}.{sous}"] = Counter(_mots(texte))
    return sortie


def _couvre_par_le_texte(racines: frozenset[str], comptes: Counter) -> bool:
    """Sans table : toutes les racines du sous-critère (au moins les trois quarts s'il y en a plus de trois) sont
    dans le texte ; un mot unique doit y revenir au moins trois fois."""
    if not racines:
        return False
    presentes = sum(1 for r in racines if comptes.get(r, 0) > 0)
    if len(racines) == 1:
        return comptes.get(next(iter(racines)), 0) >= 3
    return presentes >= (len(racines) if len(racines) <= 3 else -(-3 * len(racines) // 4))


def _parle_de_son_theme(cle: str, comptes: Counter, themes: dict = _THEMES) -> bool:
    """La partie emploie le vocabulaire de son thème (au moins deux mots de la table) : elle traite bien de ce
    que dit la table, même si elle n'emploie pas les mots exacts du sous-critère."""
    return sum(1 for r in themes[cle] if comptes.get(r, 0) > 0) >= 2


def _racines_precises(nom: str) -> frozenset[str]:
    """Les mots du sous-critère qui désignent quelque chose ; les mots d'usage courant ne servent que s'il
    n'y en a pas d'autres... et alors le sous-critère reste général (ensemble du mémoire)."""
    return frozenset(r for r in _racines(nom) if r not in _COURANTES)


def est_general(nom: str) -> bool:
    """« Valeur technique », « Qualité de l'offre, jugée sur la base du mémoire » : noté sur tout le mémoire, aucune partie n'y répond seule. « Respect du
    nombre de pages » : sur sa longueur."""
    if _DES_PAGES.match(_sans_accents(nom)):
        return True
    dit = _APPUI.split(_sans_accents(nom), maxsplit=1)[0]
    mots, dits = _racines(dit), {s.principale for s in sujets(dit)}
    if mots & _DE_L_OFFRE and dits <= {"partie_b.qualite_ouvrages"}:
        mots, dits = mots - _racines("qualite"), set()
    return not dits and mots <= _DE_JUGEMENT


def _themes_du_memoire(contenu: Any) -> dict[str, frozenset[str]]:
    """La table de thèmes du modèle, complétée par les titres du plan suivi : une partie ajoutée ou renommée parle aussi de ce que dit
    son titre, la première d'un chapitre de l'acheteur, de ce que dit celui du chapitre. Dans l'ordre du document."""
    themes: dict[str, frozenset[str]] = {}
    ouverts: set[str] = set()
    for p in parties_suivies(contenu) or ():
        cle, chapitre = f"{p['partie']}.{p['sous_cle']}", chapitre_de(p)
        titres = [p["titre"]] if p["titre"] != _TITRES.get(cle) else []
        if chapitre and chapitre["id"] not in ouverts:
            ouverts.add(chapitre["id"])
            titres.append(chapitre["titre"])
        themes[cle] = _THEMES.get(cle, frozenset()) | _racines_precises(" ".join(titres))
    return themes | {cle: theme for cle, theme in _THEMES.items() if cle not in themes}


def _parties_des_chapitres(contenu: Any) -> dict[str, list[str]]:
    """Les parties de chaque chapitre du plan suivi, par identifiant de chapitre."""
    chapitres: dict[str, list[str]] = {}
    for p in parties_suivies(contenu) or ():
        if chapitre := chapitre_de(p):
            chapitres.setdefault(chapitre["id"], []).append(f"{p['partie']}.{p['sous_cle']}")
    return chapitres


def _parties_prevues(contenu: Any, comptes: dict[str, Counter]) -> dict[str, list[str]]:
    """Les parties que le plan suivi destinait à chaque sous-critère (`plan_range`), par identifiant : celles que quelques lignes au moins
    remplissent. Un calendrier en tableau répond à « Calendrier prévisionnel » sans en redire les mots."""
    prevues: dict[str, list[str]] = {}
    for p in parties_suivies(contenu) or ():
        cle, criteres = f"{p['partie']}.{p['sous_cle']}", p.get("criteres")
        if isinstance(criteres, list) and sum(comptes.get(cle, Counter()).values()) >= _ECRITE:
            for critere in filter(lambda c: isinstance(c, str), criteres):
                prevues.setdefault(critere, []).append(cle)
    return prevues


def _sections_du_sous_critere(racines: frozenset[str], comptes: dict[str, Counter],
                              themes: dict = _THEMES) -> list[str]:
    trouvees = []
    for cle in themes:   # ordre du document
        c = comptes.get(cle)
        if c is None:
            continue
        communs = racines & themes[cle]
        if communs and (any(c.get(r, 0) > 0 for r in communs) or _parle_de_son_theme(cle, c, themes)):
            trouvees.append(cle)
        elif not communs and _couvre_par_le_texte(racines, c):
            trouvees.append(cle)
    return trouvees


def theme_de(cle: str, titre: str) -> frozenset[str]:
    """Les mots d'une partie : ceux de son sujet dans le modèle, et ceux du titre qu'elle porte dans CE plan."""
    theme = _THEMES.get(cle, frozenset())
    return theme if titre == _TITRES.get(cle) else theme | _racines_precises(titre)


def id_du_critere(critere: str, nom: str) -> str:
    """L'identifiant d'un sous-critère noté : le chapitre du mémoire qui lui répond porte le même."""
    return "att_" + hashlib.sha1(f"note / {_plat(critere)} / {_plat(nom)}".encode(), usedforsecurity=False).hexdigest()[:10]


def _plat(texte: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", _sans_accents(texte)))


def _pesees(critere: Any) -> list[float] | None:
    """Les poids de tous ses sous-critères ; None s'il en manque un, ou le sien."""
    if not isinstance(critere, dict) or not isinstance(critere.get("poids"), (int, float)) or not isinstance(critere.get("sous_criteres"), list):
        return None
    poids = [s.get("poids") for s in critere["sous_criteres"] if isinstance(s, dict)]
    return poids if poids and all(isinstance(p, (int, float)) for p in poids) else None


def ramenes_a_la_note(criteres: Any) -> Any:
    """Les critères, chaque sous-critère avec ce qu'il pèse dans la note entière. « Valeur technique 35 % », dont « le planning 50 % » : 50 % de
    ces 35, et non de la note ; « technique 30 %, environnement 10 % », chacun en cinq notes sur 4 : six et deux pour cent. Un compte qui ne
    dépasse pas celui du critère reste tel quel : il peut manquer un sous-critère."""
    if not isinstance(criteres, list):
        return criteres
    comptes: dict[float, set[float]] = {}
    for c in criteres:
        if poids := _pesees(c):
            comptes.setdefault(round(sum(poids), 1), set()).add(c["poids"])

    def ramene(c: Any) -> Any:
        poids = _pesees(c)
        total = round(sum(poids), 1) if poids else 0
        if not total or abs(total - c["poids"]) <= 0.5 or total < c["poids"] and len(comptes[total]) < 2:
            return c
        return {**c, "sous_criteres": [{**s, "poids": _sans_zero(s["poids"] * c["poids"] / total)} if isinstance(s, dict) else s for s in c["sous_criteres"]]}

    return [ramene(c) for c in criteres]


def _sans_zero(nombre: float) -> float | int:
    arrondi = round(nombre, 1)
    return int(arrondi) if arrondi == int(arrondi) else arrondi


def _unites(criteres: Any) -> list[tuple[str, str, float | int | None]]:
    """(critère, nom, poids) des unités de notation hors prix : les sous-critères, ou le critère lui-même
    quand il n'en a pas."""
    unites = []
    if not isinstance(criteres, list):
        return unites
    for c in ramenes_a_la_note(criteres):
        if not isinstance(c, dict) or not isinstance(c.get("nom"), str) or _est_prix(c["nom"]):
            continue
        sous = c.get("sous_criteres")
        sous = [s for s in sous if isinstance(s, dict) and isinstance(s.get("nom"), str)] if isinstance(sous, list) else []
        if sous:
            for s in sous:
                if not _est_prix(s["nom"]):
                    unites.append((c["nom"], s["nom"], s.get("poids") if isinstance(s.get("poids"), (int, float)) else None))
        else:
            unites.append((c["nom"], c["nom"], c.get("poids") if isinstance(c.get("poids"), (int, float)) else None))
    return unites


def parts_non_dites(criteres: Any) -> dict[tuple[str, str], float]:
    """Ce que pèse un sous-critère dont le règlement ne dit que le critère : « Environnement (5 %) : chantier propre, déchets », la moitié de
    ces 5 chacun. Jamais affiché : le règlement ne l'écrit pas."""
    poids = {c["nom"]: c.get("poids") for c in criteres if isinstance(c, dict) and isinstance(c.get("nom"), str)} if isinstance(criteres, list) else {}
    siens: dict[str, list[tuple[str, float | int | None]]] = {}
    for critere, nom, sien in _unites(criteres):
        siens.setdefault(critere, []).append((nom, sien))
    parts = {}
    for critere, unites in siens.items():
        tus = [nom for nom, sien in unites if sien is None]
        reste = (poids[critere] if isinstance(poids[critere], (int, float)) else 0) - sum(sien for _nom, sien in unites if sien is not None)
        if tus and reste > 0:
            parts |= {(critere, nom): reste / len(tus) for nom in tus}
    return parts


def unites_precises(criteres: Any) -> list[tuple[str, str, float | int | None]]:
    """Celles auxquelles une partie du mémoire peut répondre."""
    return [u for u in _unites(criteres) if not est_general(u[1])]


def detailles(criteres: Any) -> bool:
    """Les unités précises font l'essentiel de la note hors prix : elles suffisent à choisir les parties du mémoire. Pas devant « Valeur
    technique 40 %, délai 10 % », où tout le mémoire compte."""
    unites = _unites(criteres)
    generales = [poids for _critere, nom, poids in unites if est_general(nom)]
    if all(poids is not None for _critere, _nom, poids in unites):
        return 3 * sum(generales) <= sum(poids for _critere, _nom, poids in unites)
    return not generales


def _racines_de_tete(nom: str) -> frozenset[str]:
    return _racines_precises(re.split(r"[:(]", nom, maxsplit=1)[0])


def _chapitre_du_critere(nom: str, titres: dict[str, frozenset[str]]) -> str | None:
    """Le chapitre dont le titre redit le sous-critère : au moins deux mots précis, et les deux tiers de ce qu'il annonce avant « : » ou
    « ( ». Le détail qui suit peut courir sur plusieurs chapitres (« déchets, provenance des matériaux, nuisances »), ou dire lequel de
    ceux qu'il annonce (« Sécurité : coordination avec le CSPS », chapitres « Sécurité : prévention » et « Sécurité : CSPS »)."""
    racines = _racines_de_tete(nom)
    precis = [chapitre for chapitre, mots in titres.items() if racines < mots <= _racines_precises(nom)]
    if racines and len(precis) == 1:
        return precis[0]
    communs = {chapitre: len(racines & mots) for chapitre, mots in titres.items()}
    proche = max(communs, key=communs.__getitem__, default=None)
    return proche if proche and communs[proche] >= 2 and 3 * communs[proche] >= 2 * len(racines) else None


def _cadre_du_critere(nom: str, documents: Iterable[str]) -> str | None:
    """Des cadres que l'acheteur donne à remplir, celui que ce critère note en entier : son nom de fichier en a le sigle (« Valeur
    environnementale (PAE) », « 26-032 PAE.odt »), ou en redit les mots ; ou il est le seul à en porter un (« Performance environnementale de
    l'offre », « CADRE DE MEMOIRE ENVIRONNEMENTAL.docx »)."""
    noms = {document: _plat(PurePath(document).stem) for document in documents}
    sigles = {s.lower() for s in _SIGLE.findall(nom)}
    portes = [document for document, plat in noms.items() if sigles & set(re.findall(r"[a-z]+", plat))]
    if len(portes) == 1:
        return portes[0]
    mots = {document: _racines_precises(plat) for document, plat in noms.items()}
    porteurs = [document for document, siens in mots.items() if siens & _racines_de_tete(nom)]
    return _chapitre_du_critere(nom, mots) or (porteurs[0] if len(porteurs) == 1 else None)


def qui_servent(gardees: list[dict], attendues: Iterable[dict] = ()) -> Callable[[str, str, frozenset[str]], list[str]]:
    """Pour un sous-critère, les parties gardées qui lui répondent : celles du chapitre qui porte son nom, ou dont le titre le redit (un
    cadre de l'acheteur découpé comme sa grille de notation) ; à défaut toutes celles du cadre qu'il note, quand l'acheteur en donne
    plusieurs ; à défaut la partie dont la rubrique demandée le redit ; à défaut celles qui traitent son sujet, d'abord dans le chapitre qui
    porte le nom du critère, ou le chapitre dont la demande l'écrit, si aucune n'y est (« Dispositions environnementales : optimisation du
    transport des matériaux, tri des déchets ») ; à défaut celles qui emploient ses mots, ou la première du chapitre dont le titre les emploie. Une partie sur
    le même sujet vu autrement (« Matériel » de l'entreprise, « Matériels dédiés ») ne compte que si l'autre n'est pas là.
    ``attendues`` : ce que le dossier demande (`parties_annoncees`), dont les chapitres des cadres et leur document."""
    cles = {p["cle"] for p in gardees}
    themes = {p["cle"]: theme_de(p["cle"], p["titre"]) for p in gardees}
    titres = {p["cle"]: {s.principale for s in sujets(p["titre"])} for p in gardees if p["titre"] != _TITRES.get(p["cle"])}
    chapitres: dict[str, list[str]] = {}
    tetes: dict[str, tuple[str, frozenset[str]]] = {}
    for p in gardees:
        if chapitre := p.get("chapitre"):
            chapitres.setdefault(chapitre["id"], []).append(p["cle"])
            tetes.setdefault(chapitre["id"], (p["cle"], _racines_precises(chapitre["titre"])))
    nommes = {_plat(p["chapitre"]["titre"]): p["chapitre"]["id"] for p in gardees if p.get("chapitre")}
    cadres: dict[str, list[str]] = {}
    libelles: dict[str, str] = {}
    detaillees: dict[str, frozenset[str]] = {}
    for a in attendues:
        if a["id"] in chapitres and a.get("details"):
            detaillees[a["id"]] = _racines_precises(f"{a['libelle']} {a['details']}")
        libelles |= {s["id"]: s["libelle"] for s in a.get("sous", ())}
        if a["source"].get("type") == "cadre" and a["id"] in chapitres:
            cadres.setdefault(a["source"]["document"], []).extend(chapitres[a["id"]])
    rubriques = {p["cle"]: _racines_precises(libelles.get(p["attendue"], p["titre"])) for p in gardees if p.get("attendue")}

    def servent(critere: str, nom: str, racines: frozenset[str]) -> list[str]:
        if siennes := chapitres.get(id_du_critere(critere, nom)):
            return siennes
        if meme := nommes.get(_plat(nom)):                      # « Entretien » : un seul mot, mais c'est le titre du chapitre
            return chapitres[meme]
        if redit := _chapitre_du_critere(nom, {chapitre: mots for chapitre, (_cle, mots) in tetes.items()}):
            return chapitres[redit]
        if len(cadres) > 1 and (note := _cadre_du_critere(nom, cadres)):
            return cadres[note]
        if sienne := _chapitre_du_critere(nom, rubriques):
            return [sienne]
        voulues: set[str] = set()
        for s in sujets(nom):
            directes = cles & {s.principale, *s.gardees} | {cle for cle, dits in titres.items() if s.principale in dits}
            voulues |= directes or cles & set(s.jumelles)
        ecrits = [chapitre for chapitre, mots in detaillees.items() if len(racines) > 1 and racines <= mots]
        if len(ecrits) == 1 and voulues.isdisjoint(chapitres[ecrits[0]]):
            voulues = {tetes[ecrits[0]][0]}
        du_critere = voulues & set(chapitres.get(nommes.get(_plat(critere), ""), ()))
        return ([cle for cle in themes if cle in (du_critere or voulues)] or [cle for cle, theme in themes.items() if racines & theme]
                or [cle for cle, mots in tetes.values() if racines & mots])
    return servent


def rattacher(contenu: Any, criteres_jugement: Any) -> dict:
    """Pour chaque sous-critère hors prix : les sous-sections du mémoire qui le traitent.

    Retourne ``{"sous_criteres": [{critere, nom, poids, sections: ["partie_b.dechets", …], traite}],
    "a_couvrir": [{critere, nom, poids}]}``. Un sous-critère général (aucun mot précis) n'est pas listé. Un mémoire écrit sur un plan garde
    les rattachements montrés avec ce plan, tant que la partie est écrite (et, s'il est d'avant leur rangement, parle bien du sujet)."""
    comptes = _comptes_par_section(contenu)
    themes = _themes_du_memoire(contenu)
    du_chapitre = _parties_des_chapitres(contenu)
    du_plan = _parties_prevues(contenu, comptes)
    prevues = qui_servent([{"cle": f"{p['partie']}.{p['sous_cle']}", "titre": p["titre"], "chapitre": chapitre_de(p)}
                           for p in parties_suivies(contenu) or ()])
    resultat, a_couvrir = [], []
    for critere, nom, poids in unites_precises(criteres_jugement):
        # le chapitre qui répond à ce sous-critère ; à défaut les parties que le plan lui destinait ; à défaut celles qui ont ses mots,
        # ou son sujet s'il n'a que des mots courants
        identifiant = id_du_critere(critere, nom)
        siennes = du_chapitre.get(identifiant) or du_plan.get(identifiant)
        racines = _racines_precises(nom)
        if not siennes:
            siennes = [cle for cle in prevues(critere, nom, racines) if (c := comptes.get(cle))
                       and (any(r in c for r in racines) or _parle_de_son_theme(cle, c, themes))]
        if not siennes and not racines:
            siennes = [cle for s in sujets(nom) for cle in (*s.gardees, *s.jumelles)]
        sections = [cle for cle in themes if cle in siennes and cle in comptes] or _sections_du_sous_critere(racines, comptes, themes)
        resultat.append({"critere": critere, "nom": nom, "poids": poids, "sections": sections,
                         "traite": bool(sections)})
        if not sections:
            a_couvrir.append({"critere": critere, "nom": nom, "poids": poids})
    return {"sous_criteres": resultat, "a_couvrir": a_couvrir}
