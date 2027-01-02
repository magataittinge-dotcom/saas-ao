import { useQuery } from '@tanstack/react-query'
import { ExternalLink, HelpCircle } from 'lucide-react'
import type { RemiseLue } from '@/lib/carteAO'
import { premierDuMois } from '@/lib/dateParis'
import type { ChampFormeMarche } from '@/lib/formeMarche'
import type { ChampInsertion } from '@/lib/insertionSociale'
import type { ChampPrestations } from '@/lib/prestationsSupplementaires'
import type { ChampNegociation, ChampTranches, ChampVariantes } from '@/lib/resumeAO'
import type { ChampUsageIA } from '@/lib/usageIA'
import { api } from '@/services/api'
import type { CritereJugement, SourceFait, VisiteLue } from '@/types'

// ── Types (miroir de services/critical_fields.py) ────────────────────────────

interface Field<T> {
  value: T | null
  source: SourceFait | null
}

export interface CriticalFieldsPayload {
  lot: string | null
  fields: {
    date_limite_remise: Field<RemiseLue>
    date_limite_questions: Field<string>
    visite_site: Field<VisiteLue>
    criteres: Field<CritereJugement[]>
    penalites: Field<{ retard: string | null; plafond: string | null }>
    delai_execution: Field<string>
    validite_offres?: Field<string>
    usage_ia?: ChampUsageIA
    signature_offre?: Field<'electronique' | 'signee'>
    forme_marche?: ChampFormeMarche
    prestations_supplementaires?: ChampPrestations
    options?: ChampPrestations
    variantes_exigees?: ChampPrestations
    variantes?: ChampVariantes
    negociation?: ChampNegociation
    tranches_optionnelles?: ChampTranches
    insertion?: ChampInsertion
  }
}

interface Props {
  projectId: string
  onOpenSource: (source: SourceFait) => void
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function formatFr(iso: string): string {
  const d = new Date(iso)
  if (isNaN(d.getTime())) return iso
  return premierDuMois(d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' }))
}

function SourceLink({ source, onOpen }: { source: SourceFait | null; onOpen: (s: SourceFait) => void }) {
  if (!source) return null
  return (
    <button
      onClick={() => onOpen(source)}
      title={`Voir la source — ${source.document}`}
      className="cible-libre cible-etendue rounded p-0.5 align-middle transition-colors"
      style={{ color: 'var(--text-3)' }}
    >
      <ExternalLink size={11} />
    </button>
  )
}

/** Tuile bento : un fait du marché, un label micro, une valeur nette.
 *  `wide` = double largeur pour les contenus bavards (bento asymétrique). */
function Tile({ icon, label, accent, wide, children }: {
  icon: React.ReactNode
  label: string
  accent?: string
  wide?: boolean
  children: React.ReactNode
}) {
  return (
    <div className={`glass-card top-lit px-4 py-3 ${wide ? 'sm:col-span-2' : ''}`}>
      <p className="microlabel mb-1.5 flex items-center gap-1.5">
        <span style={{ color: accent ?? 'var(--text-3)' }}>{icon}</span>
        {label}
      </p>
      <div className="text-[15px] font-semibold leading-snug" style={{ color: accent ?? 'var(--text-1)' }}>
        {children}
      </div>
    </div>
  )
}

/**
 * C5 — les faits du marché que la carte « L'AO en 30 secondes » ne dit pas :
 * la date limite des questions. La remise, la visite, le délai et les critères ne sont dits
 * qu'une fois, dans la carte (R12) ; les pénalités de retard qu'une fois, dans le bloc
 * « Trésorerie du marché » (V3). Chaque champ garde
 * sa source cliquable ; un champ absent du DCE est absent de la grille.
 */
export function CriticalBannerVue({ data, onOpenSource }: { data: CriticalFieldsPayload; onOpenSource: (s: SourceFait) => void }) {
  const f = data.fields

  const tiles: React.ReactNode[] = []

  if (f.date_limite_questions.value) {
    tiles.push(
      <Tile key="questions" icon={<HelpCircle size={13} />} label="Questions jusqu’au">
        {formatFr(f.date_limite_questions.value)}
        {' '}<SourceLink source={f.date_limite_questions.source} onOpen={onOpenSource} />
      </Tile>,
    )
  }

  if (tiles.length === 0) return null

  return <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">{tiles}</div>
}

export default function CriticalBanner({ projectId, onOpenSource }: Props) {
  const { data } = useQuery<CriticalFieldsPayload>({
    queryKey: ['critical-fields', projectId],
    queryFn: async () => {
      const { data } = await api.get<CriticalFieldsPayload>(`/projects/${projectId}/critical-fields`)
      return data
    },
    staleTime: 60_000,
  })

  if (!data) return null
  return <CriticalBannerVue data={data} onOpenSource={onOpenSource} />
}
