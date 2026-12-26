// Le cadre de mémoire que l'acheteur donne à remplir : le serveur y écrit le mémoire (services/cadre_acheteur.py), ou dit pourquoi il ne
// l'a pas fait ; ici, seulement les mots.
import { api } from '@/services/api'

export interface CadreAcheteur {
  /** Les fichiers de l'acheteur : un, ou un par critère. Non remplis : seulement celui qui l'empêche. */
  documents: string[]
  rempli: boolean
  /** « choix » : l'entreprise garde la mise en page habituelle. Les autres : Synorix n'a pas pu écrire dans ce fichier. */
  raison: 'choix' | 'format' | 'titres' | 'ouverture' | null
  /** Les places que Synorix y laisse, avec les mots de l'acheteur. */
  a_completer: string[]
}

/** Relue avec le détail de l'export (même début de clé) ; la première fois, un ancien Word demande trois secondes au serveur. */
export const lectureCadre = (id: string, params?: { lot: string }) => ({
  queryKey: ['export-detail', id, 'cadre', params?.lot ?? null],
  queryFn: async () => (await api.get<CadreAcheteur | null>(`/projects/${id}/memoire/cadre`, { params })).data,
})

const SUITE = 'Le mémoire en suit le plan, sans y être écrit\u00a0: vérifiez dans le règlement s’il faut aussi rendre ce fichier rempli.'

const cites = (noms: string[]) => noms.map((nom) => `«\u00a0${nom}\u00a0»`)

const enumeres = (noms: string[]) => cites(noms).join(' et ')

/** Où est écrit le mémoire, le fichier de l'acheteur toujours nommé. */
export function phraseCadre({ documents, rempli, raison }: CadreAcheteur): string {
  const noms = enumeres(documents)
  const plusieurs = documents.length > 1
  if (rempli) return plusieurs ? `Écrit dans les ${documents.length} cadres de l’acheteur, chacun avec ses chapitres\u00a0: ${noms}.` : `Écrit dans le cadre de l’acheteur, ${noms}.`
  switch (raison) {
    case 'choix': return `Dans la mise en page habituelle, comme vous l’avez choisi. L’acheteur donne ${plusieurs ? `${documents.length} cadres` : 'un cadre'} à remplir, ${noms}.`
    case 'format': return `L’acheteur donne un cadre à remplir, ${noms}, qui n’est pas un fichier Word. ${SUITE}`
    case 'titres': return `Synorix n’a pas retrouvé la place de chaque partie dans le cadre de l’acheteur, ${noms}. ${SUITE}`
    default: return `Le cadre de l’acheteur, ${noms}, ne s’ouvre pas. ${SUITE}`
  }
}

/** Avant la rédaction, sur la ligne du mémoire : les fichiers de l'acheteur qui le recevront ; null : aucun. */
export function phraseCadresAVenir(noms: string[] | undefined): string | null {
  if (!noms?.length) return null
  return noms.length > 1 ? `Synorix l’écrit dans les ${noms.length} cadres de l’acheteur\u00a0: ${enumeres(noms)}.` : `Synorix l’écrit dans le cadre de l’acheteur, ${cites(noms)[0]}.`
}

const RESTES_CITES = 3

/** Ce que l'entreprise y écrira elle-même, dans Word ; null : rien. */
export function resteDuCadre({ a_completer: restes }: CadreAcheteur): string | null {
  if (restes.length === 0) return null
  const autres = restes.length - RESTES_CITES
  return `À compléter dans Word\u00a0: ${cites(restes.slice(0, RESTES_CITES)).join(', ')}${autres > 0 ? ` et ${autres} ${autres > 1 ? 'autres' : 'autre'}` : ''}`
}

/** Le mémoire n'est pas prêt : le cadre n'a pas pu être rempli, ou il y reste une place. */
export const cadreAVerifier = (cadre: CadreAcheteur | null | undefined): boolean =>
  Boolean(cadre && ((!cadre.rempli && cadre.raison !== 'choix') || cadre.a_completer.length > 0))
