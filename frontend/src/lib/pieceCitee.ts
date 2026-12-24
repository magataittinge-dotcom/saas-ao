// Retrouver la pièce du DCE citée comme source d'une exigence (1.16), par la même règle que le serveur (`trouver_piece`,
// backend/services/ancres_projet.py). Jamais de repli sur « le premier document du dossier » : une source
// introuvable est dite introuvable, au lieu d'ouvrir une autre pièce
// présentée comme la source.

import { reunit } from '@/lib/typesPieces'

const NOMS_DU_REGLEMENT = ['rc', 'règlement de consultation', 'reglement de consultation']

export interface PieceDossier {
  type: string
  file_name: string
}

export const PASSAGE_INTROUVABLE = 'Passage introuvable dans le dossier.'

export function trouverPieceCitee<D extends PieceDossier>(
  sourceDocument: string | null | undefined,
  pieces: readonly D[],
): D | null {
  const source = (sourceDocument || '').toLowerCase().trim()
  // L'ancrage écrit le nom du fichier : « Additif au règlement.pdf » n'est pas « règlement.pdf »
  const nommees = pieces.filter((doc) => doc.file_name && source.includes(doc.file_name.toLowerCase()))
  if (nommees.length > 0) return nommees.reduce((a, b) => (b.file_name.length > a.file_name.length ? b : a))
  const base = source.replace(/\s*p\.?\s*\d+/gi, '').trim()
  if (!base) return null

  const additifs = pieces.filter((doc) => doc.type === 'additif' && base.length > 2 && doc.file_name.toLowerCase().startsWith(base))
  const citee = NOMS_DU_REGLEMENT.includes(base) ? 'rc' : base
  return pieces.find((doc) => {
    if (doc.type === 'additif') return false
    const type = doc.type.toLowerCase()
    const nom = doc.file_name.toLowerCase()

    if (base === type) return true
    if (citee === 'rc' && (type === 'rc' || nom.includes('règlement') || nom.includes('reglement') || nom.includes('_rc') || nom.includes(' rc'))) return true
    if (base === 'cctp' && (type === 'cctp' || nom.includes('cctp'))) return true
    if (base === 'ccap' && nom.includes('ccap')) return true
    if (base === 'dpgf' && (type === 'dpgf_template' || nom.includes('dpgf'))) return true
    if ((base === 'ae' || base === "acte d'engagement" || base === 'acte_engagement' || base === 'attri1' || base === 'attri')
        && (type === 'acte_engagement_template' || nom.includes('engagement') || nom.includes('attri'))) return true
    if (base === 'dc1' && nom.includes('dc1')) return true
    if (base === 'dc2' && nom.includes('dc2')) return true
    if (base === 'bpu' && nom.includes('bpu')) return true
    if (base === 'cadre de réponse' && nom.includes('cadre')) return true
    if (base.length > 2 && nom.includes(base)) return true

    return false
  }) ?? pieces.find((doc) => reunit(doc.type, citee))      // le CCAP d'un « CCP.pdf »
    ?? (additifs.length === 1 ? additifs[0] : null)
}
