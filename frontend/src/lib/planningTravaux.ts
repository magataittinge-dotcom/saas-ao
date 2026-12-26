import { sectionsDuContenu } from '@/lib/memoireSections'

/** Une phase du planning que le mémoire dessine (services/visuels/gantt.py), en semaines : S1 est la première du chantier. */
export interface PhaseTravaux {
  nom: string
  duree_semaines: number
  /** Sans elle, la phase suit la précédente. */
  debut_semaine?: number | null
}

/** Comme services/visuels/limites.py. */
export const PHASES_MAX = 50
export const DUREE_MAX = 260
export const TOTAL_MAX = 520

/** Où le Word et le PDF le dessinent : la première de ces parties que le mémoire garde (services/visuels/assemblage.py). */
export const HOTES_PLANNING = ['partie_c.delai', 'partie_b.respect_planning', 'partie_c.methodologie']

export function partieDuPlanning(contenu: { _plan?: unknown } | null | undefined): string | null {
  const gardees = new Set(sectionsDuContenu(contenu).map((s) => `${s.part}.${s.cle}`))
  return HOTES_PLANNING.find((h) => gardees.has(h)) ?? null
}

export type PhaseDatee = PhaseTravaux & { debut_semaine: number; fin: number }

/** Chaque phase avec sa première et sa dernière semaine. */
export function phasesDatees(phases: readonly PhaseTravaux[]): PhaseDatee[] {
  let fin = 0
  return phases.map((p) => {
    const debut_semaine = p.debut_semaine || fin + 1
    fin = debut_semaine + p.duree_semaines - 1
    return { ...p, debut_semaine, fin }
  })
}

export const dureeTotale = (phases: readonly PhaseTravaux[]): number => Math.max(0, ...phasesDatees(phases).map((p) => p.fin))

/** « 11 phases sur 9 semaines ». */
export function resumePlanning(phases: readonly PhaseTravaux[]): string {
  const [n, semaines] = [phases.length, dureeTotale(phases)]
  return `${n} phase${n > 1 ? 's' : ''} sur ${semaines} semaine${semaines > 1 ? 's' : ''}`
}

/** Les phases rangées avec le mémoire ; ce qui n'en a pas la forme est écarté. */
export function phasesRangees(valeur: unknown): PhaseTravaux[] {
  return Array.isArray(valeur)
    ? (valeur as (PhaseTravaux | null)[]).filter((p): p is PhaseTravaux => typeof p?.nom === 'string' && Number(p.duree_semaines) > 0)
    : []
}

/** Ce qu'il reste à donner avant d'enregistrer ces phases ; null : rien. Une ligne laissée vide ne compte pas. */
export function aCompleterDansLePlanning(phases: readonly PhaseTravaux[]): string | null {
  if (phases.some((p) => !p.nom.trim() !== !p.duree_semaines)) return 'Donnez un nom et une durée à chaque phase.'
  return dureeTotale(phases) > TOTAL_MAX ? `Le planning tient en ${TOTAL_MAX} semaines au plus.` : null
}
