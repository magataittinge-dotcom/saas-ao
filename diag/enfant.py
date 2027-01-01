import ctypes, os, sys
def dit(*a): print(*a, flush=True)
dit("uid", os.getuid(), "cwd", os.getcwd())
try: dit("profil", open("/proc/self/attr/current").read().strip())
except OSError as e: dit("profil ?", e)
for quoi, f in (("lire l'entree", lambda: os.read(0, 8)), ("lien 0", lambda: os.readlink("/proc/self/fd/0")), ("stat 0", lambda: os.fstat(0)),
                ("lseek", lambda: os.lseek(0, 0, 0)), ("ecrire", lambda: open("sortie.zip", "wb").write(b"x")), ("rouvrir recue", lambda: open("recue", "rb").read(8)),
                ("bibliotheque", lambda: ctypes.CDLL(sys.argv[1]))):
    try: dit(quoi, "->", f())
    except Exception as e: dit(quoi, "ECHEC", type(e).__name__, e)
