import { useCallback, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/api'
import PanneauSource, { type SelectionSource } from '@/components/project/source/PanneauSource'
import { voirLeFait } from '@/components/project/source/voirLeFait'
import EchecAction from '@/components/common/EchecAction'
import { PASSAGE_INTROUVABLE } from '@/lib/pieceCitee'
import type { ProjectDocument, SourceFait } from '@/types'

/**
 * « Voir dans le dossier » pour un fait dont l'analyse a gardé la source (document, page, extrait) :
 * même ouverture que l'écran d'analyse (panneau à trois vues, feuille sur téléphone). `panneau` est à
 * poser une fois dans l'écran ; `ouvrir(source)` l'ouvre.
 */
export function useSourceChamp(projectId: string): { ouvrir: (source: SourceFait) => void; panneau: ReactNode; ouvert: boolean } {
  const { data: pieces } = useQuery({
    queryKey: ['project-documents', projectId],
    queryFn: async () => (await api.get<ProjectDocument[]>(`/projects/${projectId}/documents`)).data,
  })
  const [selection, setSelection] = useState<SelectionSource | null>(null)
  const [introuvable, setIntrouvable] = useState(false)
  const ouvrir = useCallback((source: SourceFait) => { setIntrouvable(!voirLeFait(projectId, source, pieces, setSelection)) }, [projectId, pieces])

  const panneau = (
    <>
      {selection && (
        <div className="memoire-source-colonne">
          <PanneauSource selection={selection} onFermer={() => setSelection(null)} />
        </div>
      )}
      {introuvable && createPortal(
        <div className="fixed bottom-20 left-1/2 z-50 w-full max-w-lg -translate-x-1/2 px-4">
          <EchecAction message={PASSAGE_INTROUVABLE} onFermer={() => setIntrouvable(false)} />
        </div>,
        document.body,
      )}
    </>
  )
  return { ouvrir, panneau, ouvert: selection !== null }
}
