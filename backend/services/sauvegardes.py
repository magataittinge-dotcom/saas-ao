"""La sauvegarde de nuit est-elle allée au bout ? (audit de décembre, point 23)

Elle tourne en root, hors de Synorix (`deploy/sauvegarde/synorix-sauvegarde.sh`). Arrêtée ou en échec, elle ne le disait
qu'au journal du serveur : on l'aurait appris le jour d'une restauration. Le script pose un témoin par copie réussie,
relu ici chaque matin à 6 h 30 UTC (tasks/sauvegardes.py). Vieux ou introuvable : une ligne ERROR et un e-mail à
l'exploitant, chaque matin tant que ça dure."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from config import get_settings
from services import alertes_exploitant

logger = logging.getLogger(__name__)

TEMOINS = Path("/var/lib/synorix-sauvegarde")
COPIES = {"synorix": "la base et les documents", "synorix-journaux": "les journaux du serveur"}
AGE_MAX_S = 24 * 3600          # à 6 h 30, celle de cette nuit (3 h) est finie, et celle d'hier a plus d'un jour


def en_retard(maintenant: float) -> list[str]:
    """Les copies de plus d'un jour, en clair, avec l'heure de la dernière réussie."""
    lignes = []
    for temoin, contenu in COPIES.items():
        try:
            heure = (TEMOINS / temoin).stat().st_mtime
        except OSError:
            lignes.append(f"{contenu} : aucune copie connue")
            continue
        if maintenant - heure > AGE_MAX_S:
            lignes.append(f"{contenu} : dernière copie le {datetime.fromtimestamp(heure, timezone.utc):%d/%m/%Y à %H h %M} UTC")
    return lignes


def surveiller(maintenant: float | None = None) -> list[str]:
    """Rend les copies en retard et prévient l'exploitant s'il y en a. Rien sur un poste de développement."""
    if get_settings().DEBUG:
        return []
    lignes = en_retard(time.time() if maintenant is None else maintenant)
    if lignes:
        logger.error("ALERTE sauvegarde de nuit pas allée au bout : %s", " ; ".join(lignes))
        alertes_exploitant.envoyer(
            "Synorix : la sauvegarde de cette nuit n'est pas allée au bout",
            "Pas de sauvegarde complète hors du serveur depuis plus d'un jour :\n\n"
            + "".join(f"- {ligne}\n" for ligne in lignes)
            + "\nSur le serveur :\n\n"
              "    journalctl -u synorix-sauvegarde -n 50     pour savoir pourquoi\n"
              "    systemctl start synorix-sauvegarde         pour la relancer\n\n"
              "Si le journal dit que d'anciennes sauvegardes ont été effacées, ne rien relancer : c'est peut-être un "
              "intrus (docs/BACKUP_RECOVERY.md, § 7).\n\n"
              "Ce message revient chaque matin tant que ça dure.\n")
    return lignes
