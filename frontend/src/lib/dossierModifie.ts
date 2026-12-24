// L'acheteur modifie souvent son dossier après coup : ce qui a changé depuis l'analyse d'un lot, et en quels mots. Le serveur compare
// les pièces à celles que l'analyse a lues (backend/services/pieces_lues.py) ; ici, pur, sans réseau.
import { enumerer } from '@/lib/depotDossier'
import { lotOuvert } from '@/lib/lotsSuivis'
import type { PieceChangee, Project } from '@/types'

/** Vide : le lot est à jour, ou il n'a pas été analysé. */
export const piecesChangees = (p: Pick<Project, 'selected_lot' | 'depuis_l_analyse'>, lot = lotOuvert(p)): PieceChangee[] =>
  p.depuis_l_analyse?.lots[lot] ?? []

const MOTS: Record<PieceChangee['quoi'], [une: string, plusieurs: string]> = {
  version: ['Nouvelle version', 'Nouvelles versions'],
  ajout: ['Pièce ajoutée', 'Pièces ajoutées'],
  type: ['Pièce reclassée', 'Pièces reclassées'],
  retrait: ['Pièce retirée', 'Pièces retirées'],
}
const NOMS_MAX = 4

/** « Nouvelle version : RC.pdf. Pièces ajoutées : CCAP.pdf et CCTP lot 2.pdf. » */
export function phraseChangements(pieces: readonly PieceChangee[]): string {
  return (Object.keys(MOTS) as PieceChangee['quoi'][]).flatMap((quoi) => {
    const noms = pieces.filter((p) => p.quoi === quoi).map((p) => p.nom)
    if (noms.length === 0) return []
    const dits = noms.length > NOMS_MAX ? [...noms.slice(0, NOMS_MAX - 1), `${noms.length - NOMS_MAX + 1} autres`] : noms
    return [`${MOTS[quoi][noms.length > 1 ? 1 : 0]}\u00a0: ${enumerer(dits)}.`]
  }).join(' ')
}
