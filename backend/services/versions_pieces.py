"""Un fichier déposé porte le nom d'une pièce déjà au dossier : la même, ou une autre ?

Un dossier se redépose (l'acheteur l'a modifié, un envoi s'est coupé), et chaque lot arrive parfois dans sa propre archive
avec un « CCTP.pdf ». Ignorer un nom déjà pris perdait la nouvelle version sans rien dire ; tout ajouter doublait les pièces,
et le prix de leur analyse. C'est le contenu qui décide :
- les mêmes octets : la pièce est déjà là, elle n'entre pas une seconde fois ;
- un autre contenu : elle entre toujours, sous un nom distinct (« CCTP (2).pdf »), et l'écran demande si elle remplace
  l'ancienne (`POST /api/projects/{id}/documents/remplacer`) ou si les deux comptent.

Le numéro s'écrit entre parenthèses, comme le fait un navigateur : « CCTP_lot_2.pdf » se lirait « lot 2 »
(`services/document_tagger.py`).
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from sqlalchemy.orm import Session

from models.project import ProjectDocument
from schemas.document import ConstatDepot
from schemas.project import Remplacement
from services.file_storage import NOM_MAX

_BLOC = 256 * 1024
_NUMERO = re.compile(r"(.+) \(\d+\)((?:\.[^.]+)?)")     # « rc (2).pdf »
# Octets relus au plus par dépôt, un bloc au moins par comparaison. C'est plus qu'une archive entière (4 Go) ; au-delà, un
# fichier entre sans être comparé : mille fichiers forgés de même nom et de même taille se compareraient tous entre eux.
RELUS_MAX = 5 * 1024 ** 3


@dataclass(frozen=True)
class Piece:
    nom: str
    chemin: Path | None = None      # None : aucun fichier local à comparer
    id: str | None = None           # None : écrite par le dépôt en cours, sa ligne n'existe pas encore
    remplie: bool = False           # formulaire rempli par l'entreprise : son nom est pris, rien de plus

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


def _famille(cle: str) -> str:
    """Le nom sans aucun de ses numéros : « rc (1) (2).pdf » et « rc.pdf » sont de la même famille."""
    while (court := _sans_numero(cle)) != cle:
        cle = court
    return cle


class Dossier:
    """Les pièces d'un AO par leur nom, le temps d'un dépôt, et ce que ce dépôt y a trouvé."""

    def __init__(self, pieces: Iterable[Piece] = ()):
        self._noms: set[str] = set()
        self._familles: dict[str, list[Piece]] = defaultdict(list)
        self._numeros: dict[str, int] = defaultdict(lambda: 1)
        self._a_relire = RELUS_MAX
        self.deja_la: list[tuple[str, Piece]] = []              # (nom reçu, pièce identique)
        self._proposes: list[tuple[str, ProjectDocument]] = []  # (identifiant de l'ancienne, pièce ajoutée)
        for piece in pieces:
            self.ajouter(piece)

    @classmethod
    def lire(cls, db: Session, project_id: str, depots: Path) -> Dossier:
        lignes = db.query(ProjectDocument.id, ProjectDocument.file_name, ProjectDocument.file_url, ProjectDocument.is_user_completed)
        return cls(
            Piece(nom, depots / url.removeprefix("/uploads/") if url.startswith("/uploads/") else None, ident, remplie)
            for ident, nom, url, remplie in lignes.filter(ProjectDocument.project_id == project_id)
            .order_by(ProjectDocument.uploaded_at, ProjectDocument.id))

    def ajouter(self, piece: Piece) -> None:
        self._noms.add(_cle(piece.nom))
        if not piece.remplie:
            self._familles[_famille(_cle(piece.nom))].append(piece)

    def _de_la_famille(self, nom: str) -> list[Piece]:
        return self._familles.get(_famille(_cle(nom)), [])

    def presume_identique(self, nom: str, octets: int) -> bool:
        """Même famille de nom et même taille : sans doute la même pièce, à confirmer par `identique`."""
        return any(p.octets() == octets for p in self._de_la_famille(nom))

    def identique(self, nom: str, octets: int, ouvrir: Callable[[], AbstractContextManager[IO[bytes]]]) -> Piece | None:
        """La pièce du dossier de même nom (à un numéro près) et de même contenu, ou None."""
        for piece in self._de_la_famille(nom):
            if self._a_relire > 0 and piece.octets() == octets:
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

    def proposer(self, nom: str, ajoutee: ProjectDocument) -> None:
        """La pièce reçue sous ce nom peut en remplacer une autre : l'écran posera la question."""
        self._proposes.extend((ancienne.id, ajoutee) for ancienne in self.anciennes(nom))

    def constat(self) -> ConstatDepot:
        """Ce que l'écran en dit, une fois les pièces enregistrées. Une ancienne reçue à l'identique dans la même archive (le
        « CCTP.pdf » d'un autre lot) n'a pas été remplacée par l'acheteur."""
        gardees = {piece.id for _, piece in self.deja_la}
        return ConstatDepot(
            deja_presentes=[nom for nom, _ in self.deja_la],
            remplacements=[Remplacement(ancienne=i, nouvelle=doc.id) for i, doc in self._proposes if i not in gardees])

    def anciennes(self, nom: str) -> list[Piece]:
        """Les pièces d'avant ce dépôt que ce nom peut remplacer : le même nom, ou l'un des deux avec un numéro de plus.
        « Plan (1).pdf » et « Plan (2).pdf », deux pièces numérotées par l'acheteur, n'en sont pas."""
        cle = _cle(nom)
        return [p for p in self._de_la_famille(nom)
                if p.id and ((autre := _cle(p.nom)) == cle or _sans_numero(autre) == cle or _sans_numero(cle) == autre)]

    def nom_libre(self, nom: str) -> str:
        """Ce nom, ou le même avec le premier numéro libre."""
        corps, extension = os.path.splitext(nom)
        cle, libre = _cle(nom), nom
        while _cle(libre) in self._noms:
            self._numeros[cle] += 1
            suffixe = f" ({self._numeros[cle]}){extension}"
            libre = corps[:NOM_MAX - len(suffixe)].rstrip() + suffixe
        return libre
