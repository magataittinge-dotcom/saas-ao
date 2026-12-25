"""Une ligne de journal par appel au modèle : les jetons facturés, sans aucun texte.

    jetons etape=<étiquette> modele=<id> entree=<n> cache_lecture=<n> cache_ecriture=<n> sortie=<n>

Lue par ``scripts/couts_journal.py`` pour le coût réel d'une analyse ou d'un mémoire (recette du 2/11). Aucune donnée
du DCE ni donnée personnelle : seulement l'étiquette technique de l'étape (nettoyée) et des nombres.
"""
from __future__ import annotations

import contextvars
import math
import re
import threading
from contextlib import contextmanager
from typing import Iterator

_NON_SUR = re.compile(r"[^A-Za-z0-9_.+-]+")


def _n(usage: object, nom: str) -> int:
    if usage is None:
        return 0
    valeur = usage.get(nom, 0) if isinstance(usage, dict) else getattr(usage, nom, 0)
    try:
        return int(valeur or 0)
    except (TypeError, ValueError):
        return 0


# S-01 (filet du budget d'IA) — collecte des jetons d'un travail (analyse, mémoire) pour les inscrire dans `couts_ia`
# à la fin. La liste est portée par une variable de contexte : `asyncio.run` et `asyncio.to_thread` la transmettent ;
# un `ThreadPoolExecutor` non (ses tâches passent par `transmettre`).
_COLLECTE: contextvars.ContextVar = contextvars.ContextVar("synorix_collecte_jetons", default=None)
# 1c — la liste d'un travail est remplie par plusieurs fils et lue par la garde de coût (`services/garde_cout.py`).
_VERROU_COLLECTE = threading.Lock()


@contextmanager
def collecter() -> Iterator[list]:
    """Pendant le bloc, chaque `ligne_jetons` ajoute (modele, usage en dict) à la liste rendue."""
    lignes: list = []
    jeton = _COLLECTE.set(lignes)
    try:
        yield lignes
    finally:
        _COLLECTE.reset(jeton)


def transmettre(fonction):
    """`fonction` exécutée dans une copie du contexte courant (pour `pool.submit`) : la collecte suit le fil.
    Une copie par envoi : `pool.submit(transmettre(f), …)` à chaque fois (une copie ne s'ouvre pas dans deux fils)."""
    contexte = contextvars.copy_context()
    return lambda *a, **kw: contexte.run(fonction, *a, **kw)


def lignes_collectees() -> list:
    """Copie, prise sous le verrou, des lignes (modele, usage) collectées par le travail en cours ; [] hors collecte."""
    collecte = _COLLECTE.get()
    if collecte is None:
        return []
    with _VERROU_COLLECTE:
        return list(collecte)


def ligne_jetons(etape: str, modele: str, usage: object) -> str:
    collecte = _COLLECTE.get()
    if collecte is not None:
        ligne = (str(modele or "inconnu"), {nom: _n(usage, nom) for nom in (
            "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")})
        with _VERROU_COLLECTE:
            collecte.append(ligne)
    etiquette = _NON_SUR.sub("_", str(etape or "appel")).strip("_")[:60] or "appel"
    return (
        f"jetons etape={etiquette} modele={_NON_SUR.sub('_', str(modele or 'inconnu'))} "
        f"entree={_n(usage, 'input_tokens')} cache_lecture={_n(usage, 'cache_read_input_tokens')} "
        f"cache_ecriture={_n(usage, 'cache_creation_input_tokens')} sortie={_n(usage, 'output_tokens')}"
    )


# Étape 2 — un flux coupé après son démarrage est facturé : entrée et cache dès `message_start`, sortie au fil du texte.
# Le SDK ne donne le compte de sortie qu'à la fin (`message_delta`) : on l'estime d'après le texte reçu, au-dessus du
# réel (3 caractères par jeton ; le français en fait environ 3,5), pour que la garde de coût ne sous-compte jamais.
CARACTERES_PAR_JETON_PRUDENT = 3.0


def usage_flux_interrompu(flux: object, texte_recu: str, reflexion: int = 0) -> "dict | None":
    """Les jetons facturés d'un flux coupé, ou None s'il n'avait pas démarré (erreur à l'ouverture : rien de facturé).

    `flux` : l'objet rendu par `messages.stream(...).__enter__` (None si l'ouverture a échoué). Son instantané
    (`current_message_snapshot`) existe dès `message_start` ; le SDK lève une assertion avant. `reflexion` : les jetons que
    le modèle a pu écrire avant son premier texte."""
    if flux is None:
        return None
    try:
        instantane = getattr(flux, "current_message_snapshot", None)
    except AssertionError:
        return None
    if instantane is None:
        return None
    usage = getattr(instantane, "usage", None)
    estimee = math.ceil(len(texte_recu or "") / CARACTERES_PAR_JETON_PRUDENT) + reflexion
    return {
        "input_tokens": _n(usage, "input_tokens"),
        "cache_read_input_tokens": _n(usage, "cache_read_input_tokens"),
        "cache_creation_input_tokens": _n(usage, "cache_creation_input_tokens"),
        "output_tokens": max(_n(usage, "output_tokens"), estimee),
    }


def ligne_jetons_interrompu(etape: str, modele: str, flux: object, texte_recu: str, reflexion: int = 0) -> "str | None":
    """`ligne_jetons` d'une tentative coupée (étiquette « <étape>_interrompu »), collectée comme les autres : la garde
    de coût et `couts_ia` la voient. None (rien collecté) si le flux n'avait pas démarré."""
    usage = usage_flux_interrompu(flux, texte_recu, reflexion)
    if usage is None:
        return None
    base = _NON_SUR.sub("_", str(etape or "appel")).strip("_")[:48] or "appel"   # le suffixe tient dans les 60
    return ligne_jetons(f"{base}_interrompu", modele, usage)
