import { Link } from 'react-router-dom'
import { Bouton } from '@/components/ui/bouton'
import { Message } from '@/components/ui/message'
import { TOUS } from '@/lib/choixLots'
import { phraseChangements, piecesChangees } from '@/lib/dossierModifie'
import { lotOuvert, travaux } from '@/lib/lotsSuivis'
import type { Project } from '@/types'

/**
 * L'acheteur a modifié son dossier depuis l'analyse du lot ouvert : les pièces concernées, et le geste qui en tient compte. Dit à
 * chaque étape : la décision, les pièces et le mémoire reposent sur l'ancien dossier. `action` : false sur l'écran Lots, dont c'est
 * l'action principale, et quand la remise est passée (sa seule action est « Mettre à jour le statut »).
 */
export function DossierModifie({ project, action }: { project: Project; action: boolean }) {
  const lot = lotOuvert(project)
  const pieces = piecesChangees(project)
  if (pieces.length === 0 || travaux(project)[lot] === 'analyzing') return null
  return (
    <div data-dossier-modifie="" className="mb-6">
      <Message ton="attention" titre={lot === TOUS ? 'Le dossier a changé depuis son analyse' : 'Le dossier a changé depuis l’analyse de ce lot'}
        action={action && <Bouton asChild variante="secondaire"><Link to={`/projects/${project.id}/lots`}>Analyser de nouveau</Link></Bouton>}>
        <p className="break-words">{phraseChangements(pieces)}</p>
        <p>Une nouvelle analyse en tient compte. Les exigences que vous avez confirmées et qui n’ont pas changé le restent.</p>
      </Message>
    </div>
  )
}
