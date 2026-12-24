import type { QueryClient } from '@tanstack/react-query'
import { lireProjet } from '@/hooks/useProject'
import { annoncesDeFin, lotOuvert, TOUT_LE_DOSSIER, travaux, type Travail } from '@/lib/lotsSuivis'
import { oublierLeLot } from '@/lib/relireAO'
import { oublierLesSources } from '@/services/sources'
import type { Project } from '@/types'

/**
 * Ce qui change un AO sans que l'écran l'ait demandé. L'interface garde cinq minutes ce qu'elle a lu (main.tsx) ; une analyse en
 * change presque tout (exigences, pièces demandées, dates, points critiques), et l'ouverture d'un autre lot aussi, qu'elle vienne
 * d'ici ou d'un collègue. Les règles sont écrites ici seulement.
 *
 * Vu sur GitHub le 24/12/2026 : l'écran « Décider » s'ouvrait en croyant l'AO au repos, lisait la liste des pièces pendant
 * que le serveur la refaisait, et la gardait. Déposer un formulaire répondait « Cette pièce n'est plus dans la liste ».
 */

let gesteDIci = false

/** L'AO rendu par un geste de cet écran (ouvrir un lot, lancer une analyse) : le lot qui s'ouvre est celui qu'on a demandé. */
export function poserAO(client: QueryClient, ao: Project): void {
  gesteDIci = true
  try { client.setQueryData<Project>(['projects', ao.id], ao) } finally { gesteDIci = false }
}

/** Une analyse ou une rédaction change presque tout ce qui a été lu d'un AO, « Mes AO », l'accueil et la jauge de l'abonnement. */
function perimer(client: QueryClient, id: string, refetchType?: 'none'): void {
  oublierLesSources()
  void client.invalidateQueries({ predicate: ({ queryKey }) => queryKey[0] !== 'projects' && queryKey.includes(id), refetchType })
  void client.invalidateQueries({ queryKey: ['projects'], exact: true })
  void client.invalidateQueries({ queryKey: ['dashboard-stats'] })
  void client.invalidateQueries({ queryKey: ['billing-quota'] })
}

/** Le serveur a dit « lancée » : l'AO est relu avant d'ouvrir l'écran suivant. Une relecture partie avant le lancement ne compte plus,
 *  et rien de ce qui a été lu avant ne reste : courte (un additif seul), l'analyse peut finir sans qu'on l'ait vue en cours. Ce qui
 *  est affiché se relit alors tout de suite ; sinon, à sa fin. */
export async function relireApresLancement(client: QueryClient, id: string): Promise<void> {
  const deLAO = { queryKey: ['projects', id], exact: true }
  await client.cancelQueries(deLAO)
  let enCours = true
  try {
    const ao = await lireProjet(id)
    poserAO(client, ao)
    enCours = Object.keys(travaux(ao)).length > 0
  } catch {
    void client.invalidateQueries(deLAO)     // l'analyse est lancée : l'écran suivant s'ouvre, et le relit
  }
  perimer(client, id, enCours ? 'none' : undefined)
}

/**
 * À chaque lecture d'un AO, posée au démarrage :
 * - un autre lot est ouvert : ce qui a été lu du précédent s'oublie. Ouvert ailleurs, l'écran change sous les yeux : on le dit ;
 * - une analyse ou une rédaction s'est terminée, ou arrêtée : ce qui a été lu de l'AO se relit. Pour un autre lot, on le dit.
 */
export function suivreLesAO(client: QueryClient, annoncer: (message: string, ton?: 'info' | 'succes' | 'attention') => void): () => void {
  const vus = new Map<string, { lot: string; travaux: Record<string, Travail> }>()
  return client.getQueryCache().subscribe((evenement) => {
    const [famille, id, ...suite] = evenement.query.queryKey
    if (evenement.type !== 'updated' || evenement.action.type !== 'success') return
    if (famille !== 'projects' || typeof id !== 'string' || suite.length > 0) return
    const ao = evenement.query.state.data as Project
    const avant = vus.get(id)
    const vu = { lot: lotOuvert(ao), travaux: travaux(ao) }
    vus.set(id, vu)
    if (!avant) return
    const affiche = evenement.query.isActive()     // et non préchargé au survol d'un lien
    if (avant.lot !== vu.lot) {
      oublierLeLot(client, id)
      if (affiche && !gesteDIci) annoncer(`Un autre lot est maintenant ouvert\u00a0: «\u00a0${ao.selected_lot_name ?? TOUT_LE_DOSSIER}\u00a0».`)
    }
    const finis = Object.fromEntries(Object.entries(avant.travaux).filter(([lot, travail]) => vu.travaux[lot] !== travail))
    if (Object.keys(finis).length === 0) return
    perimer(client, id)
    if (affiche) for (const { message, ton } of annoncesDeFin(finis, ao)) annoncer(message, ton)
  })
}
