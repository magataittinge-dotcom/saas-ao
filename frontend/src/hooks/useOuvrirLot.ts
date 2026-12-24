import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '@/services/api'
import { ETAPES_AO } from '@/lib/adresseSure'
import { poserAO } from '@/lib/analyseEnCours'
import { TOUS } from '@/lib/choixLots'
import { actionEtape } from '@/lib/intelligence/action'
import { etapeAffichee } from '@/lib/mesAO'
import type { Project } from '@/types'

/** L'écran où s'ouvre un lot : celui qu'on regarde s'il en est déjà là, sinon celui de sa prochaine action. Le dépôt et les lots
 *  sont ceux du dossier : on les quitte pour le lot. */
export function ecranDuLot(ecran: string, ao: Project): string {
  const rang = ETAPES_AO.findIndex((e) => e === ecran) + 1
  return rang > 2 && rang <= etapeAffichee(ao) ? ecran : actionEtape(ao).segment
}

/** Ouvre un lot déjà commencé, sans l'analyser de nouveau : il devient celui que montrent tous les écrans, pour toute l'entreprise. */
export function useOuvrirLot(project: Pick<Project, 'id'>) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const ecran = useLocation().pathname.split('/')[3] ?? ''
  return useMutation({
    mutationFn: async (lot: string) =>
      (await api.post<Project>(`/projects/${project.id}/lots/select`, { lot_id: lot === TOUS ? null : lot })).data,
    onSuccess: (ao) => {
      poserAO(client, ao)
      const suivant = ecranDuLot(ecran, ao)
      if (suivant !== ecran) navigate(`/projects/${ao.id}/${suivant}`)
    },
  })
}
