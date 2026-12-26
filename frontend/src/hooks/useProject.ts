import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/services/api'
import { pourLeLot, travaux } from '@/lib/lotsSuivis'
import type { Project } from '@/types'

/** Tous les AO, relus sur chaque page : sans les textes du dossier (backend/schemas/project.py, `ProjetDeLaListe`), que `useProject` donne. */
export function useProjects() {
  return useQuery({
    queryKey: ['projects'],
    queryFn: async () => {
      const { data } = await api.get<Project[]>('/projects')
      return data
    },
  })
}

/** Un AO (GET /projects/:id) : la même lecture pour la page et pour son préchargement (lib/prechargementAO.ts). */
export async function lireProjet(id: string): Promise<Project> {
  const { data } = await api.get<Project>(`/projects/${id}`)
  return data
}

/** L'AO de la page. Il change sans elle : un collègue y ouvre un autre lot, une analyse ou une rédaction s'y termine, une pièce ajoutée
 *  finit d'être lue (ce que ces changements font oublier ou relire : lib/analyseEnCours.ts). */
export function useProject(id: string) {
  return useQuery({
    queryKey: ['projects', id],
    queryFn: () => lireProjet(id),
    enabled: !!id,
    staleTime: 30_000,
    refetchOnWindowFocus: 'always',
    refetchInterval: ({ state: { data } }) => (data && (Object.keys(travaux(data)).length > 0 || data.depuis_l_analyse?.en_lecture) ? 5_000 : false),
  })
}

export function useCreateProject() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async (payload: {
      name: string
      maitre_ouvrage?: string
      deadline?: string
    }) => {
      const { data } = await api.post<Project>('/projects', payload)
      return data
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['projects'] })
    },
  })
}

/** Ce qui se calcule depuis la date de remise : la fiche de décision, le rétro-planning, le dernier jour des questions. */
const LECTURES_DE_LA_REMISE = ['projects', 'synorix-score', 'retroplanning', 'date-questions']

/** Enregistre la date de remise d'un AO, et relit tout ce qui en dépend. */
export function useChangerRemise(id: string) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async ({ date, heure }: { date: string; heure: string | null }) => {
      const { data } = await api.patch<Project>(`/projects/${id}`, { deadline: date, deadline_heure: heure })
      return data
    },
    onSuccess: (projet) => {
      queryClient.setQueryData(['projects', id], projet)
      for (const cle of LECTURES_DE_LA_REMISE) void queryClient.invalidateQueries({ queryKey: [cle] })
    },
  })
}

export function useCompleteStep(project: Pick<Project, 'id' | 'selected_lot'>) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async (step: number) => {
      const { data } = await api.post<Project>(`/projects/${project.id}/complete-step/${step}`, undefined, { params: pourLeLot(project) })
      return data
    },
    onSuccess: (updatedProject) => {
      queryClient.setQueryData(['projects', project.id], updatedProject)
      queryClient.invalidateQueries({ queryKey: ['projects'] })
    },
  })
}
