// Choix du lot à analyser. Un AO à plusieurs lots n'a aucun choix par défaut : lancer
// l'ensemble coûte une analyse par lot, c'est une décision explicite du patron.
// Un AO à lot unique (ou sans lot) garde « l'ensemble du dossier » par défaut.

export const TOUS = 'all'

/** `lotRetenu` : le lot ouvert, ou « l'ensemble » quand c'est lui que l'entreprise a déjà lancé (lib/lotsSuivis.ts, lotRetenu).
 *  `seulConsulte` : le seul des lots de l'opération que cette consultation attribue (« relance du lot 5 »). */
export function choixParDefaut(lotRetenu: string | null | undefined, nbLots: number, seulConsulte?: string | null): Set<string> {
  const coche = lotRetenu || seulConsulte
  if (coche) return new Set([coche])
  return nbLots >= 2 ? new Set() : new Set([TOUS])
}

/** Cliquer une carte : « tous les lots » est exclusif ; retirer le dernier lot ne laisse rien de choisi (plusieurs lots). */
export function basculerLot(choix: ReadonlySet<string>, lotId: string, nbLots: number): Set<string> {
  if (lotId === TOUS) return new Set([TOUS])
  const suivant = new Set(choix)
  suivant.delete(TOUS)
  if (suivant.has(lotId)) suivant.delete(lotId)
  else suivant.add(lotId)
  if (suivant.size === 0 && nbLots < 2) return new Set([TOUS])
  return suivant
}

export function peutLancer(choix: ReadonlySet<string>): boolean {
  return choix.size > 0
}

/** Un seul choix, un lot déjà commencé ou tout le dossier déjà lu (`ouvrables`, lib/lotsSuivis.ts) : il se rouvre sans être relu,
 *  donc sans unité. Plusieurs lots cochés ou un lot jamais lu : c'est une vraie analyse (null). */
export function lotAOuvrir(choix: ReadonlySet<string>, ouvrables: readonly string[]): string | null {
  const [lot, ...autres] = choix
  return lot !== undefined && autres.length === 0 && ouvrables.includes(lot) ? lot : null
}
