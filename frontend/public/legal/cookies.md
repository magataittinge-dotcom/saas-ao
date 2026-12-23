# Politique de gestion des cookies

**Dernière mise à jour : 23 décembre 2026**

Synorix n'utilise que ce qui est nécessaire pour vous connecter, protéger le site et retenir vos réglages. Aucune mesure d'audience, aucune publicité, aucun profilage : c'est pourquoi aucun bandeau ne vous demande votre accord (loi Informatique et Libertés, art. 82).

## 1. Les cookies

Un cookie est un petit fichier que le site range dans votre navigateur. Ceux de Synorix sont posés par Clerk, qui assure la connexion, et par Cloudflare, qui protège Clerk des robots. Certains noms finissent par un identifiant (`__session_…`).

| Nom | Posé par | Rôle | Durée |
|---|---|---|---|
| `__client` | Clerk | Garder votre session ouverte | Limite fixée par votre navigateur (400 jours dans Chrome) |
| `__session` | Clerk | Prouver à Synorix que vous êtes connecté | 1 an au plus ; la preuve qu'il porte change toutes les minutes |
| `__client_uat` | Clerk | Savoir si une session est ouverte | 1 an au plus |
| `clerk_active_context` | Clerk | Retrouver la session en cours | Fermeture du navigateur |
| `_cfuvid`, `__cf_bm` | Cloudflare | Distinguer une personne d'un robot | Fermeture du navigateur ; 30 minutes |

## 2. Ce que le site range aussi dans votre navigateur

| Nom | Contenu | Durée |
|---|---|---|
| `auth-storage` | Identifiants techniques de votre compte et de votre entreprise, votre rôle, votre offre | Jusqu'à la déconnexion |
| `synorix.theme`, `ui-prefs`, `synorix.bandeau…` | Vos réglages d'affichage : thème, fond animé, barre repliée, annonces fermées | Jusqu'à ce que vous les effaciez |
| `synorix.retour-connexion`, `synorix.session-expiree`, `synorix.rechargement-deploiement` | La page à retrouver après une reconnexion, l'heure du dernier rechargement | Fermeture de l'onglet |
| `__clerk_environment` | Les réglages publics de la page de connexion | 24 heures |
| `__clerk_protect_pid` | Un identifiant tiré au hasard par Clerk contre les robots | Jusqu'à ce que vous l'effaciez |

## 3. Les refuser ou les effacer

Tous les navigateurs permettent de bloquer ou d'effacer ces éléments : [Chrome](https://support.google.com/chrome/answer/95647), [Firefox](https://support.mozilla.org/fr/kb/cookies-informations-sites-enregistrent), [Safari](https://support.apple.com/fr-fr/guide/safari/sfri11471/mac), [Edge](https://support.microsoft.com/fr-fr/microsoft-edge/supprimer-les-cookies-dans-microsoft-edge-63947406-40ac-c3b8-57b9-2a946a29ae09). Sans les cookies de Clerk, la connexion à Synorix n'est pas possible.

Si un outil de mesure d'audience était ajouté un jour, votre accord serait demandé avant et cette page mise à jour.

## 4. Contact

Pour toute question : privacy@synorix.tech
