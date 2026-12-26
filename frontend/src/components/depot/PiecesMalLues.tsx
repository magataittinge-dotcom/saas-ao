import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Message } from '@/components/ui/message'
import { api } from '@/services/api'

/** `GET /projects/{id}/extraction-status` ; `detail` : ce qui, dans une pièce lue par ailleurs, ne l'a pas été ; `analysee` : faux pour un plan,
 *  un formulaire, dont l'analyse ne tire rien. */
interface EtatPieces {
  warnings?: { file_name: string; warning: string; detail?: string | null; analysee?: boolean }[]
  numerisees?: { file_name: string; detail: string | null }[]
}

/** Ce que Synorix n'a pas pu lire dans le dossier, et ce qu'il a reconnu sur un scan : pièce par pièce, une fois tout ouvert. */
export function PiecesMalLues({ projectId, tousOuverts, action }: { projectId: string; tousOuverts: boolean; action?: ReactNode }) {
  const requete = useQuery({
    enabled: tousOuverts,
    queryKey: ['projects', projectId, 'pieces-illisibles'],
    queryFn: async () => (await api.get<EtatPieces>(`/projects/${projectId}/extraction-status`)).data,
  })
  if (!requete.isSuccess) return null
  const { warnings = [], numerisees = [] } = requete.data
  const illisibles = warnings.filter((p) => p.analysee !== false)
  const aOuvrir = warnings.filter((p) => p.analysee === false)
  const plusieurs = illisibles.length > 1
  const enPartie = illisibles.some((p) => p.detail)
  return (
    <>
      {illisibles.length > 0 && (
        <Message ton="info" action={action}
          titre={`${plusieurs ? `${illisibles.length} documents n’ont pas pu être lus` : 'Un document n’a pas pu être lu'}${enPartie ? ' en entier' : ''}`}>
          <p>{enPartie ? 'Ce qui n’a pas été lu ne donne aucune exigence.'
            : `${illisibles.every((p) => /scann/i.test(p.warning))
              ? (plusieurs ? 'Ce sont des documents scannés, sans texte à lire' : 'C’est un document scanné, sans texte à lire')
              : 'Synorix n’a pas pu en lire le texte'}\u00a0: ${plusieurs ? 'leurs' : 'ses'} exigences ne sont pas relevées.`}</p>
          <Pieces liste={illisibles} />
        </Message>
      )}
      {aOuvrir.length > 0 && (
        <Message ton="info" titre={aOuvrir.length > 1 ? `${aOuvrir.length} documents à ouvrir de votre côté` : 'Un document à ouvrir de votre côté'}>
          <p>{aOuvrir.length > 1 ? 'L’analyse n’en a pas besoin. Synorix n’a pas réussi à les lire\u00a0: vérifiez qu’ils s’ouvrent chez vous.'
            : 'L’analyse n’en a pas besoin. Synorix n’a pas réussi à le lire\u00a0: vérifiez qu’il s’ouvre chez vous.'}</p>
          <Pieces liste={aOuvrir} />
        </Message>
      )}
      {numerisees.length > 0 && (
        <Message ton="info" titre={numerisees.length > 1 ? `${numerisees.length} documents scannés, lus automatiquement` : 'Un document scanné, lu automatiquement'}>
          <p>Vérifiez-y les dates et les chiffres{'\u00a0'}: une impression pâle a pu fausser un caractère.</p>
          <Pieces liste={numerisees} />
        </Message>
      )}
    </>
  )
}

function Pieces({ liste }: { liste: { file_name: string; detail?: string | null }[] }) {
  return (
    <ul className="mt-1 space-y-0.5">
      {liste.map((p) => (
        <li key={p.file_name} className="break-words text-xs">
          <span className="font-medium text-fg">{p.file_name}</span>{p.detail && `\u00a0: ${p.detail}`}
        </li>
      ))}
    </ul>
  )
}
