"""Un fichier déposé porte le nom d'une pièce déjà au dossier : la même, ou une autre ?

Un dossier se redépose (l'acheteur l'a modifié, un envoi s'est coupé), et chaque lot arrive parfois dans sa propre archive
avec un « CCTP.pdf ». Ignorer un nom déjà pris perdait la nouvelle version sans rien dire ; tout ajouter doublait les pièces,
et le prix de leur analyse. C'est le contenu qui décide :
- les mêmes octets : la pièce est déjà là, elle n'entre pas une seconde fois ;
- un autre contenu : elle entre toujours, sous un nom distinct (« CCTP (2).pdf »), et l'écran demande si elle remplace
  l'ancienne (`POST /api/projects/{id}/documents/remplacer`) ou si les deux comptent.
Même question quand c'est le nom qui dit la nouvelle version (« RC modifié.pdf », « CCTP V2.pdf » : `services/version_de_piece.py`), même si
les deux arrivent ensemble : l'acheteur republie parfois tout son dossier, l'ancienne pièce comprise.

Le numéro s'écrit entre parenthèses, comme le fait un navigateur : « CCTP_lot_2.pdf » se lirait « lot 2 »
(`services/document_tagger.py`).

Une pièce rangée dans une archive porte aussi le nom de son dossier (`services/rangement_archive.py`) : « Lot 2/CCTP.pdf » est au
dossier sous le nom de « CCTP - Lot 2.pdf », et s'y reconnaît, même déposée seule.
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Set
from contextlib import AbstractContextManager
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import IO

from sqlalchemy.orm import Session

from models.project import ProjectDocument
from schemas.document import ConstatDepot, FichierEcarte
from schemas.project import RemplacementPropose
from services.document_tagger import est_commune
from services.file_storage import NOM_MAX
from services.version_de_piece import plus_recente, version

_BLOC = 256 * 1024
_NUMERO = re.compile(r"(.+) \(\d+\)((?:\.[^.]+)?)")     # « rc (2).pdf »
_LOT = re.compile(r"(.+) - lots? \w[^-]*?((?:\.[^.]+)?)")   # « cctp - lots 3 et 4.pdf »
# Octets relus au plus par dépôt, un bloc au moins par comparaison. C'est plus qu'une archive entière (4 Go) ; au-delà, un
# fichier entre sans être comparé : mille fichiers forgés de même nom et de même taille se compareraient tous entre eux.
RELUS_MAX = 5 * 1024 ** 3


@dataclass(frozen=True)
class Piece:
    nom: str
    chemin: Path | None = None      # None : aucun fichier local à comparer
    id: str | None = None           # None : écrite par le dépôt en cours, sa ligne n'existe pas encore
    remplie: bool = False           # formulaire rempli par l'entreprise : son nom est pris, rien de plus
    lots: frozenset[str] = frozenset()      # ceux pour qui elle est lue ; vide : tous

    def octets(self) -> int:
        try:
            return self.chemin.stat().st_size if self.chemin else -1
        except OSError:             # fichier disparu du disque : la pièce redéposée le remplace
            return -1


def _cle(nom: str) -> str:
    return unicodedata.normalize("NFC", nom).casefold().strip()


def _sans_numero(cle: str) -> str:
    m = _NUMERO.fullmatch(cle)
    return m[1] + m[2] if m else cle


def _lettres(cle: str) -> str:
    """Le nom en lettres et chiffres seuls : l'acheteur redonne le même fichier à un accent ou à un tiret près (« CCTP LOT 06 - MENUISERIES
    EXTÉRIEURES.pdf », « RC - Salle de sports.pdf »). Ne sert qu'à deux fichiers dont les octets seront comparés."""
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in unicodedata.normalize("NFD", cle) if not unicodedata.combining(c))))


def _famille(cle: str) -> str:
    """Le nom sans aucun de ses numéros : « rc (1) (2).pdf » et « rc.pdf » sont de la même famille."""
    while (court := _sans_numero(cle)) != cle:
        cle = court
    return cle


def _sans_lot(famille: str) -> str:
    """« cctp - lot 2.pdf » et « cctp.pdf » : « cctp.pdf »"""
    m = _LOT.fullmatch(famille)
    return m[1] + m[2] if m else famille


class Dossier:
    """Les pièces d'un AO par leur nom, le temps d'un dépôt, et ce que ce dépôt y a trouvé."""

    def __init__(self, pieces: Iterable[Piece] = ()):
        self._noms: set[str] = set()
        self._anciennes: dict[str, list[Piece]] = defaultdict(list)     # celles d'avant ce dépôt, par leur nom sans numéro ni lot
        self._a_peser: list[Piece] = []
        self._par_taille: dict[int, list[tuple[str, str, Piece]]] = defaultdict(list)   # octets : (famille, ses lettres, pièce)
        self._numeros: dict[str, int] = defaultdict(lambda: 1)
        self._a_relire = RELUS_MAX
        self.deja_la: list[tuple[str, Piece]] = []                  # (nom reçu, pièce identique)
        self.ecartes: list[FichierEcarte] = []
        self._ajoutees: list[tuple[str, ProjectDocument]] = []      # (nom voulu, pièce ajoutée)
        for piece in pieces:
            self._noms.add(_cle(piece.nom))
            if not piece.remplie:
                self._a_peser.append(piece)
                if piece.id:
                    self._anciennes[_sans_lot(_famille(_cle(piece.nom)))].append(piece)

    @classmethod
    def lire(cls, db: Session, project_id: str, depots: Path) -> Dossier:
        lignes = db.query(ProjectDocument.id, ProjectDocument.file_name, ProjectDocument.file_url, ProjectDocument.is_user_completed,
                          ProjectDocument.related_lots)
        return cls(
            Piece(nom, depots / url.removeprefix("/uploads/") if url.startswith("/uploads/") else None, ident, remplie,
                  frozenset() if est_commune(lots) or "info" in lots else frozenset(lots))
            for ident, nom, url, remplie, lots in lignes.filter(ProjectDocument.project_id == project_id)
            .order_by(ProjectDocument.uploaded_at, ProjectDocument.id))

    def recevoir(self, nom: str, chemin: Path) -> Piece:
        """Un fichier que ce dépôt vient d'écrire : un autre exemplaire s'y reconnaîtra, avant même que la pièce ait son nom."""
        piece = Piece(nom, chemin)
        self._a_peser.append(piece)
        return piece

    def _semblables(self, nom: str, octets: int, lots: Set[str]) -> Iterator[Piece]:
        """Les pièces de cette taille que ce fichier peut être : son nom à un numéro, un accent ou un tiret près, ou une ancienne dont
        le nom ajoute au sien celui d'un dossier (« CCTP - Lot 2.pdf »), si elle est lue pour les lots où l'archive le range."""
        for piece in self._a_peser:
            autre = _famille(_cle(piece.nom))
            self._par_taille[piece.octets()].append((autre, _lettres(autre), piece))
        self._a_peser = []
        famille = _famille(_cle(nom))
        lettres = _lettres(famille)
        corps, extension = os.path.splitext(famille)
        for autre, ses_lettres, piece in self._par_taille.get(octets, ()):
            if ses_lettres == lettres or (piece.id and autre.startswith(f"{corps} - ") and autre.endswith(extension)
                                    and (not piece.lots or lots <= piece.lots)):
                yield piece

    def presume_identique(self, nom: str, octets: int, lots: Set[str] = frozenset()) -> bool:
        """Même nom et même taille : sans doute la même pièce, à confirmer par `identique`."""
        return any(True for _ in self._semblables(nom, octets, lots))

    def identique(self, nom: str, octets: int, ouvrir: Callable[[], AbstractContextManager[IO[bytes]]],
                  lots: Set[str] = frozenset()) -> Piece | None:
        """La pièce du dossier de même nom (à un accent ou un tiret près) et de même contenu, ou None. `lots` : ceux pour qui ce fichier est rangé."""
        for piece in self._semblables(nom, octets, lots):
            if self._a_relire > 0:
                with ouvrir() as flux:
                    if self._memes_octets(flux, piece.chemin):
                        return piece
        return None

    def _memes_octets(self, flux: IO[bytes], chemin: Path) -> bool:
        try:
            connu = open(chemin, "rb")
        except OSError:
            return False
        with connu:
            while True:
                recu, attendu = flux.read(_BLOC), connu.read(_BLOC)
                self._a_relire -= _BLOC
                if recu != attendu:
                    return False
                if not recu:
                    return True

    def ecarter(self, nom: str, raison: str) -> None:
        """Un fichier de l'archive n'entre pas au dossier : l'écran dira lequel, et pourquoi."""
        self.ecartes.append(FichierEcarte(nom=nom, raison=raison))

    def proposer(self, nom: str, ajoutee: ProjectDocument) -> None:
        """La pièce reçue sous ce nom peut en remplacer une autre : l'écran posera la question."""
        self._ajoutees.append((nom, ajoutee))

    def constat(self) -> ConstatDepot:
        """Ce que l'écran en dit, une fois les pièces enregistrées. Une ancienne reçue à l'identique dans la même archive (le
        « CCTP.pdf » d'un autre lot) n'a pas été remplacée par l'acheteur."""
        gardees = {piece.id for _, piece in self.deja_la}
        couples = [(ancienne.id, doc) for nom, doc in self._ajoutees for ancienne in self.anciennes(nom) if ancienne.id not in gardees]
        gardees |= {ancienne for ancienne, _ in couples}
        au_lot_pres = [(ancienne.id, doc) for nom, doc in self._ajoutees if not self.anciennes(nom)
                       for ancienne in self._au_lot_pres(nom, gardees)]
        fois = Counter(ancienne for ancienne, _ in au_lot_pres)
        couples += [(ancienne, doc) for ancienne, doc in au_lot_pres if fois[ancienne] == 1]
        return ConstatDepot(
            deja_presentes=[nom for nom, _ in self.deja_la],
            remplacements=[RemplacementPropose(ancienne=ancienne, nouvelle=doc.id) for ancienne, doc in couples]
            + [RemplacementPropose(ancienne=ancienne, nouvelle=nouvelle, dit_par_le_nom=True) for ancienne, nouvelle in self._versions()],
            ecartes=self.ecartes)

    def _versions(self) -> Iterator[tuple[str, str]]:
        """(ancienne, nouvelle) quand les noms disent laquelle est la plus récente, de ce dépôt ou d'avant : chacune des anciennes avec la
        dernière. Deux pièces déjà là avant ce dépôt ne se comparent plus : la question a été posée."""
        versions: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for nom, ident in chain(((p.nom, p.id) for pieces in self._anciennes.values() for p in pieces),
                                ((nom, doc.id) for nom, doc in self._ajoutees)):
            versions[version(nom).piece].append((nom, ident))
        ajoutees = {doc.id for _, doc in self._ajoutees}
        for pieces in versions.values():
            nom, derniere = max(reversed(pieces), key=lambda p: version(p[0]).rang)     # à rang égal, celle de ce dépôt
            yield from ((ident, derniere) for autre, ident in pieces if plus_recente(nom, autre) and ajoutees & {ident, derniere})

    def anciennes(self, nom: str) -> list[Piece]:
        """Les pièces d'avant ce dépôt que ce nom peut remplacer : le même nom, ou l'un des deux avec un numéro de plus.
        « Plan (1).pdf » et « Plan (2).pdf », deux pièces numérotées par l'acheteur, n'en sont pas."""
        cle = _cle(nom)
        return [p for p in self._anciennes.get(_sans_lot(_famille(cle)), ())
                if (autre := _cle(p.nom)) == cle or _sans_numero(autre) == cle or _sans_numero(cle) == autre]

    def _au_lot_pres(self, nom: str, gardees: Set[str]) -> list[Piece]:
        """« CCTP.pdf » déposé seul, et « CCTP - Lot 2.pdf » venu d'une archive, ou l'inverse : la même pièce, si une seule peut l'être."""
        famille = _famille(_cle(nom))
        nue = _sans_lot(famille)
        autres = [p for p in self._anciennes.get(nue, ()) if p.id not in gardees and (_famille(_cle(p.nom)) == nue) != (famille == nue)]
        return autres if len(autres) == 1 else []

    def nom_libre(self, nom: str) -> str:
        """Ce nom, ou le même avec le premier numéro libre. Il est pris."""
        corps, extension = os.path.splitext(nom)
        cle, libre = _cle(nom), nom
        while _cle(libre) in self._noms:
            self._numeros[cle] += 1
            suffixe = f" ({self._numeros[cle]}){extension}"
            libre = corps[:NOM_MAX - len(suffixe)].rstrip() + suffixe
        self._noms.add(_cle(libre))
        return libre
