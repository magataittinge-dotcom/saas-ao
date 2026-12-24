import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Archive } from 'lucide-react'
import { api } from '@/services/api'
import { DOC_TYPE_LABELS } from '@/lib/vault'
import { Button } from '@/components/ui/button'
import { messageErreur, resumeErreur } from '@/lib/erreurs'
import { relireCoffre } from '@/lib/relireAO'

export interface VaultSuggestion {
  docId: string
  fileName: string
  type: string
  category: string
}

interface Props {
  suggestion: VaultSuggestion
  onDone: (docId: string) => void
}

/**
 * C16 — coffre-fort progressif. Bandeau discret, non-bloquant, affiché quand
 * un document perso (URSSAF, KBIS…) est uploadé dans un projet.
 * 1 tap → enregistré + classé au coffre. Refus → plus jamais re-proposé
 * pour ce document (flag en base). Enregistrement refusé par le serveur → le bandeau reste et dit pourquoi : il
 * disparaissait comme si le document était rangé.
 */
export default function VaultSavePrompt({ suggestion, onDone }: Props) {
  const queryClient = useQueryClient()
  const [etat, setEtat] = useState<EtatRangement>('propose')

  const save = async () => {
    setEtat('envoi')
    try {
      await api.post('/documents/from-project-doc', { project_doc_id: suggestion.docId })
      void relireCoffre(queryClient)
      setEtat('range')
      setTimeout(() => onDone(suggestion.docId), 1800)
    } catch (err) {
      setEtat({ refus: await messageErreur(err, 'Ce document n’a pas pu être enregistré dans votre coffre-fort. Réessayez dans un instant.') })
    }
  }

  const dismiss = async () => {
    onDone(suggestion.docId)  // disparition immédiate, le flag part en fond
    try {
      await api.post('/documents/vault-prompt/dismiss', { project_doc_id: suggestion.docId })
    } catch (err) {
      console.error('[VaultSavePrompt] dismiss non enregistré:', resumeErreur(err))
    }
  }

  return <BandeauRangement suggestion={suggestion} etat={etat} onEnregistrer={save} onRefuser={dismiss} />
}

export type EtatRangement = 'propose' | 'envoi' | 'range' | { refus: string }

/** Le bandeau selon son état ; les deux gestes restent offerts après un refus. */
export function BandeauRangement({ suggestion, etat, onEnregistrer, onRefuser }: {
  suggestion: VaultSuggestion; etat: EtatRangement; onEnregistrer: () => void; onRefuser: () => void
}) {
  const typeLabel = DOC_TYPE_LABELS[suggestion.type] ?? suggestion.type
  const envoi = etat === 'envoi'

  return (
    <div className="mt-3 flex flex-wrap items-center gap-3 rounded-xl border border-bord-2 bg-surface-1 px-4 py-2.5">
      <Archive size={16} className="shrink-0 text-accent-text" aria-hidden />
      <p className="min-w-0 flex-1 text-xs text-fg-2">
        {etat === 'range' ? (
          <>«&nbsp;{suggestion.fileName}&nbsp;» enregistré dans votre coffre-fort ({typeLabel}).</>
        ) : typeof etat === 'object' ? (
          <span role="alert" className="font-medium text-rouge-ink">{etat.refus}</span>
        ) : (
          <>
            «&nbsp;{suggestion.fileName}&nbsp;» ressemble à un document de votre entreprise ({typeLabel}).
            L’enregistrer dans votre coffre-fort pour vos prochains appels d’offres ?
          </>
        )}
      </p>
      {etat !== 'range' && (
        <div className="flex items-center gap-2 shrink-0">
          <Button size="sm" onClick={onEnregistrer} disabled={envoi} className="h-8 text-xs">
            {envoi ? 'Enregistrement…' : 'Enregistrer'}
          </Button>
          <Button size="sm" variant="ghost" onClick={onRefuser} className="h-8 text-xs">
            Non merci
          </Button>
        </div>
      )}
    </div>
  )
}
