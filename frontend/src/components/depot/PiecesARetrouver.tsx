import { Message } from '@/components/ui/message'
import { enumerer } from '@/lib/depotDossier'
import type { PiecesAnnoncees } from '@/types'

/** Dès le dépôt : ce que le règlement annonce dans le dossier de consultation et que Synorix ne reconnaît pas parmi les fichiers. */
export default function PiecesARetrouver({ annoncees: { pieces, page } }: { annoncees: PiecesAnnoncees }) {
  if (pieces.length === 0) return null
  const plusieurs = pieces.length > 1
  return (
    <Message ton="info" titre={`${pieces.length} pièce${plusieurs ? 's annoncées' : ' annoncée'} par le règlement à retrouver`}>
      Synorix ne reconnaît pas parmi vos fichiers {enumerer(pieces)}{page ? ` (liste du règlement, page\u00a0${page})` : ''}. Cherchez {plusieurs ? 'ces pièces' : 'cette pièce'} sur
      le profil d’acheteur et déposez-{plusieurs ? 'les' : 'la'} ici. Sinon, la question à poser à l’acheteur vous attend à l’étape «&nbsp;Décider&nbsp;».
    </Message>
  )
}
