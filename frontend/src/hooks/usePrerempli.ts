import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import type { FormulairePrerempli } from '@/types'

const RIEN: FormulairePrerempli = { remplis: [], a_renseigner: [] }

/**
 * Ce que Synorix écrit d'avance dans le formulaire Word `trame` de l'acheteur. Rien tant que le serveur ne l'a pas dit, et rien s'il
 * n'a pas pu l'ouvrir : la ligne propose alors la trame telle quelle. Relu à chaque ouverture de l'écran, « Mon entreprise » a pu changer.
 */
export function usePrerempli(projet: string, trame: string | undefined): FormulairePrerempli & { lu: boolean } {
  const lu = useQuery({
    queryKey: ['formulaire-prerempli', projet, trame],
    queryFn: async () => (await api.get<FormulairePrerempli>(`/projects/${projet}/formulaires/${trame}/apercu`, { timeout: 90_000 })).data,
    enabled: Boolean(trame),
    staleTime: 0,
  })
  return trame && lu.isSuccess ? { ...lu.data, lu: true } : { ...RIEN, lu: false }
}
