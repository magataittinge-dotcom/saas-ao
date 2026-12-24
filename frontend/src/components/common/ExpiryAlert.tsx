import { joursParis, momentLimiteParis } from '@/lib/remiseParis'
import { dateFr, statutDocument } from '@/lib/statutPiece'
import type { Document } from '@/types'
import { Message } from '@/components/ui/message'

/**
 * « à renouveler d’ici 2 jours — valable jusqu’au 26/12/2026 », en jours du calendrier de Paris ; null au-delà de 30 jours, ou
 * si la date est illisible. Compté en heures, le jour restant était presque toujours un de moins (« 0 jour » la veille).
 */
export function phraseExpiration(expiryDate: string, maintenant: Date = new Date()): { expiree: boolean; texte: string } | null {
  const limite = momentLimiteParis({ date: expiryDate })
  if (!limite) return null
  const jours = joursParis(limite, maintenant)
  if (jours > 30) return null
  const date = dateFr(expiryDate)
  if (jours < 0) return { expiree: true, texte: `à renouveler — fin de validité le ${date}` }
  const delai = jours === 0 ? 'aujourd’hui' : `d’ici ${jours} jour${jours > 1 ? 's' : ''}`
  return { expiree: false, texte: `à renouveler ${delai} — valable jusqu’au ${date}` }
}

const LIGNES = 5

/**
 * Les pièces à renouveler du coffre-fort : UN `Message` du système, rouge dès que la validité d'une pièce est passée, ambre tant
 * qu'elle court (30 jours). Une seule pièce : sa phrase. Plusieurs : leur nombre, puis les plus pressées d'abord.
 */
export function ExpiryAlert({ pieces }: { pieces: readonly Document[] }) {
  const pressees = [...pieces].sort((a, b) => (a.valable_jusqu_au ?? '').localeCompare(b.valable_jusqu_au ?? ''))
  if (pressees.length === 0) return null
  const isExpired = pressees.some((p) => p.status === 'expired')
  const nom = (p: Document) => <span className="font-medium text-fg">{p.file_name}</span>
  if (pressees.length === 1) {
    const texte = phraseExpiration(pressees[0].valable_jusqu_au ?? '')?.texte ?? 'à renouveler'
    return <Message ton={isExpired ? 'erreur' : 'attention'}><span className="text-fg">{nom(pressees[0])} {texte}</span></Message>
  }
  const autres = pressees.length - LIGNES
  return (
    <Message ton={isExpired ? 'erreur' : 'attention'} titre={`${pressees.length} pièces à renouveler`}>
      <ul className="grid gap-0.5">
        {pressees.slice(0, LIGNES).map((p) => <li key={p.id} className="break-words">{nom(p)} — {statutDocument(p).validite}</li>)}
        {autres > 0 && <li>et {autres} autre{autres > 1 ? 's' : ''}</li>}
      </ul>
    </Message>
  )
}
