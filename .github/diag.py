"""Diagnostic jetable (branche témoin, jamais fusionnée) : pourquoi, sur la machine de GitHub, un processus placé
dans un espace de noms utilisateur + réseau ne joint plus un socket Unix à chemin."""
import ctypes
import errno
import os
import socket
import subprocess
import sys
import tempfile


def etiquette() -> str:
    try:
        return open("/proc/self/attr/current").read().strip()
    except OSError as e:
        return f"illisible ({e.strerror})"


def essai(nom: str, drapeaux: int, cartes: bool, chemin: str, abstrait: str) -> None:
    pid = os.fork()
    if pid:
        os.waitpid(pid, 0)
        return
    lignes = [f"== {nom}", f"  étiquette avant : {etiquette()}"]
    uid, gid = os.getuid(), os.getgid()
    try:
        if drapeaux:
            os.unshare(drapeaux)
        lignes.append("  unshare : ok")
    except OSError as e:
        lignes.append(f"  unshare : refusé ({errno.errorcode.get(e.errno)}, {e.strerror})")
    if cartes:
        for fichier, texte in (("/proc/self/setgroups", "deny"), ("/proc/self/uid_map", f"{uid} {uid} 1"),
                               ("/proc/self/gid_map", f"{gid} {gid} 1")):
            try:
                with open(fichier, "w") as f:
                    f.write(texte)
                lignes.append(f"  {fichier} : écrit")
            except OSError as e:
                lignes.append(f"  {fichier} : refusé ({errno.errorcode.get(e.errno)})")
    lignes.append(f"  étiquette après : {etiquette()} ; uid vu : {os.getuid()}")
    for quoi, adresse in (("chemin", chemin), ("abstrait", "\0" + abstrait)):
        try:
            c = socket.socket(socket.AF_UNIX)
            c.connect(adresse)
            c.close()
            lignes.append(f"  connect {quoi} : ok")
        except OSError as e:
            lignes.append(f"  connect {quoi} : refusé ({errno.errorcode.get(e.errno)}, {e.strerror})")
    try:
        lignes.append(f"  lecture du dossier du socket : {os.listdir(os.path.dirname(chemin))}")
    except OSError as e:
        lignes.append(f"  lecture du dossier du socket : refusée ({errno.errorcode.get(e.errno)})")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.mount(b"none", b"/", None, ctypes.c_ulong(16384 | (1 << 18)), None) != 0:
        e = ctypes.get_errno()
        lignes.append(f"  mount / privé : refusé ({errno.errorcode.get(e)}, {os.strerror(e)})")
    else:
        lignes.append("  mount / privé : ok")
    print("\n".join(lignes), flush=True)
    os._exit(0)


def main() -> None:
    U, N, M = os.CLONE_NEWUSER, os.CLONE_NEWNET, os.CLONE_NEWNS
    if sys.argv[1:] == ["un"]:          # le seul cas refusé, pour lire la ligne d'audit du noyau juste après
        dossier = tempfile.mkdtemp(prefix="sxu", dir="/tmp")
        chemin = os.path.join(dossier, "base.sock")
        sk = socket.socket(socket.AF_UNIX)
        sk.bind(chemin)
        sk.listen(8)
        essai("utilisateur + réseau + montage, sans cartes", U | N | M, False, chemin, "inexistant")
        essai("utilisateur + montage, sans cartes", U | M, False, chemin, "inexistant")
        return
    for mode_dossier, mode_socket in ((0o700, None), (0o755, 0o666)):
        dossier = tempfile.mkdtemp(prefix="sxu", dir="/tmp")
        os.chmod(dossier, mode_dossier)
        chemin = os.path.join(dossier, "base.sock")
        abstrait = "synorix-diag-" + os.urandom(4).hex()
        socks = []
        for adresse in (chemin, "\0" + abstrait):
            sk = socket.socket(socket.AF_UNIX)
            sk.bind(adresse)
            sk.listen(8)
            socks.append(sk)
        if mode_socket is not None:
            os.chmod(chemin, mode_socket)
        print(f"\n##### dossier {oct(mode_dossier)}, socket {oct(os.stat(chemin).st_mode & 0o777)}", flush=True)
        essai("témoin, aucun espace de noms", 0, False, chemin, abstrait)
        essai("utilisateur seul, sans cartes", U, False, chemin, abstrait)
        essai("utilisateur seul, avec cartes", U, True, chemin, abstrait)
        essai("utilisateur + réseau, sans cartes", U | N, False, chemin, abstrait)
        essai("utilisateur + réseau, avec cartes (le cas du test)", U | N, True, chemin, abstrait)
        essai("utilisateur + réseau + montage, avec cartes", U | N | M, True, chemin, abstrait)
        for sk in socks:
            sk.close()
    print("\n##### unshare(1) du système, pour comparer", flush=True)
    for commande in (["unshare", "-U", "-n", "sh", "-c", "cat /proc/self/attr/current; echo"],
                     ["unshare", "-U", "-r", "-n", "-m", "sh", "-c", "cat /proc/self/attr/current; echo; id"]):
        r = subprocess.run(commande, capture_output=True, text=True)
        print(" ".join(commande[:5]), "→", r.returncode, r.stdout.strip(), r.stderr.strip(), flush=True)


if __name__ == "__main__":
    sys.exit(main())
