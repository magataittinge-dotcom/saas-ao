"""Recopie dans ``sortie.zip``, sans les recompresser, les fichiers du .7z ou du .rar rangé à côté, ``recue``.

Lancé seul et isolé par ``services/archive_convertie.py`` (dossier jetable, ni réseau, ni ``.env``, ni ``uploads/``) ; l'API n'en importe
que les codes de sortie. ``bsdtar`` ne convient pas : il choisit le format d'après le contenu, prend un .rar qui finit par un ZIP pour ce ZIP (tout
le reste est perdu sans un mot), et l'un de ses formats, un simple texte, recopie les fichiers du serveur qu'il nomme. Ici, rien
d'autre qu'un .7z ou un .rar n'est essayé. Bibliothèque standard seule."""
import ctypes
import errno
import os
import stat
import sys
import zipfile

PROTEGEE, ABIMEE, DEMESUREE = 3, 4, 5       # codes de sortie
# Ce programme l'ouvre lui-même. Reçue déjà ouverte, elle vient d'un autre espace de noms de montage que le sien : sur Ubuntu, AppArmor lui en
# refuse alors la taille (« disconnected path », mesuré), et libarchive n'ouvre rien sans la taille.
RECUE = "recue"

_FIN, _AVERTIT = 1, -20                     # ARCHIVE_EOF, ARCHIVE_WARN
_BLOC = 1024 * 1024


class _Illisible(Exception):
    """L'argument : le code de sortie."""


def _bibliotheque(nom: str) -> ctypes.CDLL:
    lib = ctypes.CDLL(nom)
    for fonction, rend, *recoit in (
            ("archive_read_new", ctypes.c_void_p),
            ("archive_read_support_format_7zip", ctypes.c_int, ctypes.c_void_p),
            ("archive_read_support_format_rar", ctypes.c_int, ctypes.c_void_p),
            ("archive_read_support_format_rar5", ctypes.c_int, ctypes.c_void_p),
            ("archive_read_open_fd", ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t),
            ("archive_read_next_header", ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
            ("archive_read_data", ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t),
            ("archive_error_string", ctypes.c_char_p, ctypes.c_void_p),
            ("archive_entry_is_encrypted", ctypes.c_int, ctypes.c_void_p),
            ("archive_entry_filetype", ctypes.c_uint, ctypes.c_void_p),
            ("archive_entry_pathname_w", ctypes.c_wchar_p, ctypes.c_void_p),
            ("archive_entry_hardlink_w", ctypes.c_wchar_p, ctypes.c_void_p)):
        getattr(lib, fonction).restype, getattr(lib, fonction).argtypes = rend, recoit
    return lib


def convertir(lib: ctypes.CDLL, recue: int, sortie: zipfile.ZipFile) -> None:
    archive, entree, bloc = lib.archive_read_new(), ctypes.c_void_p(), ctypes.create_string_buffer(_BLOC)
    for accepter in (lib.archive_read_support_format_7zip, lib.archive_read_support_format_rar, lib.archive_read_support_format_rar5):
        accepter(archive)

    def refuser() -> None:
        raise _Illisible(PROTEGEE if b"ncrypt" in (lib.archive_error_string(archive) or b"") else ABIMEE)

    if lib.archive_read_open_fd(archive, recue, _BLOC) < _AVERTIT:
        refuser()
    while (code := lib.archive_read_next_header(archive, ctypes.byref(entree))) != _FIN:
        if code < _AVERTIT:
            refuser()
        if lib.archive_entry_is_encrypted(entree):
            raise _Illisible(PROTEGEE)
        if stat.S_IFMT(lib.archive_entry_filetype(entree)) in (stat.S_IFDIR, stat.S_IFLNK):     # un .rar ne dit pas toujours « fichier »
            continue
        nom = lib.archive_entry_pathname_w(entree)
        if not nom or lib.archive_entry_hardlink_w(entree):        # un renvoi à un autre fichier : il sortirait vide
            raise _Illisible(ABIMEE)
        with sortie.open(zipfile.ZipInfo(nom), "w", force_zip64=True) as fichier:
            while (lus := lib.archive_read_data(archive, bloc, _BLOC)) > 0:
                fichier.write(memoryview(bloc)[:lus])
        if lus < 0:
            refuser()


def main() -> None:
    os.nice(10)
    try:
        with zipfile.ZipFile("sortie.zip", "w") as sortie:
            convertir(_bibliotheque(sys.argv[1]), os.open(RECUE, os.O_RDONLY), sortie)
    except _Illisible as refus:
        os._exit(refus.args[0])
    except OSError as exc:
        os._exit(DEMESUREE if exc.errno == errno.EFBIG else ABIMEE)


if __name__ == "__main__":
    main()
