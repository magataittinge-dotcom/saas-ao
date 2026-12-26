"""Les places de lecture des pièces déposées une à une, hors des fils communs de l'API.

FastAPI joue une tâche de fond synchrone sur les 40 fils qui servent aussi toutes les routes synchrones. Une lecture y attend
l'unique file PDF jusqu'à dix minutes, une conversion y attend LibreOffice : quelques dossiers déposés fichier par fichier
suffisaient à ne plus laisser répondre aucune page. Ici, attendre son tour ne tient aucun fil : deux lectures à la fois et une
conversion, une seule de chaque par entreprise (la pièce d'un client ne passe pas derrière les soixante d'un autre).

Une pièce numérisée demande des minutes de calcul là où une autre se lit en une seconde : sa lecture rend ce qui reste à faire, une
fonction qui reconnaît son texte, et cette suite a sa propre place.

Dans `project_documents.extracted_text`, NULL veut dire « à lire » : toute lecture finie écrit quelque chose, même un texte
vide avec son avertissement. `a_lire` compte ces pièces et relance celles que plus personne ne lit (API redémarrée, base coupée
au moment d'écrire). L'API n'a qu'un processus : les pièces en cours de lecture se tiennent en mémoire.
"""
import threading
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from weakref import WeakValueDictionary

from anyio import CapacityLimiter, to_thread
from sqlalchemy import func
from sqlalchemy.orm import Session

from models.project import ProjectDocument
from services.pieces_recues import pieces_recues

Piece = tuple[str, str, str]                    # identifiant, adresse, nom
Suite = Callable[[], None]
Travail = Callable[[str, str, str], Suite | None]

# Une pièce déposée depuis moins longtemps et que personne ne lit : sa réponse est encore en route, sa lecture va partir.
DELAI_OUBLI = timedelta(seconds=30)

_lectures = CapacityLimiter(2)
_conversions = CapacityLimiter(1)
_reconnaissances = CapacityLimiter(1)
_tours: WeakValueDictionary[str, CapacityLimiter] = WeakValueDictionary()

_verrou = threading.Lock()
_prises: set[str] = set()


def prendre(ids: Iterable[str]) -> set[str]:
    """Celles de ces pièces que personne ne lisait : elles sont maintenant à l'appelant, jusqu'à `rendre`."""
    with _verrou:
        libres = set(ids) - _prises
        _prises.update(libres)
        return libres


def rendre(ids: Iterable[str]) -> None:
    with _verrou:
        _prises.difference_update(ids)


async def _a_son_tour(places: CapacityLimiter, file: str, travail: Callable, *piece: str) -> Suite | None:
    tour = _tours.setdefault(file, CapacityLimiter(1))      # tenu par cette variable : le dictionnaire oublie les files vides
    async with tour:
        return await to_thread.run_sync(travail, *piece, limiter=places)


async def lire_en_fond(org_id: str, lire: Travail, *piece: str) -> None:
    miennes = prendre(piece[:1])
    if not miennes:
        return
    try:
        suite = await _a_son_tour(_lectures, f"lecture {org_id}", lire, *piece)
        if suite is not None:
            await _a_son_tour(_reconnaissances, f"reconnaissance {org_id}", suite)
    finally:
        rendre(miennes)


async def convertir_en_fond(org_id: str, convertir: Travail, *piece: str) -> None:
    await _a_son_tour(_conversions, f"conversion {org_id}", convertir, *piece)


def relire(project_id: str, pieces: list[Piece], lire: Travail) -> None:
    """Lit ces pièces l'une après l'autre, dans un fil à part et sans toucher au statut de l'AO : une analyse peut y tourner."""
    miennes = prendre(p[0] for p in pieces)

    def _toutes() -> None:
        try:
            for piece in pieces:
                if piece[0] in miennes and (suite := lire(*piece)) is not None:
                    suite()
        finally:
            rendre(miennes)

    if miennes:
        threading.Thread(target=_toutes, daemon=True, name=f"synorix-extract-{project_id}").start()


def a_lire(db: Session, project_id: str, lire: Travail | None = None) -> tuple[int, int]:
    """(pièces encore à lire, pièces du dossier). Avec `lire`, celles que plus personne ne lit repartent au passage."""
    total = pieces_recues(db, project_id, func.count(ProjectDocument.id)).scalar()
    attendent = pieces_recues(
        db, project_id, ProjectDocument.id, ProjectDocument.file_url, ProjectDocument.file_name, ProjectDocument.uploaded_at,
    ).filter(ProjectDocument.extracted_text.is_(None)).order_by(ProjectDocument.uploaded_at, ProjectDocument.id).all()
    if lire is not None:
        avant = datetime.utcnow() - DELAI_OUBLI
        relire(project_id, [(i, adresse, nom) for i, adresse, nom, depose in attendent if depose is None or depose < avant], lire)
    return len(attendent), total
