"""L'attestation d'acceptation que le règlement demande sans en donner le modèle : une page Word, au nom de l'entreprise.

« Attestation d'acceptation sans aucune réserve de toutes les pièces du dossier DCE », « une attestation d'acceptation du CCAP sans
modification, datée, signée et tamponnée » (deux vrais règlements, janvier 2027) : aucun coffre-fort ne la contient, elle est propre à ce marché.
Synorix en prépare la page, avec les pièces que la demande nomme, sous le nom des fichiers de l'acheteur. L'entreprise la relit, la date et la
signe : c'est sa déclaration. Ni IA, ni base."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping
from typing import Optional

from docx.shared import Cm, Pt

from services import docx_exporter as exporteur, memoire_markdown as md
from services.cadre_rempli import cle_de
from services.texte_libre import sans_controles
from services.word_conforme import enregistrer

_DEMANDEE = re.compile(r"(?:attestation|declaration|lettre|engagement)s? .{0,30}\b(?:acceptation|accepter|acceptant)\b.{0,60}"
                       r"\b(?:pieces?|documents?|dossier|dce|cahiers?|clauses|ccap|cctp|ccp|ccag|c c (?:a|t) p)\b")
_D_AUTRE_CHOSE = re.compile(r"\bsous traitan|\bpaiement|\bprix\b|\bvisite\b|\bassuranc")
_RESERVE = re.compile(r"\bsans\s+(?:aucune?\s+)?(?:r[ée]serves?|modifications?)(?:\s+(?:ni|ou)\s+(?:r[ée]serves?|modifications?))?", re.IGNORECASE)
_TOUTES = re.compile(r"\b(?:toutes les|l ensemble des|des) (?:pieces|documents)(?: \w+){0,3} (?:dossier|dce|consultation|marche)\b|\bd(?:u|e tout le) (?:dossier(?! (?:de )?plans?\b)|dce)\b")
_ANNEXES = re.compile(r"\bannexe")

# Une pièce que la demande nomme, ses types de fichiers, et ce qui la nomme
_PIECES = (("Règlement de la consultation", ("rc",), r"\breglement\b(?! interieur)"),
           ("Cahier des clauses administratives particulières (CCAP)", ("ccap", "ccp"), r"\bccap\b|\bc c a p\b|\bclauses administratives\b|\bccp\b"),
           ("Cahier des clauses techniques particulières (CCTP)", ("cctp", "ccp"), r"\bcctp\b|\bc c t p\b|\bclauses techniques\b|\bccp\b"),
           ("Calendrier prévisionnel", ("planning",), r"\bplannings?\b|\bcalendrier"),
           ("Plans", ("plan",), r"\bplans?\b(?! (?:d assurance|general|particulier))|\bgraphiques?\b"),
           ("Notices", ("notice",), r"\bnotices?\b"),
           ("Diagnostics et études", ("diagnostic",), r"\bdiagnostics?\b|\betudes?\b|\bpieces (?:\w+ et )?techniques\b"),
           ("Plan général de coordination (sécurité)", ("pgc_sps",), r"\bpgc\b|\bpgcsps\b|\bplan general de coordination\b"),
           ("Modifications de l’acheteur", ("additif",), r"\badditifs?\b|\bmodificatifs?\b"))
TYPES = frozenset(type_ for _, types, _ in _PIECES for type_ in types)
_NOMS_MAX = 12          # au-delà, leur nombre : soixante plans feraient deux pages
_POINTS = "…" * 18


def demandee(nom: Optional[str]) -> bool:
    """« Attestation d'acceptation du CCAP » : oui. « Acceptation des conditions de paiement du sous-traitant » : non, c'est celle d'un autre."""
    dit = cle_de(nom or "")[:400]
    return bool(_DEMANDEE.match(dit)) and not _D_AUTRE_CHOSE.search(dit)


def document(nom: str, phrase: Optional[str], identite: Mapping[str, str], marche: Mapping[str, str], pieces: Collection[tuple[str, str]]) -> bytes:
    """Le Word. `phrase` : la demande, telle que le règlement l'écrit ; `pieces` : (type, nom du fichier) de celles du lot."""
    nom = sans_controles(nom, " ").replace("'", "’")
    identite, marche = ({cle: sans_controles(dit, " ") for cle, dit in d.items() if isinstance(dit, str)} for d in (identite, marche))
    doc = exporteur.nouveau_document()
    page = doc.sections[0]
    page.page_width, page.page_height, page.left_margin, page.right_margin = Cm(21.0), Cm(29.7), Cm(2.5), Cm(2.5)
    page.top_margin, page.bottom_margin = Cm(2.0), Cm(2.0)
    lot = " – ".join(dit for dit in (marche.get("lot") and f"Lot n° {marche['lot']}", marche.get("nom_du_lot")) if dit)
    exporteur.poser_proprietes(doc, marche.get("objet", ""), lot or None, identite.get("nom", ""), piece=nom)
    exporteur.poser(doc, [exporteur.titre_imprime(1, nom), *_entete(marche, lot), *_declaration(nom, phrase or "", identite, pieces), *_signature(identite)])
    doc.paragraphs[0].paragraph_format.space_before = Pt(0)
    doc.paragraphs[-3].paragraph_format.space_before = Pt(18)          # « Fait à …, le … », détaché de la liste
    return enregistrer(doc)


def _ligne(libelle: str, dit: str) -> md.Paragraphe:
    return md.Paragraphe([md.Segment(f"{libelle} : "), md.Segment(dit, gras=True)])


def _entete(marche: Mapping[str, str], lot: str) -> Iterator[md.Paragraphe]:
    for libelle, dit in (("Marché", marche.get("objet")), ("Acheteur", marche.get("acheteur")), ("Lot", lot.removeprefix("Lot "))):
        if dit:
            yield _ligne(libelle, dit)


def _declaration(nom: str, phrase: str, identite: Mapping[str, str], pieces: Collection[tuple[str, str]]) -> Iterator[md.Bloc]:
    reserve = next((" ".join(m[0].lower().split()) for texte in (phrase, nom) if (m := _RESERVE.search(texte))), "")
    qui = [identite.get("signataire") or _POINTS, identite.get("qualite") or _POINTS]
    societe = ", ".join(dit for dit in (identite.get("adresse"), identite.get("siret") and f"SIRET {identite['siret']}") if dit)
    toutes, lignes = _citees(nom, phrase, pieces)
    lesquelles = "des pièces suivantes" if lignes and not toutes else "de toutes les pièces"
    yield md.Paragraphe([
        md.Segment(f"Je soussigné(e) {qui[0]}, agissant en qualité de {qui[1]} au nom de "), md.Segment(identite.get("nom") or _POINTS, gras=True),
        md.Segment(f"{f', {societe}' if societe else ''}, atteste avoir pris connaissance {lesquelles} du dossier de consultation des entreprises et les accepter"
                   f"{f' {reserve}' if reserve else ''}{'. Ces pièces sont notamment :' if lignes and toutes else ' :' if lignes else '.'}")])
    if lignes:
        yield md.Liste(False, [md.ElementListe(0, [md.Segment(ligne)]) for ligne in lignes])


def _citees(nom: str, phrase: str, pieces: Collection[tuple[str, str]]) -> tuple[bool, list[str]]:
    """(toutes les pièces du dossier ?, celles à nommer). Le règlement n'est à accepter que si la demande le nomme, ou les vise toutes."""
    dit = f"{cle_de(nom)} . {cle_de(phrase)[:2000]}"
    toutes = bool(_TOUTES.search(dit))
    lignes, deja = [], set()
    for libelle, types, nommee in _PIECES:
        siennes = [fichier for type_, fichier in pieces if type_ in types and fichier not in deja]
        if not (siennes if toutes else re.search(nommee, cle_de(nom) if types == ("rc",) else dit)):
            continue
        deja.update(siennes)
        if len(siennes) > _NOMS_MAX:
            lignes.append(f"{libelle} : {len(siennes)} fichiers")
        elif siennes or not any(type_ in types for type_, _ in pieces):      # un CCP, déjà nommé, tient lieu de CCAP et de CCTP
            lignes.append(" : ".join(filter(None, (libelle, " ; ".join(siennes)))))
    if not toutes and lignes and _ANNEXES.search(dit):
        lignes.append("Les documents qui leur sont annexés")
    return toutes, lignes


def _signature(identite: Mapping[str, str]) -> Iterator[md.Paragraphe]:
    yield md.Paragraphe([md.Segment(f"Fait à {_POINTS}, le {_POINTS}")])
    yield md.Paragraphe([md.Segment(", ".join(dit for dit in (identite.get("signataire"), identite.get("qualite")) if dit) or "Nom et qualité du signataire :")])
    yield md.Paragraphe([md.Segment("Signature et cachet de l’entreprise :")])
