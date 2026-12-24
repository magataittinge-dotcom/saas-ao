import type { Query, QueryClient } from '@tanstack/react-query'
import { oublierLesSources } from '@/services/sources'

/**
 * Le dossier d'un AO a changé : une pièce déposée, retirée ou retypée, un formulaire rempli, un tableau de prix. L'interface garde
 * cinq minutes ce qu'elle a lu (main.tsx) ; la liste des pièces, le dossier à déposer, la fiche de décision et l'échéancier en
 * dépendent tous. Une seule règle, pour qu'aucun écran n'en oublie un : ce qui est affiché se relit tout de suite, le reste à sa
 * prochaine ouverture.
 */
export async function relireAO(client: QueryClient, id: string): Promise<void> {
  oublierLesSources()
  const deLAO = (detail: boolean) => ({ predicate: ({ queryKey }: Query) => queryKey.includes(id) && queryKey.length > 2 === detail })
  void client.invalidateQueries({ queryKey: ['projects'], exact: true, refetchType: 'none' })   // « Mes AO » compte les pièces prêtes
  void client.invalidateQueries(deLAO(true))      // le contrôle des fichiers, les lots : ils finissent de leur côté
  await client.invalidateQueries(deLAO(false))
}

/** Le coffre-fort a changé (une pièce rangée, datée, supprimée) : sa liste, mais aussi l'accueil et les pièces de chaque AO, qui en
 *  disent l'état. */
export function relireCoffre(client: QueryClient): Promise<void> {
  void client.invalidateQueries({ queryKey: ['projects'], exact: true, refetchType: 'none' })
  return client.invalidateQueries({ predicate: ({ queryKey }) => ['documents', 'checklist', 'export-detail', 'dashboard-stats'].includes(String(queryKey[0])) })
}

/** Les mêmes pour tous les lots : l'AO, la liste de ses lots, les fichiers de son dossier. */
const COMMUNES = ['projects', 'project-documents']

/** Un autre lot est ouvert : ce qui a été lu parlait du précédent. Rien n'en reparaît, même le temps de relire. */
export function oublierLeLot(client: QueryClient, id: string): void {
  void client.invalidateQueries({ queryKey: ['projects'], exact: true, refetchType: 'none' })
  void client.resetQueries({ predicate: ({ queryKey }) => !COMMUNES.includes(String(queryKey[0])) && queryKey.includes(id) })
}
