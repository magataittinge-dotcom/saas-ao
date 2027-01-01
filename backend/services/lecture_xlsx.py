"""Ouvrir un classeur .xlsx, même celui dont le logiciel a écrit un attribut que la norme ne connaît pas.

openpyxl s'arrête au premier (« DefinedName.__init__() got an unexpected keyword argument 'isReadOnly' ») et le tableau de prix de l'acheteur
passait pour abîmé, alors qu'un tableur l'ouvre. L'attribut nommé par l'erreur est ôté des pièces du classeur à la lecture, en mémoire : le
fichier ne change pas, et ses cellules ne sont jamais touchées. Toute autre erreur reste une erreur."""
from __future__ import annotations

import re
from typing import IO, Union
from zipfile import ZipFile

_INCONNU = re.compile(r"unexpected keyword argument '(\w{1,40})'")
_ESSAIS = 12            # autant d'attributs inconnus, au plus


class _Archive(ZipFile):
    """Une archive lue sans ces attributs. Les feuilles et les textes se lisent par `open`, tels quels."""
    sans: tuple[str, ...] = ()

    def read(self, name, pwd=None) -> bytes:
        contenu = super().read(name, pwd)
        for attribut in self.sans:
            contenu = re.sub(rb"""\s%s\s*=\s*(?:"[^"<]*"|'[^'<]*')""" % attribut.encode(), b"", contenu)
        return contenu


def ouvrir_xlsx(source: Union[str, IO[bytes]], *, data_only: bool):
    """Le classeur, lu au fil de l'eau. `source` : un chemin, ou un fichier ouvert (un .xlsx renommé en .xls)."""
    from openpyxl.reader.excel import ExcelReader

    sans: list[str] = []
    while True:
        lecteur = ExcelReader(source, read_only=True, data_only=data_only)
        if sans:
            lecteur.archive.close()
            lecteur.archive = _Archive(source)
            lecteur.archive.sans = tuple(sans)
        try:
            lecteur.read()
            return lecteur.wb
        except TypeError as erreur:
            lecteur.archive.close()
            inconnu = _INCONNU.search(str(erreur))
            if inconnu is None or inconnu[1] in sans or len(sans) == _ESSAIS:
                raise
            sans.append(inconnu[1])
        except Exception:
            lecteur.archive.close()
            raise
