"""« RC modifié.pdf », « RC_V2.pdf », « Plan indice B.pdf » : l'acheteur publie une pièce corrigée sous un autre nom que la première.

Le nom dit alors de quelle pièce c'est une version, et laquelle est la plus récente. Le dépôt propose de remplacer l'ancienne
(`services/versions_pieces.py`) ; tant que les deux restent au dossier, un fait que les deux disent (la remise, les critères) est celui de
la plus récente (`recentes_d_abord`). Sans quoi la date du premier règlement l'emportait sur celle du règlement modifié."""
import os
import re
from collections.abc import Iterable
from datetime import date
from typing import NamedTuple, Optional

from services.document_tagger import mots_du_nom

_DATE = r"(?: (?:le|du|au|en date du))?(?: (?P<jour>\d\d?) (?P<mois>\d\d?) (?P<an>\d{4}|\d\d)(?!\d))"
# Le mot qui la dit modifiée, puis sa date ou son numéro : « modifié le 12-01-2027 », « modif 2 ».
_MODIFIEE = re.compile(
    r" (?:(?:nouvelle )?version )?(?:modifie(?:e?s?)|rectifie(?:e?s?)|corrige(?:e?s?)|mis(?:es?)? a jour|maj|(?:rectificati|modificati)(?:fs?|ves?)"
    r"|modifs?(?= $| \d| du | le ))(?:" + _DATE + r"|(?: no?)? (?P<fois>\d\d?)(?= $))?(?= )")
_NOUVELLE = re.compile(r"^ (?:nouvelle version|nouveau|nouvel|nouvelle|new)(?= )| (?:nouvelle version|new)(?= $)")
_NUMERO = re.compile(r" (?:(?:nouvelle )?version (?:no? )?|v ?)(?P<version>\d\d?)(?= )| (?:indice|ind|revision|rev) ?(?P<indice>\d\d?|[a-h])(?= )")
_COLLE = re.compile(r"(?<= )(rce?|ccap|cctp|ccp|dpgf|bpu|dqe|ae)(?=v\d\d? )")      # « rcv2.pdf »
_COPIE = re.compile(r" \((\d+)\)$")      # « rc (2).pdf » : le numéro d'un navigateur, ou celui d'un second dépôt


class Version(NamedTuple):
    piece: str                  # le nom sans ce qui dit la version : « rc.pdf »
    rang: tuple                 # (son numéro, combien de fois modifiée, quand) ; la première, sans marque, vaut (0, 0, ())
    marquee: bool               # le nom la dit modifiée, ou lui donne un numéro


def _date(m: re.Match) -> tuple:
    if not m["an"]:
        return ()
    return int(m["an"]) + (2000 if len(m["an"]) == 2 else 0), int(m["mois"]), int(m["jour"])


def version(nom: str) -> Version:
    corps, extension = os.path.splitext(nom or "")
    while m := _COPIE.search(corps):
        corps = corps[:m.start()]
    mots, numero, modifiee, quand = _COLLE.sub(r"\1 ", mots_du_nom(corps)), 0, 0, ()
    if m := _MODIFIEE.search(mots):
        modifiee, quand, mots = int(m["fois"] or 1), _date(m), mots[:m.start()] + mots[m.end():]
    elif m := _NOUVELLE.search(mots):
        modifiee, mots = 1, mots[:m.start()] + mots[m.end():]
    if m := _NUMERO.search(mots):
        lettre = m["indice"] if m["indice"] and not m["indice"].isdigit() else None
        numero, mots = ord(lettre) - ord("a") + 1 if lettre else int(m["version"] or m["indice"]), mots[:m.start()] + mots[m.end():]
        marquee = True
    else:
        marquee = bool(modifiee)
    if not mots.strip():        # « Modifié.pdf », « V2.pdf » : une version, mais de quoi ?
        return Version(mots_du_nom(corps).strip() + extension.lower(), (0, 0, ()), False)
    return Version(mots.strip() + extension.lower(), (numero, modifiee, quand), marquee)


def plus_recente(nom: str, autre: str) -> Optional[bool]:
    """Le premier nom dit-il une version plus récente de la même pièce ? None quand les noms n'en disent rien."""
    a, b = version(nom), version(autre)
    if a.piece != b.piece or a.rang == b.rang or (a.marquee and b.marquee and bool(a.rang[0]) != bool(b.rang[0])):
        return None             # « RC V1.pdf » et « RC modifié.pdf » ne se comparent pas
    return a.rang > b.rang


def recentes_d_abord(pieces: Iterable) -> list:
    """Ces pièces, la version la plus récente en tête : déposée un jour plus tard, dite modifiée par son nom, ou reçue une seconde fois
    (« RC (2).pdf »). Rien ne les départage : leur ordre ne change pas."""
    def rang(piece) -> tuple:
        depot, copie = getattr(piece, "uploaded_at", None), _COPIE.search(os.path.splitext(piece.file_name or "")[0])
        return depot.date() if depot else date.min, version(piece.file_name).rang, int(copie[1]) if copie else 0
    return sorted(pieces, key=rang, reverse=True)
