import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'

const AUCUNE: string[] = []

/**
 * Les lignes que le total du tableau vierge `trame` de l'acheteur oublie, ou compte deux fois. Rien tant que le serveur ne l'a pas dit,
 * et rien s'il n'a pas pu l'ouvrir : le tableau se télécharge et se remplit comme les autres.
 */
export function useTotauxAVerifier(projet: string, trame: string | undefined): string[] {
  const lu = useQuery({
    queryKey: ['totaux-a-verifier', projet, trame],
    queryFn: async () => (await api.get<{ phrases: string[] }>(`/projects/${projet}/tableaux-de-prix/${trame}/totaux`, { timeout: 90_000 })).data.phrases,
    enabled: Boolean(trame),
    staleTime: 60 * 60_000,       // le fichier de l'acheteur ne change pas : un additif en apporte un autre
  })
  return trame && lu.isSuccess ? lu.data : AUCUNE
}
