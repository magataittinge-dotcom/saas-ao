import { useState } from 'react'
import { DialogueConfirmation } from '@/components/ui/dialogue'
import { messageErreur } from '@/lib/erreurs'
import { api } from '@/services/api'
import type { ChecklistItem } from '@/types'

/** « Retirer de la liste » : une pièce que l'entreprise a ajoutée elle-même. Le geste est confirmé, la pièce nommée (règle 1.13). */
export default function RetirerPiece({ item, nom, ouvert, onFermer, relire }: {
  item: ChecklistItem
  nom: string
  ouvert: boolean
  onFermer: () => void
  relire: () => Promise<void>
}) {
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)
  const fermer = () => { setErreur(null); onFermer() }
  const retirer = async () => {
    setEnCours(true)
    setErreur(null)
    try {
      await api.delete(`/projects/${item.project_id}/checklist/${item.id}`)
      fermer()
    } catch (err) {
      setErreur(await messageErreur(err, 'La pièce n’a pas pu être retirée. Réessayez dans un instant.'))
    } finally {
      setEnCours(false)
      await relire()
    }
  }
  return (
    <DialogueConfirmation
      ouvert={ouvert}
      onOuvert={(o) => { if (!o) fermer() }}
      danger
      titre={`Retirer «\u00a0${nom}\u00a0» de la liste\u00a0?`}
      description={suite(item)}
      libelleConfirmer="Retirer"
      libelleEnCours="Retrait…"
      enCours={enCours}
      erreur={erreur}
      onConfirmer={() => { void retirer() }}
    />
  )
}

/** Ce que devient son fichier : déposé pour cet AO, il s'efface ; pris au coffre-fort, il y reste. */
export function suite(item: Pick<ChecklistItem, 'depot_nom' | 'linked_document_id'>): string {
  if (item.depot_nom) return `Son fichier, «\u00a0${item.depot_nom}\u00a0», sera effacé.`
  return item.linked_document_id ? 'Elle ne partira plus avec ce dossier\u00a0; son fichier reste dans votre coffre-fort.' : 'Aucun fichier n’y est joint.'
}
