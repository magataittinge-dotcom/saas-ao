import { useState } from 'react'
import { SectionEtape } from '@/components/etape'
import { ListePieces } from '@/components/project/LignePiece'
import { Bouton } from '@/components/ui/bouton'
import { Message } from '@/components/ui/message'
import { heureParis, jourLongParis } from '@/lib/dateParis'
import type { PaireDePieces } from '@/lib/depotDossier'
import { messageErreur } from '@/lib/erreurs'
import { tailleFichier } from '@/lib/tailleFichier'
import type { ProjectDocument } from '@/types'

const faits = (depose: string, piece: ProjectDocument) =>
  [`${depose} le ${jourLongParis(piece.uploaded_at)} à ${heureParis(piece.uploaded_at)}`, tailleFichier(piece.file_size)].filter(Boolean).join(' · ')

/**
 * Une pièce porte le nom d'une autre avec un contenu différent, ou se dit sa nouvelle version (« RC modifié.pdf »). Elle est déjà ajoutée : l'écran
 * demande si elle remplace l'ancienne (l'acheteur a modifié son dossier) ou si les deux comptent (le cahier d'un autre lot).
 * Sans réponse, les deux restent.
 */
export default function PiecesDeMemeNom({ paires, onRemplacer, onGarder }: {
  paires: PaireDePieces[]
  onRemplacer: (paires: PaireDePieces[]) => Promise<void>
  onGarder: (paires: PaireDePieces[]) => void
}) {
  const [enCours, setEnCours] = useState<PaireDePieces[]>([])
  const [erreur, setErreur] = useState<string | null>(null)
  const plusieurs = paires.length > 1
  // Une pièce qui pourrait en remplacer deux (ou l'inverse) se décide ligne par ligne.
  const toutRemplacable = plusieurs && new Set(paires.flatMap((p) => [p.ancienne.id, p.nouvelle.id])).size === 2 * paires.length

  const remplacer = async (choisies: PaireDePieces[]) => {
    setEnCours(choisies)
    setErreur(null)
    try {
      await onRemplacer(choisies)
    } catch (err) {
      setErreur(await messageErreur(err, 'Les deux versions sont toujours au dossier. Réessayez dans un instant.'))
    } finally {
      setEnCours([])
    }
  }

  return (
    <SectionEtape
      titre={plusieurs ? 'Remplacer les anciennes pièces\u00a0?' : 'Remplacer l’ancienne pièce\u00a0?'}
      description={plusieurs
        ? 'Ces pièces portent le nom d’une autre pièce du dossier, ou se disent sa nouvelle version. Si l’acheteur les a modifiées, remplacez les anciennes\u00a0: elles seront supprimées. Si les deux comptent (un cahier par lot, par exemple), gardez-les.'
        : 'Cette pièce porte le nom d’une autre pièce du dossier, ou se dit sa nouvelle version. Si l’acheteur l’a modifiée, remplacez l’ancienne\u00a0: elle sera supprimée. Si les deux comptent (un cahier par lot, par exemple), gardez-les.'}
      action={plusieurs && (
        <div className="flex flex-wrap items-center gap-2">
          {toutRemplacable && (
            <Bouton onClick={() => { void remplacer(paires) }} disabled={enCours.length > 0} enCours={enCours.length > 1} libelleEnCours="Remplacement…">
              Remplacer les {paires.length} anciennes
            </Bouton>
          )}
          <Bouton variante="discret" onClick={() => onGarder(paires)} disabled={enCours.length > 0}>Tout garder</Bouton>
        </div>
      )}
    >
      {erreur && <Message ton="erreur" titre="Le remplacement n’a pas abouti" onFermer={() => setErreur(null)}>{erreur}</Message>}
      <ListePieces>
        {paires.map((paire) => {
          const { ancienne, nouvelle } = paire
          return (
            <div key={`${ancienne.id} ${nouvelle.id}`} data-meme-nom="" className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-5 py-3 max-sm:px-4">
              <div className="min-w-0 flex-1 basis-72 text-sm text-fg-2">
                <p className="break-words text-base font-semibold text-fg">{nouvelle.file_name}</p>
                <p>{faits('Ajoutée', nouvelle)}</p>
                <p className="break-words">L’ancienne&nbsp;: {ancienne.file_name}, {faits('déposée', ancienne)}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Bouton
                  aria-label={`Remplacer l’ancienne\u00a0: ${ancienne.file_name}`}
                  onClick={() => { void remplacer([paire]) }}
                  disabled={enCours.length > 0}
                  enCours={enCours.length === 1 && enCours[0] === paire}
                  libelleEnCours="Remplacement…"
                >
                  Remplacer l’ancienne
                </Bouton>
                <Bouton variante="discret" aria-label={`Garder les deux\u00a0: ${nouvelle.file_name}`} onClick={() => onGarder([paire])} disabled={enCours.length > 0}>
                  Garder les deux
                </Bouton>
              </div>
            </div>
          )
        })}
      </ListePieces>
    </SectionEtape>
  )
}
