import { useState } from 'react'
import { DialogueConfirmation } from '@/components/ui/dialogue'
import { messageErreur } from '@/lib/erreurs'
import { api } from '@/services/api'
import type { ChecklistItem } from '@/types'

/**
 * « Retirer le fichier déposé » d'un formulaire ou d'un tableau de prix. Le fichier est effacé : le geste est confirmé et le
 * fichier nommé (règle 1.13) ; un échec se dit dans le dialogue, et la liste se relit dans tous les cas (un collègue a pu
 * l'avoir retiré).
 */
export default function RetirerDepot({ projectId, item, onFermer, relire }: {
  projectId: string
  /** La ligne dont le fichier se retire ; `null` : rien à confirmer. */
  item: ChecklistItem | null
  onFermer: () => void
  relire: () => Promise<void>
}) {
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)

  const fermer = () => { setErreur(null); onFermer() }
  const retirer = async () => {
    if (!item?.completed_project_doc_id) return
    setEnCours(true)
    setErreur(null)
    try {
      await api.delete(`/projects/${projectId}/documents/${item.completed_project_doc_id}`)
      fermer()
    } catch (err) {
      setErreur(await messageErreur(err, 'Le fichier n’a pas pu être retiré. Réessayez dans un instant.'))
    } finally {
      setEnCours(false)
      await relire()
    }
  }

  return (
    <DialogueConfirmation
      ouvert={item !== null}
      onOuvert={(o) => { if (!o) fermer() }}
      danger
      titre={item ? `Retirer «\u00a0${item.depot_nom ?? 'le fichier déposé'}\u00a0»\u00a0?` : ''}
      description={'Le fichier ne sera plus dans le dossier de cet AO\u00a0: la pièce sera de nouveau à joindre.'}
      libelleConfirmer="Retirer"
      libelleEnCours="Retrait…"
      enCours={enCours}
      erreur={erreur}
      onConfirmer={() => { void retirer() }}
    />
  )
}
