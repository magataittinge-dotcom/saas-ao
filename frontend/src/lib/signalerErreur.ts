// Les erreurs de l'interface remontent au serveur (POST /api/erreurs-interface), qui les inscrit à son journal et les
// transmet au suivi des erreurs : aucun service tiers ni script de plus dans le navigateur, la politique de sécurité de
// contenu reste « connect-src 'self' ». Ce qui part : le nom et le message de l'erreur, sa pile, la pile des composants
// et le chemin de la page, sans ses paramètres. Ni jeton, ni cookie, ni contenu de l'écran.
// Le signalement ne gêne jamais l'écran : rien n'en sort en exception, et cinq envois au plus par chargement de page.
import { API_URL } from '@/services/api'
import { estMorceauIntrouvable } from '@/lib/rechargementDeploiement'

/** D'où vient l'erreur : l'écran d'erreur de l'appli, un script, une promesse rejetée sans suite. */
export type OrigineErreur = 'ecran' | 'script' | 'promesse'

/** Le corps attendu par le serveur (routers/erreurs_interface.py, `_Signalement`). */
export interface Signalement {
  nom: string
  message: string
  pile: string
  composants: string
  page: string
  origine: OrigineErreur
}

export const MAX_PAR_PAGE = 5
/** Le serveur refuse au-delà de 16 Ko. */
export const MAX_OCTETS = 15_000

// Ce qui ne dit rien de l'appli : une requête interrompue ou sans réseau (le serveur voit déjà ses propres pannes) et
// le bruit connu des navigateurs.
const NOMS_SANS_INTERET = new Set(['AbortError', 'CanceledError', 'AxiosError'])
const BRUIT = /NetworkError when attempting|Load failed|Network Error|ResizeObserver loop|^Script error\.?$/i
const EXTENSION = /\b(?:chrome|moz|safari-web|safari|ms-browser)-extension:\/\//i
const ADRESSES = /https?:\/\/[^\s)]+/g

const octets = (texte: string) => new TextEncoder().encode(texte).length

/** Faut-il signaler cette erreur ? Non pour le bruit connu, ni pour un script qui n'est pas le nôtre (extension du
 *  navigateur, pile qui ne passe par aucun fichier de notre origine). */
export function aSignaler(erreur: Error, origineDeLaPage: string): boolean {
  if (NOMS_SANS_INTERET.has(erreur.name) || BRUIT.test(erreur.message) || estMorceauIntrouvable(erreur)) return false
  const pile = erreur.stack ?? ''
  if (EXTENSION.test(pile)) return false
  const adresses = pile.match(ADRESSES) ?? []
  return adresses.length === 0 || adresses.some((adresse) => adresse.startsWith(`${origineDeLaPage}/`))
}

/** Le corps JSON d'un signalement, coupé pour tenir sous le plafond du serveur. */
export function corpsDuSignalement(erreur: Error, origine: OrigineErreur, composants: string, page: string): string {
  const signalement: Signalement = {
    nom: (erreur.name || 'Error').slice(0, 100),
    message: (erreur.message || '').slice(0, 1000),
    pile: (erreur.stack || '').slice(0, 6000),
    composants: composants.slice(0, 3000),
    page: page.slice(0, 300),
    origine,
  }
  const corps = JSON.stringify(signalement)
  if (octets(corps) <= MAX_OCTETS) return corps
  return JSON.stringify({ ...signalement, message: signalement.message.slice(0, 300), pile: signalement.pile.slice(0, 2000), composants: '' })
}

// Une promesse peut être rejetée avec autre chose qu'une erreur : un texte est signalé, sans pile ; un objet ne l'est
// pas (on ne sait pas ce qu'il porte).
function commeErreur(raison: unknown): Error | null {
  if (raison instanceof Error) return raison
  if (typeof raison !== 'string' || !raison) return null
  const erreur = new Error(raison)
  erreur.stack = ''
  return erreur
}

/** Un signaleur et sa mémoire : une même erreur ne part qu'une fois, et MAX_PAR_PAGE envois au plus. */
export function creerSignaleur(envoyer: (corps: string) => void, lirePage: () => { chemin: string; origine: string }) {
  let envoyes = 0
  const dejaVues = new Set<string>()
  return function signaler(raison: unknown, origine: OrigineErreur, composants = ''): boolean {
    try {
      const erreur = commeErreur(raison)
      if (!erreur || envoyes >= MAX_PAR_PAGE) return false
      const page = lirePage()
      if (!aSignaler(erreur, page.origine)) return false
      const cle = `${erreur.name}|${erreur.message}|${(erreur.stack ?? '').split('\n')[1] ?? ''}`
      if (dejaVues.has(cle)) return false
      dejaVues.add(cle)
      envoyes += 1
      envoyer(corpsDuSignalement(erreur, origine, composants, page.chemin))
      return true
    } catch {
      return false
    }
  }
}

function envoyerAuServeur(corps: string): void {
  // Sans cookie ni jeton (`credentials: 'omit'`, aucun en-tête d'autorisation), sans l'adresse de la page et ses
  // paramètres (`referrerPolicy`) ; `keepalive` : l'envoi survit à la fermeture de la page. Un échec (hors ligne,
  // serveur arrêté) n'a pas de suite.
  void fetch(`${API_URL}/api/erreurs-interface`, {
    method: 'POST',
    body: corps,
    headers: { 'Content-Type': 'application/json' },
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
    keepalive: true,
  }).catch(() => undefined)
}

/** Signale une erreur au serveur. Ne lève jamais ; rend vrai si le signalement est parti. */
export const signalerErreur = creerSignaleur(envoyerAuServeur, () => ({ chemin: window.location.pathname, origine: window.location.origin }))

/** Branche le signalement sur les erreurs que rien ne rattrape (appelé une fois, au démarrage). */
export function installerSignalementErreurs(fenetre: Pick<Window, 'addEventListener'> = window, signaler: typeof signalerErreur = signalerErreur): void {
  fenetre.addEventListener('error', (evenement) => {
    if (evenement.error) signaler(evenement.error, 'script')
  })
  fenetre.addEventListener('unhandledrejection', (evenement) => {
    signaler(evenement.reason, 'promesse')
  })
}
