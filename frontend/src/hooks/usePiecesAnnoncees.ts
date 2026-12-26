import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import type { PiecesAnnoncees } from '@/types'

/** Les pièces annoncées par le règlement et non reconnues dans le dépôt. Un dossier modifié périme la réponse (lib/relireAO.ts). */
export function usePiecesAnnoncees(projectId: string, actif = true) {
  return useQuery<PiecesAnnoncees>({
    queryKey: ['pieces-annoncees', projectId],
    queryFn: async () => (await api.get<PiecesAnnoncees>(`/projects/${projectId}/pieces-annoncees`)).data,
    enabled: actif,
    staleTime: 60_000,
  })
}
