// « Relire mon mémoire » : le contrat de GET /api/projects/:id/memoire/relecture (services/relecture_memoire.py)
// et les petites règles d'affichage. Contrôle déterministe côté serveur, sans IA.

import type { BlocExigences } from '@/lib/exigencesMemoire'
import type { LongueurMemoire } from '@/lib/longueurMemoire'
import type { SourceFait } from '@/types'

export type TypeLigne = 'sous_critere' | 'piece' | 'a_completer' | 'dtu' | 'longueur'

/** La source d'une ligne dans le dossier : une exigence (le panneau s'y ancre) ou un document et une page cités. */
export type SourceLigne =
  | { type: 'exigence'; id: string }
  | ({ type: 'champ' } & SourceFait)

export interface LigneRelecture {
  type: TypeLigne
  /** Mot positif : « À couvrir », « À vérifier », « À citer », « À compléter », « Hors liste autorisée », « À resserrer ». */
  libelle: string
  texte: string
  /** « preambule » ou « sec-<clé> » : les ancres de l'écran du mémoire ; null = aucune partie (page de garde). */
  ancre: string | null
  section: string | null
  source: SourceLigne | null
  detail: string | null
  nombre?: number
  /** Pour « À compléter » : l'information que la rédaction a nommée, et chaque partie qui l'attend (lib/informationsMemoire.ts). */
  information?: string
  places?: { ancre: string; section: string | null }[]
  /** Route de l'application (ex. « Mon entreprise ») pour une ligne qui ne se corrige pas dans le mémoire. */
  lien?: string
}

/** Un délai, une fréquence ou un taux que le mémoire promet, et que ni le dossier ni l'entreprise ne donnent. */
export interface Engagement {
  texte: string
  ancre: string
  section: string | null
}

export interface ReponseRelecture extends LongueurMemoire {
  lignes: LigneRelecture[]
  nombre: number
  message: string | null
  /** B4 — les exigences de contenu du règlement et le paragraphe qui en parle (lib/exigencesMemoire.ts). */
  exigences?: BlocExigences | null
  engagements?: Engagement[]
}

/** Les points de la liste, et les demandes du règlement dont le mémoire ne parle pas encore. */
export function pointsAReprendre(r: Pick<ReponseRelecture, 'nombre' | 'exigences'>): number {
  return r.nombre + (r.exigences?.a_couvrir ?? 0)
}

/** Le résumé du bouton une fois le contrôle fait. Mots positifs seulement. */
export function resumeRelecture(r: Pick<ReponseRelecture, 'nombre' | 'exigences'> | null | undefined): string {
  if (!r) return 'Relire mon mémoire'
  const points = pointsAReprendre(r)
  if (points === 0) return 'Relu\u00a0: rien à reprendre'
  return `${points} ${points > 1 ? 'points à reprendre' : 'point à reprendre'}`
}

/** La phrase qui ouvre la relecture, après le nombre de points. */
export function suiteRelecture(r: Pick<ReponseRelecture, 'nombre' | 'exigences'>): string {
  return pointsAReprendre(r) > 1 ? 'avant le dépôt, rangés par nature. Chaque point mène à son passage.' : 'avant le dépôt. Il mène à son passage.'
}

/** Remonte au passage du mémoire (ancres de StepMemoire) ; false si l'ancre n'existe pas à l'écran. */
export function allerALAncre(ancre: string | null, doc: Pick<Document, 'getElementById'> = document, comportement: ScrollBehavior = 'smooth'): boolean {
  if (!ancre) return false
  const el = doc.getElementById(ancre)
  if (!el) return false
  el.scrollIntoView({ behavior: comportement, block: 'start' })
  return true
}
