import { ligneCoutLots, type Estimation } from '@/lib/coutAnalyse'
import { cn } from '@/lib/utils'

/**
 * Sous la liste des lots : ce que coûterait l'analyse des lots cochés, en direct. Une indication, jamais une alerte : si
 * l'estimation échoue, l'écran n'affiche rien (pas de rouge). Pendant le calcul, la dernière ligne reste, atténuée.
 */
export default function LigneCoutLots({ estimation, nbLots, enCalcul }: {
  estimation: Estimation | undefined
  nbLots: number
  enCalcul: boolean
}) {
  if (!estimation) {
    return enCalcul ? <p data-cout-lots="calcul" role="status" className="text-sm text-fg-3">Calcul du coût de l’analyse…</p> : null
  }
  const [premiere, ...suite] = ligneCoutLots(estimation, nbLots)
  return (
    <div data-cout-lots="" role="status" aria-busy={enCalcul} className={cn('space-y-0.5 text-sm text-fg-2 transition-opacity duration-fast', enCalcul && 'opacity-60')}>
      <p className="font-medium text-fg">{premiere}</p>
      {suite.map((p) => <p key={p}>{p}</p>)}
    </div>
  )
}
