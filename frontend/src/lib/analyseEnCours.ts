import type { QueryClient } from '@tanstack/react-query'
import type { Project } from '@/types'

/**
 * Ce qu'une analyse change à l'écran. L'interface garde cinq minutes ce qu'elle a lu d'un AO (main.tsx) ; une analyse en
 * change presque tout : exigences, pièces demandées, dates, points critiques. Deux règles, écrites ici seulement.
 *
 * Vu sur GitHub le 24/12/2026 : l'écran « Décider » s'ouvrait en croyant l'AO au repos, lisait la liste des pièces pendant
 * que le serveur la refaisait, et la gardait. Déposer un formulaire répondait « Cette pièce n'est plus dans la liste ».
 */

/** 1. Le serveur a dit « lancée » : l'AO est « en analyse » pour tous les écrans, sans attendre qu'il soit relu. */
export function marquerEnAnalyse(client: QueryClient, id: string): void {
  client.setQueryData<Project>(['projects', id], (ao) => ao && { ...ao, processing_status: 'analyzing' })
  void client.invalidateQueries({ queryKey: ['projects', id] })
}

/** 2. Un AO relu n'est plus « en analyse » (finie ou en échec) : tout ce qui a été lu de lui est relu. Posée au démarrage. */
export function relireApresAnalyse(client: QueryClient): () => void {
  const enAnalyse = new Set<unknown>()
  return client.getQueryCache().subscribe(({ type, query }) => {
    const [famille, id, ...suite] = query.queryKey
    if (type !== 'updated' || famille !== 'projects' || id === undefined || suite.length > 0) return
    const statut = (query.state.data as Project | undefined)?.processing_status
    if (statut === 'analyzing') enAnalyse.add(id)
    else if (enAnalyse.delete(id)) {
      void client.invalidateQueries({ predicate: ({ queryKey }) => queryKey[0] !== 'projects' && queryKey.includes(id) })
      void client.invalidateQueries({ queryKey: ['projects'], exact: true })
      void client.invalidateQueries({ queryKey: ['dashboard-stats'] })
    }
  })
}
