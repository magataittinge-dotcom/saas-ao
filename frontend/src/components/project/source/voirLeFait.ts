import { ouvrirOngletExterne } from '@/lib/adresseSure'
import type { ProjectDocument, SourceFait } from '@/types'
import type { SelectionSource } from './PanneauSource'

/** « Voir dans le dossier » pour un fait du marché : son passage s'ouvre dans le panneau. Faux : sa pièce n'est plus au dossier (1.16),
 *  et l'écran le dit. `pieces` pas encore lues : le serveur tranche. */
export function voirLeFait(
  projetId: string, source: SourceFait, pieces: readonly ProjectDocument[] | undefined, montrer: (selection: SelectionSource) => void,
): boolean {
  const piece = pieces?.find((p) => p.file_name === source.document)
  if (pieces && !piece) return false
  if (piece?.file_url.startsWith('http')) ouvrirOngletExterne(piece.file_url)
  else montrer({ type: 'fait', projetId, source, nombrePages: piece?.page_count })
  return true
}
