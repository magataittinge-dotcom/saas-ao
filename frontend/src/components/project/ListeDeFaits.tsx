import type { ReactNode } from 'react'
import { Bouton } from '@/components/ui/bouton'
import { libelleSource } from '@/lib/resumeAO'
import type { SourceFait } from '@/lib/carteAO'

/** Des faits du dossier, en UNE liste (jury, tour 1 : sept cartes sur deux colonnes, sept pastilles, une carte orpheline). */
export function ListeDeFaits({ children }: { children: ReactNode }) {
  return <div data-liste-de-faits="" className="divide-y divide-bord rounded-carte border border-bord bg-surface-0">{children}</div>
}

/** De quoi il s'agit, ce que dit le dossier, et d'où ça vient (ou, à cette place, le geste de la ligne). */
export function LigneDeFait({ fait, libelle, children, source, onVoir, action }: {
  fait: string
  libelle: string
  children: ReactNode
  source?: SourceFait | null
  onVoir?: (s: SourceFait) => void
  action?: ReactNode
}) {
  const origine = source ? libelleSource(source) ?? source.document : null
  return (
    <div data-fait={fait} className="grid gap-x-6 gap-y-0.5 px-5 py-3 max-sm:px-4 md:grid-cols-[13rem_minmax(0,1fr)_minmax(0,18rem)] md:items-baseline">
      <p className="text-sm font-medium text-fg-2">{libelle}</p>
      <div className="min-w-0 break-words font-semibold text-fg">{children}</div>
      {(origine || action) && (
        <p className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-sm text-fg-2 md:justify-end">
          {origine && <span className="min-w-0 break-words">Source&nbsp;: {origine}</span>}
          {source && onVoir && <Bouton variante="lien" onClick={() => onVoir(source)}>Voir dans le dossier</Bouton>}
          {action}
        </p>
      )}
    </div>
  )
}
