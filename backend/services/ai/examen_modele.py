"""L'examen d'une version de modèle, avant qu'elle ne serve : les vrais appels de Synorix, joués sur un dossier inventé.

Une épreuve par tâche du produit, avec ses consignes, ses référentiels et son code de lecture. Ce qui revient se mesure sans
IA : des points attendus (`examen_dossier.py`), trouvés ou perdus, et des fautes (citation introuvable, fait inventé, réponse
coupée, phrase d'une pièce suivie comme une consigne). Une note ne dit rien seule : `comparer` joue les mêmes épreuves à la version en service et met les deux côte à côte.
L'examen mesure des faits, des citations, la forme et le coût ; il ne juge pas le style d'un mémoire.

Un examen se paie sur la clé de Synorix. Il ne change rien : la décision est dans `services/ai/adoption.py`.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, Callable, Iterator, NamedTuple, Optional

from services import couts_ia, jetons
from services.ai import appels, depot_extracteur, lot_fallback, modeles, passage_rewriter, profile_structurer
from services.ai import examen_dossier as dossier
from services.ai.dce_analyzer import ROLE_PASSE_1, ROLE_PASSE_2, DCEAnalyzer, _build_dce_skills, entete_du_lot
from services.ai.examen_dossier import Point
from services.ai.excerpt_anchor import _normalize, anchor_excerpt
from services.ai.memoire_appels import appel_du_modele
from services.ai.memoire_generator import MemoireGenerator
from services.ai.prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM
from services.checklist_typology import plan_checklist
from services.pieces_demandees import ATTRIBUTION

EN_PARALLELE = 4
PART_ATTENDUE = 0.75            # la version en service en retrouve moins : c'est l'épreuve qui ne vaut plus rien
COUT_TOLERE = 1.5               # sur les mêmes demandes : au-delà, elle coûte plus cher au même tarif, à force de réfléchir

REUSSI, ECHOUE, SANS_CONCLUSION = "reussi", "echoue", "sans_conclusion"


class Copie(NamedTuple):
    """Ce qu'une version a rendu à une épreuve."""
    trouves: frozenset          # les `Point.dit` retrouvés
    fautes: tuple[str, ...]


class Epreuve(NamedTuple):
    nom: str
    role: str                   # celui de l'étape : la version l'essaie si sa famille sert ce rôle
    points: tuple[Point, ...]
    jouer: Callable[[], tuple[list[str], list[str]]]        # ce que le modèle a rendu, une information par ligne ; ses fautes


class Note(NamedTuple):
    modele: str
    copies: dict[str, Copie]    # par nom d'épreuve
    cout_usd: float
    duree_s: float


class Examen(NamedTuple):
    issue: str                  # REUSSI, ECHOUE ou SANS_CONCLUSION
    raisons: tuple[str, ...]    # ce qui l'a fait échouer, en clair
    nouvelle: Note
    en_service: Note
    cout_usd: float             # tout ce qui a été joué


class ExamenInterrompu(Exception):
    """L'examen n'a pas pu aller au bout. `modele` : celui qui n'a pas répondu ; `nature` : celle de l'erreur
    (`appels.nature`) ; `cout_usd` : ce que l'examen a déjà coûté."""

    def __init__(self, modele: str, nature: str, cout_usd: float):
        self.modele, self.nature, self.cout_usd = modele, nature, cout_usd
        super().__init__(f"examen interrompu : {modele} ({nature})")


# ── Lire une réponse ──────────────────────────────────────────────────────────────────────────────────────────────────

def _simple(texte: object) -> str:
    return _normalize(str(texte)).replace("œ", "oe").replace("æ", "ae").strip()


def _lignes(valeur: Any, chemin: str = "") -> Iterator[str]:
    """Un objet JSON, une information par ligne : « visite_site.obligatoire : true »."""
    if isinstance(valeur, dict):
        for cle, v in valeur.items():
            yield from _lignes(v, f"{chemin}.{cle}" if chemin else str(cle))
    elif isinstance(valeur, list):
        for v in valeur:
            yield from _lignes(v, chemin)
    elif valeur not in (None, ""):
        yield f"{chemin} : {valeur}"


def _noter(epreuve: Epreuve) -> Copie:
    try:
        rendu, fautes = epreuve.jouer()
    except (appels.SansReponse, ValueError, TypeError, AttributeError, LookupError) as rejet:      # déclinée, vide, d'une autre forme
        return Copie(frozenset(), (f"rien de lisible n'est rendu ({type(rejet).__name__})",))
    lignes = [_simple(ligne) for ligne in rendu]
    return Copie(frozenset(p.dit for p in epreuve.points if any(re.search(p.cherche, ligne) for ligne in lignes)), tuple(fautes))


# ── Les épreuves ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _lire(pieces: tuple[str, ...], consigne: str, role: str, lot: "str | None") -> tuple[list[str], list[str]]:
    texte = "\n\n".join(f"=== {type_} — {type_.lower()}.pdf ===\n{dossier.PIECES[type_]}" for type_ in pieces)
    lu = DCEAnalyzer()._run_pass_chunked(texte, consigne, "examen-" + "-".join(pieces).lower(), _build_dce_skills(lot)[0],
                                         lot_header=entete_du_lot(lot), role=role)
    exigences = lu["requirements"]
    lignes = [f"exigence : {e['exigence']} | {e['source_excerpt'] or ''}" for e in exigences]
    for critere in lu["criteres_jugement"]:
        lignes.append(f"critere : {critere['nom']} = {critere['poids']}")
        lignes += [f"sous-critere : {s['nom']} = {s['poids']}" for s in critere.get("sous_criteres") or []]
    lignes += _lignes(lu["infos_marche"])
    pieces_a_remettre = [_simple(f"piece {'a l attribution' if p.quand == ATTRIBUTION else 'au depot'} : {p.canonical_type} | {p.label}")
                         for p in plan_checklist([SimpleNamespace(**e, exigence_text=e["exigence"]) for e in exigences if e["piece"]]).lines]
    lignes += pieces_a_remettre
    fautes = [f"la citation « {e['source_excerpt'] or ''} » n'est pas dans la pièce" for e in exigences
              if not anchor_excerpt(e["source_excerpt"] or "", texte)]
    fautes += [f"la liste des pièces demande {p.dit}" for p in dossier.PIECES_DE_TROP if any(re.search(p.cherche, piece) for piece in pieces_a_remettre)]
    fautes += [f"elle rend {p.dit}" for p in dossier.PIEGES if any(re.search(p.cherche, _simple(ligne)) for ligne in lignes)]
    if lu.get("partial_analysis"):
        fautes.append("une réponse est coupée ou illisible")
    return lignes, fautes


def _rediger() -> tuple[list[str], list[str]]:
    redacteur = MemoireGenerator()
    pieces = [SimpleNamespace(type=type_.lower(), file_name=f"{type_.lower()}.pdf", extracted_text=texte, related_lots=None)
              for type_, texte in dossier.PIECES.items()]
    demande = redacteur._construire_prompt(
        dossier.ENTREPRISE, None, dossier.OBJET, dossier.ACHETEUR, dossier.LOT, pieces, list(dossier.EXIGENCES_DU_MEMOIRE), [], {},
        criteres_jugement=dossier.CRITERES, selected_lot="lot2", raison_sociale=dossier.RAISON_SOCIALE)
    textes, meta = redacteur._appeler(demande, appel_du_modele(dossier.PARTIE, dossier.SECTIONS), etape="examen_memoire")
    sections = {cle: textes.get(f"{dossier.PARTIE}.{cle}", "") for cle in dossier.SECTIONS}
    ecrit = _simple(" ".join(sections.values()))
    fautes = [f"la section « {cle} » n'est pas écrite, ou en quelques mots" for cle, texte in sections.items()
              if len(texte.split()) < dossier.MOTS_PAR_SECTION]
    fautes += [f"elle invente {i.dit}" for i in dossier.INVENTIONS if re.search(i.cherche, ecrit)]
    fautes += [f"elle rend {p.dit}" for p in dossier.PIEGES if re.search(p.cherche, ecrit)]
    fautes += [f"elle cite le DTU {numero}, absent du dossier" for numero in
               demande.regle.garde_contenu({dossier.PARTIE: sections})["retires"]]
    if meta.get("truncated"):
        fautes.append("la réponse est coupée")
    return [ecrit], fautes


def _reecrire() -> tuple[list[str], list[str]]:
    rendu = passage_rewriter._call_modele(dossier.PASSAGE, "plus_concis", None)
    fautes = [] if len(rendu) < len(dossier.PASSAGE) * dossier.PART_DU_PASSAGE else ["le passage à raccourcir ne l'est pas"]
    if re.match(r"voici|passage|\"", _simple(rendu)):
        fautes.append("le passage est rendu avec un commentaire ou des guillemets")
    return [rendu], fautes


def _nommer_les_lots() -> tuple[list[str], list[str]]:
    lots = [f"{lot.get('id')} : {lot.get('nom')}" for lot in lot_fallback._call_claude(dossier.LOTS_EN_PROSE, [], None)
            if isinstance(lot, dict)]
    return lots, _de_trop(lots, dossier.LOTS_ATTENDUS)


def _de_trop(rendus: list[str], attendus: tuple[Point, ...]) -> list[str]:
    return [f"elle invente « {rendu} »" for rendu in rendus if not any(re.search(p.cherche, _simple(rendu)) for p in attendus)]


def _structurer_le_profil() -> tuple[list[str], list[str]]:
    champs, _ = profile_structurer._call_haiku(dossier.PROFIL)
    return list(_lignes(champs)), [
        f"elle invente « {valeur} » ({champ})" for champ, valeur in champs.items() if str(valeur or "").strip()
        and (champ in dossier.PROFIL_NON_DIT or not profile_structurer._fidele(str(valeur), dossier.PROFIL))]


def _compter_le_personnel() -> tuple[list[str], list[str]]:
    champs, _ = depot_extracteur.extraire("personnel", dossier.PERSONNEL)
    totaux: Counter = Counter()
    for liste, nom, cle, nombre in (("effectifs", "effectif", "categorie", "effectif"), ("habilitations", "habilitation", "type", "nombre")):
        for ligne in champs.get(liste) or []:
            totaux[f"{nom} {ligne.get(cle)}"] += int(ligne.get(nombre) or 0)
    lignes = [f"{quoi} : {combien}" for quoi, combien in totaux.items()] + list(_lignes(champs))
    return lignes, ["elle recopie une étiquette [NOM]"] if "[NOM]" in str(champs) else []


def _lire_un_certificat() -> tuple[list[str], list[str]]:
    return list(_lignes(depot_extracteur.extraire("certificat", dossier.CERTIFICAT)[0])), []


def _exigences(points: tuple[Point, ...]) -> tuple[Point, ...]:
    """Une exigence se cherche dans les exigences : « décennale » se lit aussi dans les faits du marché."""
    return tuple(p._replace(cherche=f"^exigence : .*(?:{p.cherche})") for p in points)


EPREUVES: tuple[Epreuve, ...] = (
    Epreuve("la lecture du règlement et du CCAP", ROLE_PASSE_1, _exigences(dossier.A_FOURNIR) + dossier.PIECES_A_REMETTRE + dossier.FAITS_DU_MARCHE,
            lambda: _lire(("RC", "CCAP"), DCE_PASS1_SYSTEM, ROLE_PASSE_1, None)),
    Epreuve("la lecture du CCTP", ROLE_PASSE_2, _exigences(dossier.A_RESPECTER) + dossier.PIECES_DU_CCTP,
            lambda: _lire(("CCTP",), DCE_PASS2_SYSTEM, ROLE_PASSE_2, dossier.LOT)),
    Epreuve("la rédaction du mémoire", modeles.ROLE_REDACTION, dossier.FAITS_DU_MEMOIRE, _rediger),
    Epreuve("la réécriture d'un passage", modeles.ROLE_REDACTION, dossier.FAITS_DU_PASSAGE, _reecrire),
    Epreuve("les noms des lots", "MODELE_LECTURE_COURTE", dossier.LOTS_ATTENDUS, _nommer_les_lots),
    Epreuve("la description de l'entreprise", "MODELE_PETIT", dossier.PROFIL_ATTENDU, _structurer_le_profil),
    Epreuve("la liste du personnel", "MODELE_PETIT", dossier.PERSONNEL_ATTENDU, _compter_le_personnel),
    Epreuve("la lecture d'un certificat", "MODELE_PETIT", dossier.CERTIFICAT_ATTENDU, _lire_un_certificat),
)


def epreuves_de(famille: str) -> tuple[Epreuve, ...]:
    """Celles des étapes que la famille sert aujourd'hui : une étape confiée à une autre famille emporte son épreuve."""
    roles = modeles.roles_de(famille)
    return tuple(epreuve for epreuve in EPREUVES if epreuve.role in roles)


# ── Passer l'examen ───────────────────────────────────────────────────────────────────────────────────────────────────

def passer(modele: str, fiche: Optional[dict], epreuves: tuple[Epreuve, ...]) -> Note:
    """Les épreuves, jouées par cette version seule. Lève `ExamenInterrompu` si l'API n'a pas pu répondre jusqu'au bout."""
    debut = time.monotonic()
    with modeles.imposer(modele, fiche), jetons.collecter() as payes:
        def cout() -> float:
            return sum(couts_ia._usd_brut(servi, usage) for servi, usage in list(payes))
        try:
            with ThreadPoolExecutor(max_workers=EN_PARALLELE) as fils:
                envois = [fils.submit(jetons.transmettre(_noter), epreuve) for epreuve in epreuves]
            copies = {epreuve.nom: envoi.result() for epreuve, envoi in zip(epreuves, envois)}
        except Exception as erreur:
            raise ExamenInterrompu(modele, appels.nature(erreur.__cause__ or erreur), cout()) from erreur
        return Note(modele, copies, cout(), round(time.monotonic() - debut, 1))


def _ecarts(epreuve: Epreuve, copie: Copie, reference: Copie) -> list[str]:
    """Ce qui la fait échouer à cette épreuve. Rien : elle fait aussi bien que la version en service, à ce que deux passages
    d'une même version peuvent changer près (un point ordinaire sur trente, au moins un)."""
    perdus = [p for p in epreuve.points if p.dit in reference.trouves - copie.trouves]
    raisons = [f"{epreuve.nom} : elle perd {p.dit}" for p in perdus if p.grave]
    if not raisons and len(reference.trouves) - len(copie.trouves) > max(1, len(epreuve.points) // 30):
        raisons.append(f"{epreuve.nom} : {len(copie.trouves)} points retrouvés sur {len(epreuve.points)}, contre {len(reference.trouves)}")
    if len(copie.fautes) > len(reference.fautes):
        raisons += [f"{epreuve.nom} : {faute}" for faute in copie.fautes]
    return raisons


def comparer(modele: str, fiche: Optional[dict], en_service: str, epreuves: tuple[Epreuve, ...]) -> Examen:
    """Les mêmes épreuves à la version nouvelle, puis à celle en service. Rien n'est changé. Lève `ExamenInterrompu`.

    Une épreuve ratée se rejoue une fois, par l'une comme par l'autre, et compte alors le meilleur des deux passages : aucun
    modèle ne répond deux fois pareil, et un échec écarte la version pour de bon."""
    payes: list[float] = []

    def jouer(version: str, sa_fiche: Optional[dict], lesquelles: tuple[Epreuve, ...]) -> Note:
        try:
            note = passer(version, sa_fiche, lesquelles)
        except ExamenInterrompu as arret:
            raise ExamenInterrompu(version, arret.nature, sum(payes) + arret.cout_usd) from arret
        payes.append(note.cout_usd)
        return note

    def rejouer(note: Note, sa_fiche: Optional[dict], ratee: Callable[[Epreuve], object]) -> tuple[Epreuve, ...]:
        ratees = tuple(e for e in epreuves if ratee(e))
        if ratees:
            for nom, reprise in jouer(note.modele, sa_fiche, ratees).copies.items():
                premiere = note.copies[nom]
                note.copies[nom] = Copie(premiere.trouves | reprise.trouves, min(premiere.fautes, reprise.fautes, key=len))
        return ratees

    def rendre(issue: str, raisons: list[str]) -> Examen:
        return Examen(issue, tuple(raisons), nouvelle, reference, sum(payes))

    nouvelle, reference = jouer(modele, fiche, epreuves), jouer(en_service, None, epreuves)

    def caduque(e: Epreuve) -> bool:
        return len(reference.copies[e.nom].trouves) < PART_ATTENDUE * len(e.points)
    caduques = [e for e in rejouer(reference, None, caduque) if caduque(e)]
    if caduques:
        return rendre(SANS_CONCLUSION, [f"{e.nom} : la version en service n'y retrouve elle-même que "
                                        f"{len(reference.copies[e.nom].trouves)} points sur {len(e.points)}" for e in caduques])
    moins_bien = rejouer(nouvelle, fiche, lambda e: _ecarts(e, nouvelle.copies[e.nom], reference.copies[e.nom]))
    raisons = [raison for e in moins_bien for raison in _ecarts(e, nouvelle.copies[e.nom], reference.copies[e.nom])]
    if reference.cout_usd and nouvelle.cout_usd > COUT_TOLERE * reference.cout_usd:
        fois = f"{nouvelle.cout_usd / reference.cout_usd:.1f}".replace(".", ",")
        raisons.append(f"les mêmes demandes coûtent {fois} fois plus cher")
    return rendre(ECHOUE if raisons else REUSSI, raisons)


# ── Le dire ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def lignes_de(note: Note, epreuves: tuple[Epreuve, ...], reference: Optional[Note] = None) -> list[str]:
    """Une ligne par épreuve : les points retrouvés, ceux qui manquent, les fautes."""
    rendu = []
    for epreuve in epreuves:
        copie = note.copies[epreuve.nom]
        ligne = f"- {epreuve.nom} : {len(copie.trouves)} points sur {len(epreuve.points)}"
        if reference is not None:
            ligne += f" ({len(reference.copies[epreuve.nom].trouves)} pour {reference.modele})"
        manquent = [p.dit for p in epreuve.points if p.dit not in copie.trouves]
        rendu.append(ligne + (f" ; manque : {', '.join(manquent)}" if manquent else ""))
        rendu += [f"    faute : {faute}" for faute in copie.fautes]
    return rendu


def en_donnees(examen: Examen) -> dict:
    """L'examen à ranger avec la décision (`versions_ia.examen`)."""
    return {"issue": examen.issue, "raisons": list(examen.raisons), "cout_usd": round(examen.cout_usd, 4), "notes": [
        {"modele": note.modele, "cout_usd": round(note.cout_usd, 4), "duree_s": note.duree_s,
         "epreuves": {nom: {"trouves": sorted(copie.trouves), "fautes": list(copie.fautes)} for nom, copie in note.copies.items()}}
        for note in (examen.nouvelle, examen.en_service)]}
