import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import type { TableauPropose } from '@/types'

/**
 * Le tableau de prix que Synorix prépare pour la ligne `ligne`, quand le dossier n'a pas de trame. Rien tant que le serveur ne l'a pas
 * dit, et rien s'il n'a pas pu : la ligne demande alors la trame, comme avant.
 */
export function useTableauPropose(projet: string, ligne: string | undefined): TableauPropose | undefined {
  const lu = useQuery({
    queryKey: ['tableau-propose', projet, ligne],
    queryFn: async () => (await api.get<TableauPropose>(`/projects/${projet}/checklist/${ligne}/tableau-vierge/apercu`, { timeout: 90_000 })).data,
    enabled: Boolean(ligne),
    staleTime: 60_000,
  })
  return ligne && lu.isSuccess ? lu.data : undefined
}
