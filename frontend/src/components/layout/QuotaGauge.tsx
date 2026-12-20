import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import { nomPlan } from '@/lib/offres'
import { cn } from '@/lib/utils'

interface QuotaCounter {
  used: number
  limit: number
}

interface QuotaStatus {
  plan: string
  period_start: string | null
  period_end: string | null
  analyses: QuotaCounter
  memoires: QuotaCounter
  /** D23 : suppression du compte programmée à la fin de la période payée (Paramètres > Compte). */
  suppression_prevue_le?: string | null
}

/** Seuils de COULEURS.md : vert sous 70 % de consommation, ambre de 70 à 90 %, rouge au-delà de 90 %. Le chiffre reste écrit. */
export const SEUIL_AMBRE = 0.7
export const SEUIL_ROUGE = 0.9
export function tonConsommation(part: number): 'vert' | 'ambre' | 'rouge' {
  return part > SEUIL_ROUGE ? 'rouge' : part >= SEUIL_AMBRE ? 'ambre' : 'vert'
}

function teinte(used: number, limit: number): { texte: string; barre: string } {
  const ton = tonConsommation(used / limit)
  return ton === 'rouge' ? { texte: 'text-rouge-ink', barre: 'bg-rouge-mark' }
    : ton === 'ambre' ? { texte: 'text-ambre-ink', barre: 'bg-ambre-mark' }
    : { texte: 'text-vert-ink', barre: 'bg-vert-mark' }
}

/** Unités lues à l'écran : jamais plus que le quota. Après une baisse d'offre, les unités déjà utilisées de la période
 *  restent comptées (elles peuvent dépasser le nouveau quota) : on lit « 30 / 30 », pas « 50 / 30 ». */
const lues = (c: QuotaCounter): number => Math.min(c.used, c.limit)

function CounterRow({ label, counter }: { label: string; counter: QuotaCounter }) {
  const t = teinte(counter.used, Math.max(counter.limit, 1))
  const pct = counter.limit > 0 ? Math.min(100, (counter.used / counter.limit) * 100) : 100
  return (
    <div>
      <div className="flex items-baseline justify-between text-sm text-encre-2">
        <span>{label}</span>
        <span className={cn('tabular-nums', t.texte)}>{lues(counter)} / {counter.limit}</span>
      </div>
      <div className="mt-1 h-1 overflow-hidden rounded-full bg-surface-2">
        <div className={cn('h-full rounded-full transition-[width] duration-pop', t.barre)} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

/** Quota mensuel (mis en cache partagé entre la jauge et la barre d'icônes). */
export function useQuota() {
  return useQuery<QuotaStatus>({
    queryKey: ['billing-quota'],
    queryFn: async () => {
      const { data } = await api.get<QuotaStatus>('/billing/quota')
      return data
    },
    staleTime: 60_000,
    refetchInterval: 120_000,
  })
}

/** Part du quota la plus entamée (0 à 1, plafonnée à 1 au-delà du quota), null tant que le quota n'est pas lu. */
export function partQuota(q: QuotaStatus | undefined): number | null {
  if (!q?.analyses || !q.memoires) return null
  const parts = [q.analyses, q.memoires].map((c) => (c.limit > 0 ? c.used / c.limit : 1))
  return Math.min(1, Math.max(...parts))
}

/** Anneau de quota pour la barre d'icônes : un clic mène à Paramètres › Abonnement. Toutes les offres ont le leur (11/11/2026). */
export function QuotaRond() {
  const { data } = useQuota()
  const part = partQuota(data)
  if (!data?.analyses || !data.memoires || part === null) return null
  // Le chiffre tient DANS l'anneau, jusqu'à « 100% » : anneau de 40 px (trait de 2,5), chiffre en 11 px. À 32 px et 12,5 px,
  // « 100% » (30 px de large) débordait d'un creux de 24 px : l'anneau barrait le « 1 » et le « % » (jury, tour 1, bloquant).
  const R = 16
  const C = 2 * Math.PI * R
  const ton = tonConsommation(part)
  const detail = `Analyses ${lues(data.analyses)} / ${data.analyses.limit} · Mémoires ${lues(data.memoires)} / ${data.memoires.limit}`
  return (
    <Link to="/settings/billing" aria-label={`Abonnement et quota. ${detail}`} title={detail}
      className="relative grid size-11 place-items-center rounded-pilule text-fg-2 transition-colors duration-survol hover:bg-surface-2 hover:text-fg">
      <svg viewBox="0 0 36 36" data-anneau-quota="" className="size-11 -rotate-90" aria-hidden>
        <circle cx="18" cy="18" r={R} fill="none" strokeWidth="2.5" className="stroke-bord-2" />
        <circle cx="18" cy="18" r={R} fill="none" strokeWidth="2.5" strokeLinecap="round"
          strokeDasharray={C} strokeDashoffset={C * (1 - part)}
          className={cn('transition-[stroke-dashoffset] duration-pop ease-survol', ton === 'rouge' ? 'stroke-rouge-mark' : ton === 'ambre' ? 'stroke-ambre-mark' : 'stroke-vert-mark')} />
      </svg>
      <span data-chiffre-quota="" className="absolute text-micro font-semibold leading-none tracking-[-0.02em] text-fg-2">{`${Math.round(part * 100)}\u202f%`}</span>
    </Link>
  )
}

/**
 * Offre et quota mensuel (C17), en pied de barre latérale ; un clic mène à
 * Paramètres › Abonnement. Toutes les offres ont leurs deux compteurs (11/11/2026).
 */
export default function QuotaGauge() {
  const { data } = useQuota()

  if (!data?.analyses || !data.memoires) return null
  const essai = data.plan === 'free'

  return (
    <Link
      to="/settings/billing"
      title="Voir mon abonnement"
      className="block space-y-2 rounded-md px-1.5 py-2.5 transition-colors hover:bg-surface-2"
    >
      <CounterRow label="Analyses" counter={data.analyses} />
      <CounterRow label="Mémoires" counter={data.memoires} />
      <p className="text-xs text-encre-3">
        {essai ? 'Essai gratuit' : `Offre ${nomPlan(data.plan)}`}
        {essai && <span className="text-prusse-700"> · Choisir une offre</span>}
      </p>
    </Link>
  )
}
