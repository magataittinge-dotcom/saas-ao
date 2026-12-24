import { joursParis, momentLimiteParis } from '@/lib/remiseParis'
import { dateFr } from '@/lib/statutPiece'
import { Message } from '@/components/ui/message'

interface Props {
  expiryDate: string
  documentName: string
}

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

/** Une pièce à renouveler : le `Message` du système, rouge si la date est passée, ambre si elle approche (30 jours). */
export function ExpiryAlert({ expiryDate, documentName }: Props) {
  const phrase = phraseExpiration(expiryDate)
  if (!phrase) return null
  const isExpired = phrase.expiree
  return (
    <Message ton={isExpired ? 'erreur' : 'attention'}>
      <span className="text-fg">
        <span className="font-medium">{documentName}</span>{' '}{phrase.texte}
      </span>
    </Message>
  )
}
