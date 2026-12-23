"""Déconnecter tout le monde : fermer chez Clerk chaque session ouverte (docs/INCIDENTS.md § 2).

    cd backend && venv/bin/python scripts/deconnecter.py               # simulation : combien de comptes, de sessions
    cd backend && venv/bin/python scripts/deconnecter.py --appliquer   # les fermer

Pour une clé Clerk volée. Qui l'a eue a pu ouvrir une session au nom d'un client, et une session ouverte survit au
remplacement de la clé. À lancer APRÈS ce remplacement, donc avec la nouvelle clé. Pour un seul compte, le tableau de
bord de Clerk suffit.

Chacun se reconnecte ensuite ; un écran déjà ouvert répond encore une minute au plus (durée du jeton de session). Aucune
donnée n'est touchée, un mémoire en cours de rédaction continue.

Forme exacte à lancer sur le serveur : docs/INCIDENTS.md § 2. La sortie ne porte aucun nom. Code de sortie : 0 fait (ou
simulation), 2 des sessions restent ouvertes, ou Clerk ne répond pas.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

API = "https://api.clerk.com/v1"
PAGE = 500                                           # le plus que Clerk rend en une fois
ESSAIS = 5


def _demander(clerk: httpx.Client, methode: str, chemin: str, **parametres):
    """Une requête à Clerk, refaite quand il demande d'attendre (429)."""
    for essai in range(ESSAIS):
        reponse = clerk.request(methode, API + chemin, params=parametres)
        if reponse.status_code != 429 or essai == ESSAIS - 1:
            break
        attente = reponse.headers.get("Retry-After", "")
        time.sleep(min(int(attente), 60) if attente.isdigit() else 5)
    reponse.raise_for_status()
    return reponse.json()


def _liste(reponse) -> list:
    """Clerk rend une liste, ou une page `{"data": […]}` selon la version de son API."""
    return reponse["data"] if isinstance(reponse, dict) else reponse


def comptes(clerk: httpx.Client) -> list[str]:
    trouves: dict[str, None] = {}
    debut = 0
    while page := _liste(_demander(clerk, "GET", "/users", limit=PAGE, offset=debut)):
        trouves.update((compte["id"], None) for compte in page)
        debut += len(page)
    return list(trouves)


def sessions_ouvertes(clerk: httpx.Client, compte: str) -> list[str]:
    return [session["id"] for session in _liste(_demander(clerk, "GET", "/sessions", user_id=compte, status="active",
                                                          limit=PAGE))]


def fermer(clerk: httpx.Client, compte: str) -> tuple[int, int]:
    """(sessions qui étaient ouvertes, sessions qui le restent) : relu chez Clerk après coup, jamais supposé."""
    avant = restantes = sessions_ouvertes(clerk, compte)
    for session in avant:
        try:
            _demander(clerk, "POST", f"/sessions/{session}/revoke")
        except httpx.HTTPStatusError:
            pass                                     # finie entre-temps, ou refusée : la relecture le dira
    if avant:
        restantes = sessions_ouvertes(clerk, compte)
    return len(avant), len(restantes)


def main(argv=None, transport: httpx.BaseTransport | None = None) -> int:
    analyseur = argparse.ArgumentParser(description="Ferme toutes les sessions ouvertes chez Clerk. Sans --appliquer : "
                                                    "simulation, rien n'est fermé.")
    analyseur.add_argument("--appliquer", action="store_true", help="fermer pour de vrai (sinon simulation)")
    options = analyseur.parse_args(argv)

    from config import get_settings
    entetes = {"Authorization": f"Bearer {get_settings().CLERK_SECRET_KEY}"}
    ouvertes = restantes = 0
    try:
        with httpx.Client(headers=entetes, timeout=10.0, transport=transport) as clerk:
            tous = comptes(clerk)
            for compte in tous:
                if options.appliquer:
                    avant, apres = fermer(clerk, compte)
                    ouvertes, restantes = ouvertes + avant, restantes + apres
                else:
                    ouvertes += len(sessions_ouvertes(clerk, compte))
    except httpx.HTTPError as exc:                    # jamais son texte : il cite l'adresse appelée
        code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        cause = "la clé CLERK_SECRET_KEY est refusée" if code in (401, 403) else f"{code or type(exc).__name__}"
        print(f"Arrêt : Clerk n'a pas fait ce qui était demandé ({cause}). Sessions vues avant l'arrêt : {ouvertes}. "
              "Relancer : ce qui est fermé le reste.", file=sys.stderr)
        return 2

    if not options.appliquer:
        print(f"Comptes : {len(tous)}. Sessions ouvertes : {ouvertes}. Simulation : aucune n'est fermée (--appliquer).")
        return 0
    print(f"Comptes : {len(tous)}. Sessions fermées : {ouvertes - restantes}. Encore ouvertes : {restantes}.")
    if restantes:
        print("Relancer ; si elles restent, les fermer depuis le tableau de bord de Clerk.", file=sys.stderr)
    return 2 if restantes else 0


if __name__ == "__main__":
    sys.exit(main())
