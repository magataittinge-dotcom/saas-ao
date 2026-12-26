// Ce que le mémoire attend encore de l'entreprise (« suppléant du chef de chantier ») et ce qu'elle y répond : POST
// /api/projects/:id/memoire/informations (services/informations_memoire.py). Une réponse prend la place de tous ses passages.

import type { LigneRelecture } from '@/lib/relectureMemoire'

/** Une ligne « À compléter » dont la rédaction a nommé l'information. */
export type InformationDemandee = LigneRelecture & { information: string; places: { ancre: string; section: string | null }[] }

/** Par information, le texte saisi. */
export type Reponses = Record<string, string>

export const estDemandee = (l: LigneRelecture): l is InformationDemandee => Boolean(l.information)

/** Les réponses prêtes à partir : remplies, et encore demandées par le mémoire. */
export const reponsesDonnees = (informations: readonly InformationDemandee[], reponses: Reponses): { information: string; texte: string }[] =>
  informations.map((l) => ({ information: l.information, texte: (reponses[l.information] ?? '').trim() })).filter((r) => r.texte)

/** Ce qui vient de se faire, en une phrase. Aucun passage : le texte a changé entre-temps, dans l'éditeur ou un autre onglet. */
export function phraseReport({ informations, passages }: { informations: number; passages: number }): string {
  if (passages === 0) return 'Le mémoire ne demande plus ces informations. La liste est à jour.'
  const reponses = informations > 1 ? `${informations} réponses reportées` : 'Réponse reportée'
  return `${reponses} dans ${passages > 1 ? `${passages} passages` : '1 passage'} du mémoire.`
}
