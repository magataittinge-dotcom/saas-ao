"""Le mémoire d'un lot, dans le cadre Word que l'acheteur donne à remplir : ses fichiers, leur ouverture, et ce que l'écran en dit.

Le Word, le PDF et le dossier à télécharger passent par `remplir` ; `etat` dit la même chose à l'écran. Le remplissage, sans base, est
dans `cadre_rempli`. L'entreprise peut garder la mise en page habituelle (`CHOIX`, rangé avec le mémoire)."""
from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple, Optional

from sqlalchemy.orm import Session

from models.document import Document
from models.memoire_config import MemoireConfig
from services import cadre_rempli, file_storage, pages_cadre
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.dpgf_ouvrages import est_tableur
from services.fiches_donnees import effectif_declare
from services.journaux import motif
from services.libreoffice_isole import PdfConversionError, convertir_en_docx
from services.longueur_redaction import Compter, au_plus_court
from services.lots_suivis import cle_du_lot, variables_du_memoire
from services.parties_annoncees import listes_du_memoire
from services.plan_chapitres import cadres_reunis
from services.plan_dossier import cadres_du_lot, en_word, est_a_cote, groupe_du_cadre
from services.raison_sociale import nom_entreprise_effectif
from services.renvois_memoire import numeros_de
from services.structure_memoire import chapitre_de, chapitres_du_memoire, parties_suivies

logger = logging.getLogger(__name__)

CHOIX = "cadre_acheteur"            # dans les variables du mémoire : False quand l'entreprise garde la mise en page habituelle
_PASSAGER = ("attente", "delai")    # LibreOffice est occupé : à refaire dans un instant


class Fichier(NamedTuple):
    """Un fichier que l'acheteur donne à remplir."""
    nom: str
    chemin: Optional[Path]          # None : ni Word ni texte LibreOffice, ou plus sur le disque
    libelles: dict[str, str]        # le titre de chaque chapitre dans ce fichier, par son identifiant dans le plan


@dataclass(frozen=True)
class Cadre:
    """Le cadre d'un mémoire, lu en base : le reste se fait sans elle. Un fichier ; plusieurs quand l'acheteur en donne un par critère, chacun
    reçoit alors ses chapitres."""
    fichiers: tuple[Fichier, ...]
    ecarte: bool                    # l'entreprise garde la mise en page habituelle

    @property
    def a_remplir(self) -> bool:
        return not self.ecarte and all(f.chemin for f in self.fichiers)

    def remplir(self, contenu: dict[str, Any], **parametres: Any) -> list[tuple[str, bytes]]:
        """(son nom chez l'acheteur, le .docx rempli) de chaque fichier."""
        parts = self._parts(contenu)
        ou = {numero: (f, f"« {titre} » du fichier « {Path(f.nom).stem} »") for f, part in parts for c in chapitres_du_memoire(part) for numero, titre in numeros_de(c)}
        return [(f.nom, cadre_rempli.remplir(en_docx(f.chemin), part, libelles=f.libelles, ailleurs={n: dit for n, (g, dit) in ou.items() if g is not f},
                                             **parametres)) for f, part in parts]

    def etat(self, contenu: dict[str, Any], **parametres: Any) -> dict:
        """Ce que l'écran en dit (`schemas.export.CadreAcheteur`) : ses fichiers, ou celui qui ne se remplit pas. Lève `PdfConversionError`
        quand LibreOffice est occupé."""
        def dire(raison: Optional[str], fichiers: Sequence[Fichier] = self.fichiers, a_completer: Sequence[str] = ()) -> dict:
            return {"documents": [f.nom for f in fichiers], "rempli": raison is None, "raison": raison, "a_completer": list(a_completer)}

        if manque := next((f for f in self.fichiers if f.chemin is None), None):
            return dire("format", [manque])
        if self.ecarte:
            return dire("choix")
        a_completer: dict[str, None] = {}
        fichier = self.fichiers[0]
        try:
            for fichier, part in self._parts(contenu):
                a_completer |= dict.fromkeys(cadre_rempli.verifier(en_docx(fichier.chemin), part, libelles=fichier.libelles, **parametres))
        except CadreInadapte:
            return dire("titres", [fichier])
        except CadreIllisible:
            return dire("ouverture", [fichier])
        return dire(None, a_completer=a_completer)

    @property
    def a_convertir(self) -> bool:
        """Un de ses fichiers passe par LibreOffice : la connexion se rend avant."""
        return any(f.chemin and f.chemin.suffix.lower() != ".docx" for f in self.fichiers)

    def compteur(self, **parametres: Any) -> Compter:
        """De quoi compter ses pages une fois rempli, sans l'écrire (`pages_cadre`). Lève les mêmes erreurs que `remplir`, dès l'ouverture ou
        au premier compte."""
        des_fichiers = {f.chemin: pages_cadre.compteur(en_docx(f.chemin), libelles=f.libelles, **parametres) for f in self.fichiers}

        def compter(contenu: dict[str, Any], chapitres: Optional[Collection[str]] = None) -> pages_cadre.PagesDesCadres:
            return pages_cadre.PagesDesCadres(tuple(des_fichiers[f.chemin](part, None if chapitres is None or set(f.libelles) <= set(chapitres) else chapitres)
                                                    for f, part in self._parts(contenu) if chapitres is None or any(c in f.libelles for c in chapitres)))

        return compter

    def places(self, contenu: dict[str, Any], limite: dict, **parametres: Any) -> list[float]:
        """Les pages que laissent ses propres lignes et le moins que chaque partie ait à dire : dans chacun des fichiers, ou des chapitres,
        que ``limite`` borne."""
        compter, court = self.compteur(**parametres), au_plus_court(contenu)
        return [f["pages"] - compter(court, f.get("chapitres")).occupees for f in limite.get("fichiers") or [limite] if f["pages"]]

    def separes(self, contenu: dict[str, Any]) -> list[str]:
        """Les noms des fichiers remplis, quand il y en a plusieurs ; vide : le mémoire tient en un fichier. Un ancien Word n'est pas ouvert
        pour si peu : LibreOffice y met trois secondes."""
        if len(self.fichiers) < 2 or not self.a_remplir:
            return []
        ouvrables = all(f.chemin.suffix.lower() == ".docx" for f in self.fichiers)
        return [] if ouvrables and not self.etat(contenu)["rempli"] else [f.nom for f in self.fichiers]

    def _parts(self, contenu: dict[str, Any]) -> list[tuple[Fichier, dict[str, Any]]]:
        """Chaque fichier et ce qu'il reçoit ; le préambule ouvre le premier."""
        if len(self.fichiers) == 1:
            return [(self.fichiers[0], contenu)]
        parties = parties_suivies(contenu) or []
        chapitres = {id(p): (chapitre_de(p) or {}).get("id") for p in parties}
        if any(all(i not in f.libelles for f in self.fichiers) for i in chapitres.values()):
            raise CadreInadapte("un chapitre hors des cadres")
        return [(f, {**contenu, **({"preambule": ""} if rang else {}), "_plan": {"parties": [p for p in parties if chapitres[id(p)] in f.libelles]}})
                for rang, f in enumerate(self.fichiers)]


def du_memoire(db: Session, project, memoire) -> Optional[Cadre]:
    """Le cadre que l'acheteur donne pour ce lot ; entre deux formats, le Word plutôt que le PDF. None : il n'en donne pas."""
    return _du_lot(db, project, memoire.lot or "", memoire.variables)


def noms_a_remplir(db: Session, project) -> list[str]:
    """Les fichiers où le mémoire du lot ouvert s'écrira, dits dès la liste des pièces : l'acheteur les demande, il n'y a rien à y joindre.
    Aucun n'est ouvert ici ; l'étape « Déposer » dit celui qui ne se remplit pas."""
    cadre = _du_lot(db, project, cle_du_lot(project.selected_lot), variables_du_memoire(db, project))
    return [f.nom for f in cadre.fichiers] if cadre and cadre.a_remplir else []


def _du_lot(db: Session, project, lot: str, variables: Optional[dict]) -> Optional[Cadre]:
    pieces = [p for p in cadres_du_lot(db, project, lot) if not est_tableur(p.file_name)]     # en tableur : `cadre_tableur`
    if not pieces:
        return None
    listes = [(p, *listes_du_memoire([{"texte": p.extracted_text, "source": {"document": p.file_name}, "cadre": True,
                                                "groupe": groupe_du_cadre(p, pieces), "a_cote": est_a_cote(p, pieces)}])) for p in pieces]
    lues = {id(l[1]): l[0] for l in listes if len(l) > 1}
    suivis = cadres_reunis(l[1] for l in listes if len(l) > 1)
    fichiers = [(lues[id(liste)], liste["parties"]) for liste in suivis] or [(pieces[0], [])]
    return Cadre(tuple(Fichier(p.file_name, chemin_du_fichier(p) if en_word(p.file_name) else None, _libelles(parties)) for p, parties in fichiers),
                 (variables or {}).get(CHOIX) is False)


def libelles_du_cadre(piece) -> dict[str, str]:
    """Le titre entier de chaque chapitre dans ce fichier, par son identifiant dans le plan."""
    return _libelles(p for l in listes_du_memoire([{"texte": piece.extracted_text, "source": {}, "cadre": True}]) for p in l["parties"])


def _libelles(parties) -> dict[str, str]:
    """Coupé, il est entier en tête de ce que l'acheteur écrit dessous (`parties_annoncees._element`)."""
    return {p["id"]: p["details"].partition("\n")[0] if p["libelle"].endswith("…") else p["libelle"] for p in parties}


def candidat(org, db: Session) -> list[tuple[str, str]]:
    """Ce que l'entreprise écrit là où un cadre la fait se nommer."""
    if not org:
        return []
    profil = db.query(MemoireConfig.gerant_nom, MemoireConfig.gerant_titre, MemoireConfig.effectifs_par_categorie, MemoireConfig.chiffre_affaires).filter(
        MemoireConfig.organization_id == org.id).first()
    return [("nom", nom_entreprise_effectif(org, db)), ("adresse", org.address or ""), ("siret", org.siret or ""),
            ("representant", ", ".join(filter(None, ((dit or "").strip() for dit in profil[:2]))) if profil and (profil[0] or "").strip() else ""),
            ("effectif", str(effectif_declare(profil) or ""))]


def annexes(db: Session, project, memoire) -> list[str]:
    """Les fichiers que l'entreprise joint au mémoire, choisis à l'étape « Rédiger »."""
    choisies = (memoire.variables or {}).get("annexe_document_ids") or []
    if not choisies:
        return []
    noms = dict(db.query(Document.id, Document.file_name).filter(Document.id.in_(choisies), Document.organization_id == project.organization_id,
                                                                 Document.deleted_at.is_(None)).all())
    return [noms[i] for i in choisies if i in noms]


def avec_le_choix(variables: Optional[dict], cadre: bool) -> dict:
    """Les variables d'un mémoire, avec sa mise en page : sans clé, le cadre de l'acheteur."""
    reste = {cle: valeur for cle, valeur in (variables or {}).items() if cle != CHOIX}
    return reste if cadre else {**reste, CHOIX: False}


def garder_le_choix(variables: dict, memoire) -> dict:
    """De même, après une nouvelle rédaction : le choix fait pour ce mémoire tient, même changé pendant qu'elle tournait."""
    return avec_le_choix(variables, (memoire.variables or {}).get(CHOIX) is not False)


def chemin_du_fichier(piece) -> Optional[Path]:
    racine = file_storage.UPLOADS_ROOT.resolve()
    chemin = (racine / (piece.file_url or "").removeprefix("/uploads/").lstrip("/")).resolve()
    return chemin if racine in chemin.parents and chemin.is_file() else None


def en_docx(chemin: Path) -> bytes:
    if chemin.suffix.lower() == ".docx":
        return chemin.read_bytes()
    fiche = chemin.stat()
    return _converti(chemin, fiche.st_mtime_ns, fiche.st_size)


@lru_cache(maxsize=24)
def _converti(chemin: Path, _date: int, _taille: int) -> bytes:
    """Trois secondes de LibreOffice, une fois par fichier : l'écran, le Word, le PDF et le dossier l'ouvrent tous les quatre."""
    try:
        return convertir_en_docx(chemin, chemin.suffix)
    except PdfConversionError as exc:
        if exc.raison in _PASSAGER:
            raise
        logger.warning("Cadre de l'acheteur non converti (%s)", motif(exc))
        raise CadreIllisible from exc
