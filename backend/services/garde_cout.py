"""Garde de coût d'un travail (tranche 1c) : arrêter une analyse dont le coût réel dépasse son plafond.

Le plafond est porté par une variable de contexte, comme la collecte des jetons (`services/jetons.py`) : posé par le
travail (`plafonner`), il suit `asyncio.to_thread` et les fils de `ThreadPoolExecutor` lancés par `jetons.transmettre`.
`verifier()` additionne le coût, en euros (`couts_ia.calculer`), des lignes déjà collectées du travail en cours et lève
`CoutMaxDepasse` au-delà du plafond. Appelée AVANT chaque appel au modèle (`dce_analyzer._sync_call`) : un appel déjà
parti finit, aucun nouveau ne part.

Sans plafond posé (mémoire, autres travaux, tests), ou plafond à 0 : ne fait rien. Aucune donnée du DCE : des nombres.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator, Optional

from services import jetons

_PLAFOND: contextvars.ContextVar = contextvars.ContextVar("synorix_plafond_cout_eur", default=None)


class CoutMaxDepasse(Exception):
    """Le coût cumulé du travail dépasse son plafond : le travail entier s'arrête (jamais réessayé, jamais compté
    comme une panne ordinaire d'un lot)."""

    def __init__(self, cout_eur: float, plafond_eur: float):
        super().__init__(f"coût {cout_eur:.4f} € > plafond {plafond_eur:.2f} €")
        self.cout_eur = cout_eur
        self.plafond_eur = plafond_eur


@contextmanager
def plafonner(plafond_eur: Optional[float]) -> Iterator[None]:
    """Pendant le bloc, `verifier` compare le coût collecté à `plafond_eur` ; 0, négatif ou None : garde coupée."""
    jeton = _PLAFOND.set(float(plafond_eur) if plafond_eur and plafond_eur > 0 else None)
    try:
        yield
    finally:
        _PLAFOND.reset(jeton)


def cout_cumule_eur() -> float:
    """Coût en euros des lignes collectées jusqu'ici par le travail en cours (0 hors collecte)."""
    from services import couts_ia   # import à l'usage : couts_ia charge les modèles de la base
    return sum(couts_ia.calculer(modele, usage)[1] for modele, usage in jetons.lignes_collectees())


def verifier() -> None:
    """Lève `CoutMaxDepasse` si un plafond est posé et que le coût cumulé le dépasse strictement."""
    plafond = _PLAFOND.get()
    if not plafond:
        return
    cout = cout_cumule_eur()
    if cout > plafond:
        raise CoutMaxDepasse(cout, plafond)
