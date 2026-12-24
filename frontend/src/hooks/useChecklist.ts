import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import type { ChecklistItem } from '@/types'

/** La liste des pièces d'un AO : une seule lecture, partagée par Décider, Pièces et le fil des étapes. */
export function useChecklist(id: string, enabled = true) {
  return useQuery({
    queryKey: ['checklist', id],
    queryFn: async () => (await api.get<ChecklistItem[]>(`/projects/${id}/checklist`)).data,
    enabled,
  })
}
