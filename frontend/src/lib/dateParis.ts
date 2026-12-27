/**
 * La mise en forme des dates et heures de Synorix : toujours à l'heure de Paris, quel que soit le fuseau de l'ordinateur
 * ou du serveur (recette du 4/11 : « Plan validé le 3 novembre » affiché à 0 h 05 le 4, heure de Paris).
 *
 * Le serveur envoie des dates SANS fuseau (« 2026-11-03T23:30:00 »), toujours en UTC : `new Date(...)` les lirait à l'heure
 * locale. `lireDate` les prend pour de l'UTC ; une date seule (« 2026-11-03 ») reste le jour écrit.
 */
const FUSEAU = 'Europe/Paris'

/** Une date du serveur, lue en UTC quand elle n'a pas de fuseau ; null si elle est illisible. */
export function lireDate(valeur: string | Date | null | undefined): Date | null {
  if (!valeur) return null
  if (valeur instanceof Date) return Number.isNaN(valeur.getTime()) ? null : valeur
  const brut = valeur.trim()
  const sansFuseau = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(brut)
  const d = new Date(sansFuseau ? `${brut}Z` : brut)
  return Number.isNaN(d.getTime()) ? null : d
}

/** « 1 juillet » s'écrit « 1er juillet » : le premier du mois est un ordinal, et la mise en forme du navigateur ne le sait pas. */
export const premierDuMois = (jour: string): string =>
  jour.replace(/(^|\s)1(\s)(?=(?:janv|févr|mars|avr|mai|juin|juil|août|sept|oct|nov|déc))/g, '$11er$2')

const MOIS_COURTS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.']

function partiesParis(d: Date, options: Intl.DateTimeFormatOptions): Record<string, string> {
  const parts = new Intl.DateTimeFormat('fr-FR', { timeZone: FUSEAU, ...options }).formatToParts(d)
  return Object.fromEntries(parts.map((p) => [p.type, p.value]))
}

/** « 4 nov. » (à l'heure de Paris) ; chaîne vide si la date est illisible. */
export function jourCourtParis(valeur: string | Date | null | undefined): string {
  const d = lireDate(valeur)
  if (!d) return ''
  const p = partiesParis(d, { day: 'numeric', month: 'numeric' })
  return premierDuMois(`${Number(p.day)} ${MOIS_COURTS[Number(p.month) - 1]}`)
}

/** « 4 novembre » (à l'heure de Paris) ; chaîne vide si la date est illisible. */
export function jourLongParis(valeur: string | Date | null | undefined): string {
  const d = lireDate(valeur)
  if (!d) return ''
  return premierDuMois(new Intl.DateTimeFormat('fr-FR', { timeZone: FUSEAU, day: 'numeric', month: 'long' }).format(d))
}

/** « 14:05 » (à l'heure de Paris) ; chaîne vide si la date est illisible. */
export function heureParis(valeur: string | Date | null | undefined): string {
  const d = lireDate(valeur)
  if (!d) return ''
  return new Intl.DateTimeFormat('fr-FR', { timeZone: FUSEAU, hour: '2-digit', minute: '2-digit' }).format(d)
}

/** « 2026-11-09 » : le jour qu'il est à Paris, à comparer aux jours du dossier. */
export function jourIsoParis(valeur: Date = new Date()): string {
  const p = partiesParis(valeur, { year: 'numeric', month: '2-digit', day: '2-digit' })
  return `${p.year}-${p.month}-${p.day}`
}

/** « Lundi 9 novembre 2026 » (à l'heure de Paris, majuscule initiale) : la ligne du jour de l'accueil. */
export function dateDuJourParis(valeur: string | Date = new Date()): string {
  const d = lireDate(valeur)
  if (!d) return ''
  const t = premierDuMois(new Intl.DateTimeFormat('fr-FR', { timeZone: FUSEAU, weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }).format(d))
  return t.charAt(0).toLocaleUpperCase('fr-FR') + t.slice(1)
}
