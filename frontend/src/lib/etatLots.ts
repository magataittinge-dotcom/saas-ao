// Ce que répond la route des lots (backend/routers/projects.py, `detect_lots`), compris de la même façon par l'écran de dépôt et
// par celui des lots. Pur, sans réseau.
import type { LotsEcartes } from '@/lib/lotsSource'
import type { LotOption } from '@/types'

export interface ReponseRouteLots {
  lots?: LotOption[]
  ecartes?: LotsEcartes | null
  ia_necessaire?: boolean
  status?: string
  progress?: number
  detail?: string
}

export type EtatLots =
  | { etat: 'trouves'; lots: LotOption[]; ecartes: LotsEcartes | null }
  /** Le serveur lit encore les pièces, cherche les lots, ou finit un autre travail sur cet AO : `activite` dit lequel. */
  | { etat: 'en-cours'; activite: string; avancement: number; phrase: string }
  /** Écran de dépôt seulement : les lots se chercheront avec l'IA, à l'écran des lots. */
  | { etat: 'ia-necessaire' }
  /** La recherche s'est arrêtée : le serveur le redit jusqu'à un nouvel essai demandé (`reessayer`) ou un dossier modifié. */
  | { etat: 'echec' }

export function etatDesLots(r: ReponseRouteLots): EtatLots {
  if (r.ia_necessaire) return { etat: 'ia-necessaire' }
  if (r.lots) return { etat: 'trouves', lots: r.lots, ecartes: r.ecartes ?? null }
  if (r.status === 'error') return { etat: 'echec' }
  return { etat: 'en-cours', activite: r.status ?? '', avancement: r.progress ?? 0, phrase: r.detail || 'Synorix cherche les lots du dossier…' }
}

/** La recherche vient de finir : elle a rangé « E03_CCTP » ou « DPGF 05 » dans leur lot, les pièces chargées avant sont à relire. */
export const rechercheFinie = (avant: EtatLots | undefined, apres: EtatLots): boolean => avant?.etat === 'en-cours' && apres.etat !== 'en-cours'

/** Tant que les lots ne sont pas là, l'écran relit la route : c'est cette demande qui lance la recherche une fois les pièces lues. */
export const delaiRelecture = (e: EtatLots | undefined): number | false => (e?.etat === 'en-cours' ? 2000 : false)

/**
 * Les lots que l'écran des lots affiche. Sans réponse (en chargement, réseau en panne) : ceux gardés dans l'AO. Dès que le
 * serveur a répondu autre chose qu'une liste, celle de l'AO est l'ancienne ; reprise comme liste de départ de l'écran, elle ne
 * serait plus remplacée.
 */
export function lotsAAfficher(e: EtatLots | undefined, lotsDuProjet: LotOption[] | null | undefined): LotOption[] {
  if (!e) return lotsDuProjet ?? []
  return e.etat === 'trouves' ? e.lots : []
}
