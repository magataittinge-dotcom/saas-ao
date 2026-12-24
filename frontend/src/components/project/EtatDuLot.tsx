import { Check, Clock, Loader, type LucideIcon } from 'lucide-react'
import { etatDuLot, type EtatDuLot as Etat } from '@/lib/lotsSuivis'
import { cn } from '@/lib/utils'
import type { LotSuivi } from '@/types'

const FORMES: Record<Etat['sens'], { icone: LucideIcon; encre: string }> = {
  bleu: { icone: Loader, encre: 'text-bleu-ink' },
  ambre: { icone: Clock, encre: 'text-ambre-ink' },
  vert: { icone: Check, encre: 'text-vert-ink' },
}

/** Où en est un lot, dans une rangée ou un menu : une icône et un mot, sans fond. */
export function EtatDuLot({ lot, modifie, className }: { lot: LotSuivi; modifie?: boolean; className?: string }) {
  const { sens, mot } = etatDuLot(lot, modifie)
  const { icone: Icone, encre } = FORMES[sens]
  return (
    <span data-etat-lot={sens} className={cn('inline-flex items-center gap-1.5 whitespace-nowrap font-medium', encre, className)}>
      <Icone aria-hidden size={14} strokeWidth={2} className="shrink-0" />
      {mot}
    </span>
  )
}
