import { useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import EchecAction from '@/components/common/EchecAction'
import { messageErreur, reessayable } from '@/lib/erreurs'
import { relireAO } from '@/lib/relireAO'
import { api } from '@/services/api'
import type { ChecklistItem } from '@/types'

/** Les gestes d'une ligne de pièce : un à la fois ; un échec se dit sur la ligne, avec « Réessayer » s'il peut aboutir (règle 1.16). */
export function useGeste(projet: string) {
  const client = useQueryClient()
  const [enCours, setEnCours] = useState<string | null>(null)
  const [echec, setEchec] = useState<{ message: string; relancer?: () => void } | null>(null)

  const faire = async (nom: string, geste: () => Promise<unknown>, defaut: string): Promise<void> => {
    setEchec(null)
    setEnCours(nom)
    try {
      await geste()
    } catch (err) {
      setEchec({ message: await messageErreur(err, defaut), relancer: reessayable(err) ? () => { void faire(nom, geste, defaut) } : undefined })
    } finally {
      setEnCours(null)
    }
  }
  const relire = () => relireAO(client, projet)
  const pied: ReactNode = echec && <EchecAction message={echec.message} onReessayer={echec.relancer} onFermer={() => setEchec(null)} />
  return {
    enCours, faire, relire, pied,
    /** Le geste change le dossier : ce que les écrans en montrent se relit. */
    changer: (nom: string, envoi: () => Promise<unknown>, defaut: string) => faire(nom, async () => { await envoi(); await relire() }, defaut),
    /** Un refus que l'écran connaît sans demander au serveur. */
    refuser: (message: string) => setEchec({ message }),
  }
}

/** Les deux réponses que toute pièce demandée peut attendre : « Non concerné » et « Je confirme avoir signé ». Réversibles, journalisées. */
export function useGestesPiece(item: ChecklistItem) {
  const gestes = useGeste(item.project_id)
  const ligne = `/projects/${item.project_id}/checklist/${item.id}`
  return {
    ...gestes,
    concerner: (nonConcerne: boolean) => {
      void gestes.changer('concerne', () => api.post(`${ligne}/non-concerne`, { non_concerne: nonConcerne }), 'Ce choix n’a pas pu être enregistré.')
    },
    signer: (confirmee: boolean) => {
      void gestes.changer('signature', () => api.patch(ligne, { signature_confirmed: confirmee }), 'La signature n’a pas pu être enregistrée.')
    },
  }
}
