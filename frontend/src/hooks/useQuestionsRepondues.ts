import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import type { QuestionRepondue } from '@/types'

/** Les questions préparées auxquelles l’acheteur a déjà répondu. Un dossier modifié périme la réponse (lib/relireAO.ts). */
export function useQuestionsRepondues(projectId: string, actif: boolean) {
  return useQuery<QuestionRepondue[]>({
    queryKey: ['questions-repondues', projectId],
    queryFn: async () => (await api.get<QuestionRepondue[]>(`/projects/${projectId}/questions-repondues`)).data,
    enabled: actif,
    staleTime: 60_000,
  })
}
