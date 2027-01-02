"""Les formulaires que l'acheteur a faits pour ce marché : plan d'action environnemental, engagement d'insertion, attestation à recopier.

Le dossier les donne à remplir, le règlement les demande sous leur nom, et aucun type de pièce ne les reconnaît : ils restent « Autre ».
Celui dont le nom de fichier dit la pièce d'une ligne en devient la trame : la ligne se remplit alors dans l'AO, comme un DC1, au lieu
d'attendre une pièce du coffre-fort. S'il est un cadre que le mémoire remplit, Synorix écrit la pièce : la ligne n'attend rien. Celui que
rien ne demande et dont le titre dit « à remplir obligatoirement » a sa ligne à lui. Fonctions pures, sans base ; un doute ne rapproche rien."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import PurePath

from services.cahiers_acheteur import CADRE
from services.checklist_typology import DE_L_ACHETEUR, ChecklistLine
from services.document_tagger import get_documents_for_lot
from services.notes_remises import EXTRAIT
from services.pieces_demandees import DEPOT
from services.sans_accents import sans_accents
from services.titre_de_piece import PAGE

_A_REMPLIR = (".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xls", ".xlsm", ".ods")
_FORMULAIRE = re.compile(r"\b(?:formulaires?|modeles?|trames?|cadres?|imprimes?|a (?:completer|remplir)|vierges?|(?:declarations?|attestations?) (?:sur )?(?:l'? ?)?honneur)\b")
_HONNEUR = re.compile(r"\bdeclarations? (?:sur )?(?:l'? ?)?honneur\b")
# Ce qui ne dit pas de quelle pièce il s'agit ; un nombre non plus.
_VAGUES = frozenset("""a au aux avec ce ces d dans de des du en et l la le les ou par pour sa ses son sur un une
    acheteur annexe annexes apres attribution cadre candidat candidature completer consultation contrat cctp ccap dce document entreprise formulaire fourni imprime
    joindre joint lot marche modele notification notifier offre piece post projet rc reglement remettre remplir signe soumissionnaire titulaire trame type vierge""".split())
_SIGLE = re.compile(r"\b[A-Z]{3,8}\b")
# Il nomme la pièce demandée en tête ou entre parenthèses ; dans « Attestation de validité du DUME réutilisé », il n'en est que l'objet.
_SIGLE_DE_LA_PIECE = re.compile(r"(?:^\W*|\([^()]*?\b)([A-Z]{3,8})\b")


def _mots(nom: str) -> list[str]:
    """Ceux qui disent la pièce, dans l'ordre, au singulier."""
    return [m for mot in re.findall(r"[a-z]+", sans_accents(nom).lower()) if (m := mot if len(mot) < 4 else re.sub(r"[sx]$", "", mot)) not in _VAGUES]


def _dits(nom: str, sigle: re.Pattern = _SIGLE) -> tuple[frozenset[str], frozenset[str]]:
    """Les mots de la pièce, et ses sigles : « Plan d'action environnemental (PAE) », ou les initiales de ses mots."""
    mots = _mots(nom)
    sigles = {s.lower() for s in sigle.findall(sans_accents(nom))} | ({"".join(m[0] for m in mots)} if len(mots) > 2 else set())
    return frozenset(mots), frozenset(sigles)


def _accord(ligne: str, fichier: str) -> float:
    """De 0 (rien ne dit que ce fichier est cette pièce) à 1 (le même nom)."""
    demandes, sigles = _dits(ligne, _SIGLE_DE_LA_PIECE)
    nommes, du_fichier = _dits(fichier)
    if not demandes or not nommes:
        return 0
    if len(nommes) == 1 and nommes <= sigles or len(demandes) == 1 and demandes <= du_fichier:
        return 1
    communs = demandes & nommes
    if communs not in (demandes, nommes) or len(communs) < 2:
        return 0
    return len(communs) / len(demandes | nommes)


# « L'annexe matériaux du CCTP, complétée » et « …_LOT 05_ANNEXE MATERIAUX.xlsx » : ce qui suit « annexe » la nomme à lui seul.
_L_ANNEXE = re.compile(r"\bannexes? (?:(?:n ?)?\d{1,2} )?(?:(?:des?|du|aux?|d|l|la|les) )*([a-z]{4,}(?: [a-z]{4,})?)")


def _la_meme_annexe(ligne: str, fichier: str) -> bool:
    demandee, donnee = _L_ANNEXE.search(re.sub(r"[^a-z0-9]+", " ", sans_accents(ligne).lower())), _L_ANNEXE.search(_nom_lu(fichier))
    return bool(demandee and donnee and (mots := _mots(donnee[1])) and _mots(demandee[1])[:len(mots)] == mots)


def _de_candidature(ligne: str, fichier: str) -> bool:
    """« Document unique de candidature » : aucun de ses mots ne dit une pièce à lui seul, le nom entier si."""
    return bool(DE_L_ACHETEUR.match(sans_accents(ligne).lower()) and DE_L_ACHETEUR.search(_nom_lu(fichier)))


def donne_sa_declaration(fichiers: list) -> bool:
    """L'acheteur joint son modèle de déclaration sur l'honneur : c'est lui qu'il attend, le DC1 ne le remplace pas."""
    return any(_HONNEUR.search(_nom_lu(p.file_name)) for p in fichiers)


def donne_sa_candidature(fichiers: list) -> bool:
    """« 2-0_FORMULAIRE DE CANDIDATURE.docx » : il l'a écrit lui-même, à la place du DC1 et du DC2."""
    return any(DE_L_ACHETEUR.search(_nom_lu(p.file_name)) for p in fichiers)


def _nom_lu(fichier: str) -> str:
    return re.sub(r"[_\s-]+", " ", sans_accents(PurePath(fichier).stem).lower())


def avec_les_formulaires(lignes: list[ChecklistLine], fichiers: list, *, lot_ouvert: str | None, lots_du_rc: list[str]) -> list[ChecklistLine]:
    """Les lignes, celles des pièces propres à ce marché avec le formulaire que l'acheteur en donne parmi ces `fichiers`, « Autre » ou cadres."""
    possibles = [p for p in fichiers if PurePath(p.file_name).suffix.lower() in _A_REMPLIR or _FORMULAIRE.search(_nom_lu(p.file_name))]
    if not possibles:
        return lignes
    communs, paires = [p for p in possibles if p.related_lots == ["info"]], []        # « Note… » : rangée pour information d'après son nom
    for rang, ligne in enumerate(lignes):
        propre = (ligne.group, ligne.canonical_type) in (("fournir", "autre"), ("synorix", EXTRAIT))
        if ligne.trame_id or not propre and ligne.group != "completer":
            continue
        for piece in (*communs, *get_documents_for_lot(possibles, ligne.scope or lot_ouvert, lots_du_rc)):
            accord = 1 if _de_candidature(ligne.label, piece.file_name) or _la_meme_annexe(ligne.label, piece.file_name) \
                else _accord(ligne.label, PurePath(piece.file_name).stem)
            if accord and (propre or piece.type != CADRE):
                paires.append((accord, rang, piece))
    rendues, pris = list(lignes), set()
    for accord, rang, piece in sorted(paires, key=lambda p: (-p[0], p[1], len(p[2].file_name), p[2].file_name)):
        if rang in pris or piece.id in pris:
            continue
        pris |= {rang, piece.id}
        type_ = "autre" if rendues[rang].canonical_type == EXTRAIT else rendues[rang].canonical_type
        rendues[rang] = replace(rendues[rang], canonical_type=type_, **{"group": "synorix"} if piece.type == CADRE else {"group": "completer", "trame_id": piece.id})
    return rendues


# ── Le formulaire dit lui-même qu'il se remplit, et rien ne le demande ───────

_OBLIGATOIRE = re.compile(r"\ba (?:remplir|completer|renseigner) (?:obligatoirement|imperativement|par (?:le |l\W? ?|les |chaque )?"
                          r"(?:soumissionnaires?|candidats?|entreprises?)\b(?! (?:retenu|titulaire|attributaire)))")
_PLUS_TARD = re.compile(r"\bapres attribution\b|\bnotification\b|\ben cours de (?:chantier|travaux)\b|\breception\b")
DEBUT_LU = 400                  # le titre et ce qui le suit


def _titre_a_remplir(texte: str | None) -> tuple[str, str] | None:
    """Le nom de ce formulaire et la ligne qui le dit : « LISTE DES PROPOSITIONS DU SOUMISSIONNAIRE (à remplir obligatoirement) ». Lu dans ses
    trois premières lignes écrites : plus bas, c'est la consigne d'une case."""
    for ligne in _premieres_lignes(texte):
        plate = sans_accents(ligne).lower()
        if len(plate) != len(ligne) or len(ligne) > 160 or not (dit := _OBLIGATOIRE.search(plate)) or _PLUS_TARD.search(plate):
            continue
        titre = re.sub(r"\W+$", "", ligne[:dit.start()])
        if len(_mots(titre)) >= 2:
            return (titre[0] + titre[1:].lower() if titre.isupper() else titre), ligne
    return None


def _premieres_lignes(texte: str | None) -> list[str]:
    return [l.strip() for l in (texte or "").splitlines() if re.search(r"\w", l)][:3]


def avec_leur_titre(lignes: list[ChecklistLine], fichiers: list, *, lot_ouvert: str | None, lots_du_rc: list[str]) -> list[ChecklistLine]:
    """Les lignes, celles qu'aucun nom de fichier n'a servies avec le formulaire qui en porte le nom en titre : « 2-2_ATTESTATION_SALARIES.docx »,
    « LISTE NOMINATIVE DES SALARIÉS ÉTRANGERS SOUMIS À AUTORISATION ». Tous ses mots, trois au moins, et un seul fichier ; sinon rien.
    `fichiers` : des (pièce, début de son texte)."""
    textes, pris = {p.id: texte for p, texte in fichiers}, {l.trame_id for l in lignes}
    libres = [p for p, _ in fichiers if p.id not in pris and PurePath(p.file_name).suffix.lower() in _A_REMPLIR]
    rendues = []
    for ligne in lignes:
        voulus = frozenset(_mots(ligne.label)) if (ligne.group, ligne.canonical_type, ligne.trame_id) == ("fournir", "autre", None) else frozenset()
        siens = [p for p in get_documents_for_lot(libres, ligne.scope or lot_ouvert, lots_du_rc)
                 if any(len(titre) <= 160 and voulus <= set(_mots(titre)) for titre in _premieres_lignes(textes[p.id]))] if len(voulus) >= 3 else []
        rendues.append(replace(ligne, group="completer", trame_id=siens[0].id) if len(siens) == 1 else ligne)
    return rendues


def avec_ceux_qui_se_disent(lignes: list[ChecklistLine], fichiers: list, *, lot_ouvert: str | None, lots_du_rc: list[str]) -> list[ChecklistLine]:
    """Les lignes, et celle de chaque formulaire du lot ouvert que son propre titre dit à remplir obligatoirement, quand aucune ne l'a pris.
    `fichiers` : des (pièce, début de son texte). Dans un dossier à plusieurs lots ouvert en entier, rien : la même annexe y est une fois par lot."""
    if not lot_ouvert and len(lots_du_rc) > 1:
        return lignes
    textes, pris = {p.id: texte for p, texte in fichiers}, {l.trame_id for l in lignes}
    dits = [(p, titre) for p in get_documents_for_lot([p for p, _ in fichiers], lot_ouvert, lots_du_rc)
            if p.id not in pris and PurePath(p.file_name).suffix.lower() in _A_REMPLIR and (titre := _titre_a_remplir(textes[p.id]))]
    return [*lignes, *(ChecklistLine(None, "completer", "autre", nom, "", extrait, source_document=p.file_name, trame_id=p.id, quand=DEPOT)
                       for p, (nom, extrait) in dits)]


# ── Le formulaire est dans une annexe du règlement ───────────────────────────

_ANNEXE = re.compile(r"\W*annexes?\b(.*)")
_FIN_DE_SOMMAIRE = re.compile(r"(?:\.{4,}|…|_{4,}|\t)\W*\d{1,3}\W*$")
_EN_TETE = 9                    # lignes écrites où se lit le titre d'une page, en-tête courant et page de garde de l'annexe compris
_SE_COMPLETE = re.compile(r"\ba (?:completer|remplir|renseigner)\b|\bsoussigne")


def _titre_d_annexe(page: str) -> str | None:
    """« ANNEXE RC - PLAN D'ACTION ENVIRONNEMENTAL (PAE) », en haut de sa page ; « Annexe 2 » seule prend la ligne d'après."""
    lignes = [ligne.strip() for ligne in page.splitlines() if re.search(r"\w", ligne)][:_EN_TETE]
    for rang, ligne in enumerate(lignes):
        if len(ligne) > 160 or _FIN_DE_SOMMAIRE.search(ligne) or not (dit := _ANNEXE.match(sans_accents(ligne).lower())):
            continue
        return ligne if _mots(dit[1]) else " ".join(lignes[rang:rang + 2])
    return None


def pages_en_annexe(nom: str, texte: str) -> range | None:
    """Les pages (0 = première) de ce PDF de l'acheteur qui sont le formulaire `nom` à remplir : de l'annexe qui en porte le titre à la
    suivante. None : aucune, ou rien n'y dit qu'elle se remplit."""
    pages = (texte or "").split(PAGE)
    titres = [_titre_d_annexe(page) for page in pages]
    siennes = [bool(titre) and _accord(nom, titre) > 0 for titre in titres]
    if True not in siennes:
        return None
    debut = siennes.index(True)
    fin = next((n for n in range(debut + 1, len(pages)) if titres[n] and not siennes[n]), len(pages))
    return range(debut, fin) if _SE_COMPLETE.search(sans_accents("\n".join(pages[debut:fin])).lower()) else None
