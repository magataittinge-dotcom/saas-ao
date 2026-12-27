"""Un mot-clé dans un nom de fichier ou une phrase, sans se laisser prendre par un mot plus long.

« rge » est dans « charges », « rib » dans « attributaire » : un mot de quatre lettres ou moins se cherche entier. Un mot plus long se
cherche tel quel, accordé (« décennales ») ou collé (« attestationURSSAF.pdf ») ; de cinq lettres, seulement au début d'un mot :
« caces » finit « efficaces ». Mots et texte sont déjà en minuscules, sans accents."""
from __future__ import annotations

import re
from collections.abc import Iterable

_COURT = 4
_FINIT_UN_AUTRE = 5


def motif(mots: Iterable[str]) -> re.Pattern:
    """L'expression qui trouve l'un de ces mots."""
    return re.compile("|".join(map(_borne, mots)))


def _borne(mot: str) -> str:
    termes = re.findall(r"[a-z0-9]+", mot)
    avant = r"(?<![a-z])" if len(termes[0]) <= _FINIT_UN_AUTRE and mot[0].isalnum() else ""
    apres = r"(?![a-z])" if len(termes[-1]) <= _COURT and mot[-1].isalnum() else ""
    return avant + re.escape(mot) + apres
