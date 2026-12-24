import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/services/api'
import { delaiRelecture, etatDesLots, type ReponseRouteLots } from '@/lib/etatLots'
import type { LotsEcartes } from '@/lib/lotsSource'
import { lotUniqueDuDossier, type LotUnique } from '@/lib/lotUnique'
import type { Project } from '@/types'

/**
 * Les lots du dossier, lus sur l'écran de dépôt une fois le dépôt fini, pour savoir s'il n'y en a qu'un. Même route que l'écran
 * Lots, mais en mode `sans_ia` : le dépôt n'appelle JAMAIS l'IA. Si le filet IA des lots se serait déclenché, le serveur répond
 * `ia_necessaire` : pas de carte « un seul lot », le parcours mène à l'écran des lots, qui lance le filet. Clé de lecture à part
 * (`lots-depot`) : ce résultat n'est jamais servi à l'écran des lots.
 * Aucune analyse ne part d'ici. Un dossier modifié périme cette réponse avec tout ce qui dépend de l'AO (`dossierModifie`,
 * routes/project/StepUpload.tsx).
 */
export function useLotsDuDepot(project: Project, actif: boolean): { lotUnique: LotUnique | null; ecartes: LotsEcartes | null } {
  const queryClient = useQueryClient()
  const { data } = useQuery({
    queryKey: ['projects', project.id, 'lots-depot'],
    enabled: actif,
    queryFn: async () => {
      const { data: reponse } = await api.get<ReponseRouteLots>(`/projects/${project.id}/lots`, { params: { sans_ia: 1 } })
      const etat = etatDesLots(reponse)
      if (etat.etat !== 'en-cours') queryClient.invalidateQueries({ queryKey: ['projects', project.id], exact: true })
      return etat
    },
    refetchInterval: (q) => delaiRelecture(q.state.data),
  })
  if (!actif || data?.etat !== 'trouves') return { lotUnique: null, ecartes: null }
  return { lotUnique: lotUniqueDuDossier(project, data.lots), ecartes: data.ecartes }
}
