/**
 * Le coût d'une analyse, dit en « analyses » (1a-3). Le serveur chiffre le lancement (`POST /analyze/estimation`) : lire
 * plusieurs lots ENSEMBLE coûte moins que les lire un par un (les pièces communes sont comptées une fois), un petit dossier
 * compte pour 1 analyse quel que soit le nombre de lots, un dossier volumineux peut en compter plusieurs. Ces phrases ne
 * calculent rien : elles disent ce que le serveur a répondu.
 */

/** La réponse de `POST /projects/{id}/analyze/estimation` (les seuls champs que l'écran lit). */
export interface Estimation {
  unites: number
  solde: number
  limite: number
  offre: 'free' | 'essentiel' | 'pro' | 'business' | string
  confirmation_requise: boolean
  suffisant: boolean
  depasse_plafond_dur: boolean
}

export const MSG_PLAFOND_DUR = 'Ce dossier est trop volumineux pour une seule analyse. Analysez-le lot par lot, ou retirez les pièces en double.'
export const PHRASE_ENSEMBLE = 'Lire plusieurs lots ensemble coûte moins que les lire un par un.'
export const PHRASE_MOINS_DE_LOTS = 'Vous pouvez aussi analyser moins de lots à la fois.'
export const PHRASE_PIECES_EN_DOUBLE = 'Ce dossier est volumineux\u00a0: retirez les pièces en double pour réduire ce coût.'
export const PHRASE_AO_OFFERT = 'Votre AO offert couvre 1 analyse, soit un seul lot.'

const gratuite = (e: Pick<Estimation, 'offre'>) => e.offre === 'free'

/** « 1 analyse », « 3 analyses ». */
export const accordAnalyses = (n: number): string => `${n} ${n > 1 ? 'analyses' : 'analyse'}`

/** « L'analyse de ce dossier compte pour 3 analyses. » */
export const phraseCout = (unites: number): string => `L’analyse de ce dossier compte pour ${accordAnalyses(unites)}.`

/** « Il vous en reste 28 ce mois. » (offre gratuite : pas de « ce mois », l'AO offert n'est pas mensuel). */
export function phraseSolde(e: Pick<Estimation, 'solde' | 'offre'>): string {
  const fin = gratuite(e) ? '' : ' ce mois'
  if (e.solde <= 0) return `Il ne vous en reste aucune${fin}.`
  return `Il vous en reste ${e.solde}${fin}.`
}

/** « Il vous en manque 2. » ; chaîne vide quand le solde couvre le lancement. */
export const phraseManque = (e: Pick<Estimation, 'unites' | 'solde' | 'suffisant'>): string =>
  e.suffisant ? '' : `Il vous en manque ${Math.max(1, e.unites - e.solde)}.`

/** Le moyen de payer moins : moins de lots à la fois quand plusieurs sont choisis, sinon retirer les pièces en double. */
export const phraseAlternative = (nbLots: number): string => (nbLots > 1 ? PHRASE_MOINS_DE_LOTS : PHRASE_PIECES_EN_DOUBLE)

/** La fenêtre de confirmation s'ouvre dès que le lancement compte pour plus d'une analyse. */
export const doitConfirmer = (e: Pick<Estimation, 'unites'>): boolean => e.unites > 1

/**
 * Les paragraphes de la fenêtre de confirmation. `phraseServeur` : la phrase du refus 412 (« Le dossier a changé depuis le
 * devis… ») ; elle dit alors le nouveau chiffre à la place de la phrase de coût, pour ne pas le répéter.
 */
export function paragraphesConfirmation(e: Estimation, nbLots: number, phraseServeur?: string | null): string[] {
  return [
    phraseServeur?.trim() ? phraseServeur.trim() : phraseCout(e.unites),
    [phraseSolde(e), phraseManque(e)].filter(Boolean).join(' '),
    phraseAlternative(nbLots),
  ]
}

export const libelleLancer = (unites: number): string => `Lancer (${accordAnalyses(unites)})`

/**
 * La ligne de l'écran Lots, sous la liste : « 3 lots cochés : 2 analyses. Il vous en reste 28 ce mois. », puis les phrases qui
 * aident à payer moins. `nbLots` = les lots cochés pour lesquels l'estimation a été demandée.
 */
export function ligneCoutLots(e: Estimation, nbLots: number): string[] {
  const choisis = `${nbLots} ${nbLots > 1 ? 'lots cochés' : 'lot coché'}`
  const lignes = [`${choisis}\u00a0: ${accordAnalyses(e.unites)}. ${phraseSolde(e)}`]
  if (e.depasse_plafond_dur) return [`${choisis}.`, MSG_PLAFOND_DUR]
  // Offre gratuite : le serveur refuse tout lancement de plusieurs lots (l'AO offert couvre un seul lot), même à 1 analyse.
  if (gratuite(e) && nbLots > 1) return [...lignes, PHRASE_AO_OFFERT]
  if (nbLots > 1) lignes.push(PHRASE_ENSEMBLE)
  else if (e.unites > 1) lignes.push(PHRASE_PIECES_EN_DOUBLE)
  if (!e.suffisant) lignes.push(phraseManque(e))
  return lignes
}
