"""Le format que l'acheteur demande pour ses tableaux de prix : Excel, PDF, ou les deux (sans IA).

« La DPGF au format .xls et non au format pdf », « sous format xls et pdf », « en plus d'une version PDF, une version de l'annexe financière
sous format tableur ». L'analyse l'a relevé parmi les exigences de l'offre ; la ligne du tableau de prix le dit, avec sa source, et ce qui
reste à joindre une fois l'un des deux fichiers déposé. Une liste générale des formats acceptés, un choix laissé (« xls ou pdf ») ou le
format d'une autre pièce ne disent rien du tableau de prix : dans le doute, rien n'est dit. Jamais un mot sur les prix.

L'acheteur l'écrit parfois dans le tableau lui-même (« Ce fichier Excel doit être joint à l'offre avec le bordereau en PDF signé »), dans
une case à côté des ouvrages : cette consigne se lit là, et la ligne donne le tableau pour source."""
from __future__ import annotations

import re
from typing import Iterable, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from models.compliance_item import ComplianceItem
from models.project import TYPES_GRILLES_DE_PRIX, ProjectDocument
from schemas.compliance import ChecklistItemResponse, FormatDemande
from services.checklist_typology import AJOUTEES
from services.exigences import requete_exigences_du_dossier
from services.pieces_recues import pieces_recues
from services.sans_accents import sans_accents

TABLEUR, PDF = "tableur", "pdf"
_LUES = 60          # exigences qui parlent d'un format : une dizaine au plus dans un vrai dossier
_EXTENSIONS = {".pdf": PDF, ".xlsx": TABLEUR, ".xlsm": TABLEUR, ".xls": TABLEUR, ".ods": TABLEUR}

# Un mot du passage : un tableau de prix (et lequel), une autre pièce, un format, ou la fin d'une phrase. « 04-CDPGF.pdf » est un nom de
# fichier donné en exemple, pas un format.
_MOT = re.compile(r"""
    (?P<dpgf> \bc?dpgf\b | \bdecompositions?\ (?:de\ |du\ |des\ )?prix\b )
  | (?P<bpu> \bbpu\b | \bbordereaux?\ (?:de\ |des\ |du\ )?prix\b )
  | (?P<dqe> \bdqe\b | \bdetails?\ (?:quantitatifs?|estimatifs?)\b )
  | (?P<prix> \bannexes?\ financieres?\b | \b(?:offres?|pieces?|documents?)\ financiere?s?\b | \b(?:tableaux?|cadres?|grilles?)\ (?:de\ |des\ |du\ )?prix\b )
  | (?P<autre> \bactes?\ d'engagement\b | \bae\b | \bmemoires?\b | \bcadres?\ de\ (?:reponse|memoire)\b | \bplannings?\b | \bcalendriers?\b | \bplans?\b
      | \bnotices?\b | \bcct[pg]\b | \bcca[pg]\b | \bdc[124]\b | \bdume\b | \brib\b | \battestations?\b | \bcertificats?\b | \bfiches?\b | \breferences?\b
      | \bcandidatures?\b | \bautres?\ (?:pieces?|documents?|fichiers?)\b )
  | (?P<tableur> (?<![\w)]\.) (?: \bexcel\b | \bx[li]sx?m?\b | \bods\b | \btableurs?\b | \bcalc\b (?<=\.calc) ) )
  | (?P<pdf> (?<![\w)]\.) \bpdf\b )
  | (?P<liste> \bword\b | \bdocx?\b | \bodt\b | \brtf\b | \btxt\b | \bpptx?\b | \bpowerpoint\b | \bjpe?g\b | \bdwg\b )
  | (?P<fin> [;\n] | \.(?=\s|$) )
""", re.X)
_SORTES = {"dpgf": "dpgf_template", "bpu": "bpu_template", "dqe": "dqe_template", "prix": None}
# « et non au format pdf », « pas en pdf » ; « le pdf n'est pas accepté », « pdf exclu ».
_REFUS_AVANT = re.compile(r"\b(?:non|pas|hors|sauf|ni)(?: (?:au|en|aux|sous|le|les|du|un))?(?: (?:formats?|versions?|fichiers?))? ?\.?$")
_REFUS_APRES = re.compile(r"^(?: (?:est|sont|n'est|ne sont|n'etant|etant))?(?: (?:pas (?:accepte|admis|autorise|recevable)|exclu|refuse|interdit|proscrit|non (?:accepte|admis|recevable)))")
_AU_CHOIX = re.compile(r"\bou\b|/")
_VOISINAGE = 80
_SOUHAIT = re.compile(r"\b(?:de preference|si possible|dans la mesure du possible|eventuellement|idealement|souhait\w+|invites?|apprecie\w*|facultati\w+)\b")
_EN_PLUS = re.compile(r"\ben (?:plus|complement|sus) (?:du|de la|d'une?|de l'|des?)? ?(?:(?:formats?|versions?|fichiers?|au|en) ?)*\.?$")

_MOTS_DE_FORMAT = ("xls", "xis", "excel", "pdf", "tableur", ".ods")
# Dans le tableau lui-même : une case qui demande de le remettre. « Le PDF fait foi », « ne pas modifier ce fichier Excel » n'en sont pas.
_CASE = re.compile(r"[^\t\n]{0,400}\b(?:excel|xlsx?|pdf|tableur)\b[^\t\n]{0,400}", re.I)
_A_REMETTRE = re.compile(
    r"\b(?:doi(?:t|vent)|devr(?:a|ont)|a|de|veuillez|imperativement|obligatoirement) (?:[\w']+ ){0,3}?"
    r"(?:joint|joindre|remis|remettre|fourni|transmis|transmettre|depose|rendu|rendre|retourne|renvoye)[res]{0,2}\b")
_NEGATION = re.compile(r"\b(?:ne|pas|aucune?|sans|jamais)\b|\bn'")


def _plie(texte: Optional[str]) -> str:
    return re.sub(r"[^\S\n]+", " ", sans_accents(texte or "").lower().replace("’", "'"))


def lire(texte: Optional[str], *, d_un_tableau: bool = False, souhait: bool = False) -> list[dict]:
    """Ce qu'un passage demande de chaque tableau de prix : ``{sortes, formats, souhaite, exclu}``. `sortes` : les types de tableau nommés
    (vide : tous). `d_un_tableau` : l'analyse a rattaché l'exigence à un tableau de prix, que le passage peut ne pas renommer."""
    plie = _plie(texte)
    groupes: list[dict] = []        # des pièces nommées à la suite, et les formats dits d'elles
    en_tete: list[re.Match] = []    # « au format Excel, le bordereau… » : le format vient avant
    phrase_neuve = True
    for m in _MOT.finditer(plie):
        genre = m.lastgroup
        if genre == "fin":
            phrase_neuve, en_tete = True, []
        elif genre in (TABLEUR, PDF, "liste"):
            if phrase_neuve:
                en_tete.append(m)
            else:
                groupes[-1]["formats"].append(m)
        else:
            if phrase_neuve or groupes[-1]["formats"]:
                groupes.append({"pieces": set(), "formats": en_tete})
                phrase_neuve, en_tete = False, []
            groupes[-1]["pieces"].add(genre)
    if d_un_tableau and not any(g["pieces"] for g in groupes):
        groupes = [{"pieces": {"prix"}, "formats": [m for m in _MOT.finditer(plie) if m.lastgroup in (TABLEUR, PDF, "liste")]}]
    return [lu for g in groupes if g["pieces"] & _SORTES.keys() and (lu := _du_groupe(plie, g, souhait))]


def _du_groupe(plie: str, groupe: dict, souhait: bool) -> Optional[dict]:
    mots = groupe["formats"]
    if not mots or any(m.lastgroup == "liste" for m in mots):       # « .doc, .xls, .pdf » : ce que la plateforme accepte
        return None
    demandes, exclu, en_plus, precedent = [], None, None, None
    for m in mots:
        genre = m.lastgroup
        if _REFUS_AVANT.search(plie[max(0, m.start() - 40):m.start()]) or _REFUS_APRES.match(plie[m.end():m.end() + 40]):
            exclu = genre
            continue
        if precedent and precedent.lastgroup != genre and _AU_CHOIX.search(plie[precedent.end():m.start()]):
            return None
        if _EN_PLUS.search(plie[max(0, m.start() - 40):m.start()]):
            en_plus = genre
        if genre not in demandes:
            demandes.append(genre)
        precedent = m
    demandes = [f for f in demandes if f != exclu]
    if not demandes:
        return None
    voeu = _SOUHAIT.search(plie, max(0, mots[0].start() - _VOISINAGE), mots[-1].end() + _VOISINAGE)
    souhaite = None
    if voeu or (souhait and len(demandes) == 1):
        reste = [f for f in demandes if f != en_plus]       # « en plus du PDF » : celui-là est dû, l'autre est souhaité
        apres = [m.lastgroup for m in mots if voeu and m.start() > voeu.end() and m.lastgroup in reste]
        souhaite = apres[0] if apres else reste[-1] if reste else None
    sortes = {_SORTES[p] for p in groupe["pieces"] if p in _SORTES}
    return {"sortes": set() if None in sortes else sortes, "souhaite": souhaite, "exclu": exclu,
            "formats": [f for f in (TABLEUR, PDF) if f in demandes and f != souhaite]}


def _reunir(lus: list[dict]) -> Optional[dict]:
    """Deux passages sur le même tableau : l'un demande l'Excel, l'autre le PDF signé. Un refus ou une demande l'emporte sur un souhait."""
    if not lus:
        return None
    exclu = next((l["exclu"] for l in lus if l["exclu"]), None)
    formats = [f for f in (TABLEUR, PDF) if f != exclu and any(f in l["formats"] for l in lus)]
    souhaite = next((l["souhaite"] for l in lus if l["souhaite"] and l["souhaite"] not in (*formats, exclu)), None)
    return {"exclu": exclu, "formats": formats, "souhaite": souhaite} if formats or souhaite else None


def _exigences(db: Session, project) -> list[ComplianceItem]:
    dit_un_format = [colonne.ilike(f"%{mot}%") for colonne in (ComplianceItem.exigence_text, ComplianceItem.source_excerpt)
                     for mot in _MOTS_DE_FORMAT]
    return (requete_exigences_du_dossier(db, project).filter(ComplianceItem.category == "offre", or_(*dit_un_format))
            .order_by(ComplianceItem.created_at, ComplianceItem.id).limit(_LUES).all())


def _passages(exigences: Iterable) -> list[tuple[dict, dict]]:
    """Ce que chaque exigence demande, avec sa source ; son extrait, quand elle ne le redit pas."""
    trouves = []
    for e in exigences:
        d_un_tableau = f"{(e.piece or {}).get('type')}_template" in TYPES_GRILLES_DE_PRIX
        souhait = (e.priority or "") == "souhaitée"
        lus = lire(e.exigence_text, d_un_tableau=d_un_tableau, souhait=souhait) or lire(e.source_excerpt, d_un_tableau=d_un_tableau, souhait=souhait)
        trouves += [(lu, {"document": e.source_document, "page": e.source_page}) for lu in lus]
    return trouves


def du_tableau(texte: Optional[str]) -> list[dict]:
    """Ce que le tableau de l'acheteur dit de sa propre remise. Une case qui nie quelque chose ne compte que si le format refusé se lit."""
    cases = [case for m in _CASE.finditer(texte or "") if _A_REMETTRE.search(case := _plie(m.group()))]
    return [lu for case in cases for lu in lire(case, d_un_tableau=True) if lu["exclu"] or not _NEGATION.search(case)]


def _dans_les_tableaux(db: Session, project, prix: list) -> dict[str, list[tuple[dict, dict]]]:
    trames = {l.template_project_doc_id for l in prix} - {None}
    if not trames:
        return {}
    dit_un_format = or_(*(ProjectDocument.extracted_text.ilike(f"%{mot}%") for mot in _MOTS_DE_FORMAT))
    pieces = pieces_recues(db, project.id, ProjectDocument.id, ProjectDocument.file_name, ProjectDocument.extracted_text)
    return {id_: [(lu, {"document": nom, "page": None}) for lu in du_tableau(texte)]
            for id_, nom, texte in pieces.filter(ProjectDocument.id.in_(trames), dit_un_format)}


def demandes(db: Session, project, lignes) -> dict[str, dict]:
    """Par ligne de tableau de prix (son identifiant), le format demandé et sa source : ``{formats, souhaite, exclu, document, page}``."""
    prix = [l for l in lignes if l.document_type_required in TYPES_GRILLES_DE_PRIX]
    if not prix:
        return {}
    seul = len({l.document_type_required for l in prix}) == 1
    passages = _passages(_exigences(db, project))
    dans_les_tableaux = _dans_les_tableaux(db, project, prix)
    resultat = {}
    for ligne in prix:
        # un passage qui nomme le BPU ne dit rien du DQE ; seul tableau de l'AO, celui-ci est bien celui dont il parle
        de_la_ligne = [(lu, {"document": ligne.source_document, "page": ligne.source_page}) for lu in lire(ligne.source_in_rc, d_un_tableau=True)]
        siens = [(lu, source) for lu, source in de_la_ligne + passages if seul or not lu["sortes"] or ligne.document_type_required in lu["sortes"]]
        siens += dans_les_tableaux.get(ligne.template_project_doc_id, [])       # le règlement d'abord : c'est lui que la ligne cite
        reuni = _reunir([lu for lu, _ in siens])
        if reuni:
            dit = {f for f in (*reuni["formats"], reuni["exclu"], reuni["souhaite"]) if f}
            complet = next((s for lu, s in siens if dit <= {*lu["formats"], lu["exclu"], lu["souhaite"]}), siens[0][1])
            resultat[ligne.id] = {**reuni, **complet}
    return resultat


def format_du_fichier(nom: Optional[str]) -> Optional[str]:
    return next((f for fin, f in _EXTENSIONS.items() if (nom or "").lower().endswith(fin)), None)


def a_remplacer(demande: Optional[dict], nom: str) -> Optional[str]:
    """Pourquoi le fichier déposé est à relire : l'acheteur refuse ce format, ou n'attend que l'Excel, qui se vérifie et se compare. Un
    Excel déposé quand il attend le PDF reste sur sa ligne : sa forme y est vérifiée, le PDF s'ajoute."""
    recu = format_du_fichier(nom)
    if not demande or not recu:
        return None
    if recu != demande["exclu"] and not (recu == PDF and demande["formats"] == [TABLEUR] and demande["souhaite"] != PDF):
        return None
    voulu, la = ("Excel", "à la place du PDF") if recu == PDF else ("PDF", "à la place du fichier Excel")
    return f"L’acheteur demande ce tableau au format {voulu} : déposez votre fichier {voulu} {la}."


def etats(db: Session, project, lignes: list) -> dict[str, dict]:
    """Le format demandé pour chaque tableau de prix et, le fichier déposé, celui qui reste à joindre (``reste``) : la seconde version se
    dépose comme une pièce ajoutée, qui porte le nom du tableau."""
    trouvees = demandes(db, project, lignes)
    ajoutees = [l for l in lignes if l.document_type_required in AJOUTEES.values() and l.depot_nom and l.status != "non_applicable"]
    for ligne in lignes:
        demande = trouvees.get(ligne.id)
        if not demande:
            continue
        recu, demande["reste"] = format_du_fichier(ligne.depot_nom), None
        if recu and ligne.status != "non_applicable" and not a_remplacer(demande, ligne.depot_nom):     # à remplacer : le motif du dépôt le dit
            la = {recu, *(format_du_fichier(a.depot_nom) for a in ajoutees if _du_tableau(a, ligne, len(trouvees) == 1))}
            demande["reste"] = next((f for f in (*demande["formats"], demande["souhaite"]) if f and f not in la), None)
    return trouvees


def dire(db: Session, project, lignes: list[ChecklistItemResponse]) -> list[ChecklistItemResponse]:
    trouves = etats(db, project, lignes)
    for ligne in lignes:
        if ligne.id in trouves:
            ligne.format_demande = FormatDemande(**trouves[ligne.id])
    return lignes


def tableau_suivi(lignes: list) -> dict:
    """La seconde version d'un tableau de prix, déposée comme une pièce ajoutée, se range juste après lui : {son id: la ligne du tableau}."""
    tableaux = [l for l in lignes if l.document_type_required in TYPES_GRILLES_DE_PRIX]
    return {a.id: t for t in reversed(tableaux) for a in lignes
            if a.document_type_required in AJOUTEES.values() and _du_tableau(a, t, len(tableaux) == 1)}


def _du_tableau(ajoutee, ligne, seul: bool) -> bool:
    """La pièce ajoutée est-elle une version de ce tableau ? Elle porte son nom (l'écran le lui donne), ou en nomme la sorte."""
    nom = _plie(ligne.details).strip()
    if nom and _plie(ajoutee.details).startswith(nom):
        return True
    noms = {m.lastgroup for m in _MOT.finditer(_plie(f"{ajoutee.details or ''} {re.sub(r'[_-]+', ' ', ajoutee.depot_nom or '')}"))} & _SORTES.keys()
    return bool(noms) and (seul or "prix" in noms or ligne.document_type_required in {_SORTES[n] for n in noms})
