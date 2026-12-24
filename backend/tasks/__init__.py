"""Package Celery — expose l'application pour `celery -A tasks worker|beat`.

R13 : ce fichier était vide (0 octet), donc `celery -A tasks ...` (commande
documentée dans docs/DEPLOYMENT.md §9.2) ne trouvait aucune application et le
scan quotidien (expirations coffre, deadlines J-3/J-1, relances) ne tournait
jamais. On ré-exporte ici l'app et la tâche définies dans tasks.check_expiry.

`app` est l'attribut qu'inspecte Celery lors de la découverte `-A tasks`.
"""
from tasks.check_expiry import celery_app, check_all_expirations
from tasks.emails import envoyer_tache  # e-mails de notification en file, toutes les deux minutes
from tasks.purge_ao import purger_ao_supprimes_tache  # B18 — enregistre la tâche de purge
from tasks.conservation import appliquer_les_durees_tache  # durées de conservation annoncées aux clients
from tasks.depot_lectures import reprendre_lectures_differees_tache  # dépôt — reprise horaire des lectures reportées
from tasks.veille_boamp import synchroniser_veille_tache  # veille BOAMP — enregistre la tâche des 6 h
from tasks.suppression_comptes import executer_suppressions_echues_tache  # D23 — filet quotidien des suppressions
from tasks.veille_modeles_ia import verifier_modeles_tache  # veille des modèles d'IA — enregistre la tâche du lundi
from tasks.sauvegardes import surveiller_sauvegardes_tache  # sauvegarde de nuit — vérifiée chaque matin
from tasks.battement import battre_tache  # santé — battement des 5 minutes, relu par /api/health
from tasks.essai_suivi import lever_tache  # suivi des erreurs — essai à la demande de l'exploitant, jamais planifié

# Nom conventionnel scruté par `celery -A tasks` (find_app).
app = celery_app

__all__ = ["app", "celery_app", "check_all_expirations", "envoyer_tache", "purger_ao_supprimes_tache",
           "appliquer_les_durees_tache", "reprendre_lectures_differees_tache", "synchroniser_veille_tache",
           "executer_suppressions_echues_tache", "verifier_modeles_tache", "surveiller_sauvegardes_tache",
           "battre_tache", "lever_tache"]
