import type { ReactNode } from 'react'
import { Message } from '@/components/ui/message'
import { sansReglement } from '@/lib/depotDossier'
import type { ProjectDocument } from '@/types'

/** Le règlement que l'archive de l'acheteur ne contient pas : sur beaucoup de plateformes il se télécharge à part. Sans lui, l'analyse,
 *  qui se paie, ne trouve ni la date de remise ni les critères. Dit au dépôt, puis juste avant de la lancer. */
export default function ReglementAAjouter({ documents, action }: { documents: readonly Pick<ProjectDocument, 'type' | 'en_lecture'>[]; action?: ReactNode }) {
  if (!sansReglement(documents)) return null
  return (
    <Message ton="info" titre="Ajoutez le règlement de la consultation" action={action}>
      Synorix ne le reconnaît pas parmi vos fichiers. C’est lui qui donne la date de remise, les critères et les pièces à fournir&nbsp;: déposez-le avant de lancer l’analyse.
      Sur la plateforme de l’acheteur, il se télécharge souvent à part du dossier.
    </Message>
  )
}
