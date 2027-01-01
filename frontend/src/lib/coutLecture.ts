/**
 * Ce que l'écran Lots dit du coût, sans le chiffrer lui-même : le serveur chiffre le lancement (`lib/coutAnalyse.ts`). Règle du
 * produit : lire plusieurs lots ENSEMBLE coûte moins que les lire un par un ; un petit dossier compte pour 1 analyse quel que
 * soit le nombre de lots (aucune offre n'est illimitée depuis le 11/11/2026).
 */

const pluriel = (n: number) => (n > 1 ? 'lots' : 'lot')

/** « Analyser 1 lot », « Analyser 13 lots ». `nbLots` 0 = dossier sans lots ; un dossier à plusieurs lots (`nbLotsDetectes`) sans
 *  lot coché : « Analyser les lots choisis », le bouton est grisé. Le coût n'est pas sur le bouton : il dépend des pièces,
 *  l'écran l'annonce dans sa ligne de coût, puis la fenêtre de confirmation. */
export function libelleBoutonLire(nbLots: number, nbLotsDetectes = 0): string {
  if (nbLots <= 0 && nbLotsDetectes > 1) return 'Analyser les lots choisis'
  return nbLots <= 0 ? 'Analyser le dossier' : `Analyser ${nbLots} ${pluriel(nbLots)}`
}

/** La phrase de l'en-tête de l'écran Lots : la consigne, puis la règle de coût. `ailleurs` : des lots de l'opération sont dans une autre consultation. */
export function phraseCoutLots(nbLotsDetectes: number, ailleurs = false): string {
  if (nbLotsDetectes === 1 && ailleurs) return 'Cette consultation ne porte que sur un lot\u00a0: il est déjà coché.'
  if (nbLotsDetectes > 1) {
    return 'Choisissez le ou les lots sur lesquels votre entreprise répond\u00a0: Synorix n’analyse que ceux-là. Lire plusieurs lots ensemble coûte moins que les lire un par un.'
  }
  if (nbLotsDetectes === 1) {
    return 'Un seul lot a été détecté. Confirmez-le ou ajoutez des lots à la main.'
  }
  return 'Rien à choisir ici\u00a0: lancez l’analyse du dossier.'
}
