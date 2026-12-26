// Le cadre de mémoire que l'acheteur donne à remplir : le serveur y écrit le mémoire (services/cadre_acheteur.py), ou dit pourquoi il ne
// l'a pas fait ; ici, seulement les mots.
import { api } from '@/services/api'

export interface CadreAcheteur {
  /** Le nom du fichier de l'acheteur. */
  document: string
  rempli: boolean
  /** « choix » : l'entreprise garde la mise en page habituelle. Les autres : Synorix n'a pas pu écrire dans ce fichier. */
  raison: 'choix' | 'format' | 'titres' | 'ouverture' | null
}

/** Relue avec le détail de l'export (même début de clé) ; la première fois, un ancien Word demande trois secondes au serveur. */
export const lectureCadre = (id: string, params?: { lot: string }) => ({
  queryKey: ['export-detail', id, 'cadre', params?.lot ?? null],
  queryFn: async () => (await api.get<CadreAcheteur | null>(`/projects/${id}/memoire/cadre`, { params })).data,
})

const SUITE = 'Le mémoire en suit le plan, sans y être écrit\u00a0: vérifiez dans le règlement s’il faut aussi rendre ce fichier rempli.'

/** Où est écrit le mémoire, le fichier de l'acheteur toujours nommé. */
export function phraseCadre({ document, rempli, raison }: CadreAcheteur): string {
  if (rempli) return `Écrit dans le cadre de l’acheteur, «\u00a0${document}\u00a0».`
  switch (raison) {
    case 'choix': return `Dans la mise en page habituelle, comme vous l’avez choisi. L’acheteur donne un cadre à remplir, «\u00a0${document}\u00a0».`
    case 'format': return `L’acheteur donne un cadre à remplir, «\u00a0${document}\u00a0», qui n’est pas un fichier Word. ${SUITE}`
    case 'titres': return `Synorix n’a pas retrouvé la place de chaque partie dans le cadre de l’acheteur, «\u00a0${document}\u00a0». ${SUITE}`
    default: return `Le cadre de l’acheteur, «\u00a0${document}\u00a0», ne s’ouvre pas. ${SUITE}`
  }
}
