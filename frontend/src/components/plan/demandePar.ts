import type { SourceEtat } from '@/components/etape/EtatElement'
import type { DemandePlan, SourcePlan } from '@/lib/planMemoire'
import { pourcent } from '@/lib/utils'
import { libelleSource } from './FichePartie'

/**
 * Qui demande cette partie : le cadre de mémoire de l'acheteur, le règlement de la consultation ou le cahier des clauses
 * techniques (CCTP), lus dans le nom de la pièce d'où vient l'annonce. Quand le nom ne dit rien, « le dossier » : on n'affirme
 * que ce qu'on sait.
 */
export function demandePar(source: SourcePlan | null | undefined): string {
  if (source?.type === 'cadre') return 'Demandé par le cadre de mémoire de l’acheteur'
  const nom = (source?.document ?? '').toLowerCase()
  if (/cctp|clauses?\s+techniques?/.test(nom)) return 'Demandé par le cahier des clauses techniques (CCTP)'
  if (/(^|[^a-z0-9])rc([^a-z0-9]|$)|r[eè]glement/.test(nom)) return 'Demandé par le règlement de la consultation'
  return 'Demandé par le dossier'
}

/**
 * La ligne « Demandé par… » d'un chapitre ou d'une partie, avec sa source ; pour un sous-critère noté, son poids. `citee` : la pièce qui
 * donne le plan, nommée en tête de l'écran. Ses rubriques ne la redisent pas l'une après l'autre : le lien vers le passage suffit.
 */
export function ligneDemande(
  { source, poids }: Pick<DemandePlan, 'source' | 'poids'>, onVoir: (source: SourcePlan) => void, citee?: string | null,
): { texte: string; source: SourceEtat } {
  const voir = source.document ? () => onVoir(source) : undefined
  if (source.type === 'critere') {
    return { texte: poids == null ? 'Noté par le règlement' : `Pèse ${pourcent(poids)} de la note`, source: { libelle: null, onVoir: voir } }
  }
  if (citee && source.document === citee) return { texte: 'Demandé par l’acheteur', source: { libelle: null, onVoir: voir } }
  return { texte: demandePar(source), source: { libelle: libelleSource(source), onVoir: voir } }
}
