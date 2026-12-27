import { useMemo, useRef, useState } from 'react'
import { Upload } from 'lucide-react'
import { useDocuments } from '@/hooks/useDocuments'
import { EXTENSIONS_COFFRE } from '@/lib/coffreFormats'
import { ficheDuDossier } from '@/lib/fichesDuDossier'
import { DOC_TYPE_LABELS, piecesProposees, typeConnu, vaultValidityPill, type VaultPillTone } from '@/lib/vault'
import { nomPiece } from '@/lib/nomsPieces'
import { messageErreur } from '@/lib/erreurs'
import { passageLu } from '@/lib/passageLu'
import { Bouton } from '@/components/ui/bouton'
import { ChampRecherche } from '@/components/ui/champ'
import { Dialogue } from '@/components/ui/dialogue'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import { PastilleEtat, type Sens } from '@/components/ui/pastille'
import { Squelette } from '@/components/ui/squelette'
import EntreeFichier from '@/components/depot/EntreeFichier'
import FicheAJoindre from '@/components/project/FicheAJoindre'
import type { ChecklistItem, Document } from '@/types'

interface Props {
  item: ChecklistItem
  onClose: () => void
  onLink: (doc: Document) => Promise<void>
  /** Déposer un NOUVEAU fichier pour cette pièce (ajout au coffre-fort, puis rattachement). */
  onUploadNew: (file: File) => Promise<void>
  /** Fabriquer la fiche de « Mon entreprise » qui répond à cette pièce, et la joindre. */
  onJoindreFiche: () => Promise<void>
}

// Le mot vient de la règle commune (lib/vault), la couleur d'ici.
const SENS: Record<VaultPillTone, Sens> = { ok: 'vert', attention: 'ambre', alert: 'rouge', neutral: 'gris' }

/**
 * « Choisir une pièce du coffre-fort » : le dialogue du système (piège de focus, Échap, retour du focus). Les pièces du type
 * demandé d'abord, puis les autres ; un fichier qui n'est pas encore au coffre-fort se dépose d'ici. Quand le profil a de quoi
 * répondre (effectifs, matériel, chiffre d'affaires, chantiers), sa fiche vient en tête : rien à fabriquer.
 */
export default function VaultPickerModal({ item, onClose, onLink, onUploadNew, onJoindreFiche }: Props) {
  const requete = useDocuments()
  const documents = useMemo(() => requete.data ?? [], [requete.data])
  const [query, setQuery] = useState('')
  const [linking, setLinking] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [fabrication, setFabrication] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const required = item.document_type_required
  const nom = nomPiece(required, item.details)
  const fiche = ficheDuDossier(required)

  const { duType: candidates, autres: others } = useMemo(() => piecesProposees(documents, required, query, nom), [documents, required, query, nom])

  const handleLink = async (doc: Document) => {
    setError(null)
    setLinking(doc.id)
    try {
      await onLink(doc)
      onClose()
    } catch (err: unknown) {
      setError(await messageErreur(err, 'La pièce n’a pas pu être rattachée. Réessayez dans un instant.'))
    } finally {
      setLinking(null)
    }
  }

  const handleUpload = async (file: File) => {
    setError(null)
    setUploading(true)
    try {
      await onUploadNew(file)
      onClose()
    } catch (err: unknown) {
      setError(await messageErreur(err, 'Le fichier n’a pas pu être déposé. Réessayez dans un instant.'))
    } finally {
      setUploading(false)
    }
  }

  const joindreFiche = async () => {
    setError(null)
    setFabrication(true)
    try {
      await onJoindreFiche()
      onClose()
    } catch (err: unknown) {
      setError(await messageErreur(err, 'La fiche n’a pas pu être jointe. Réessayez dans un instant.'))
    } finally {
      setFabrication(false)
    }
  }

  const occupe = linking !== null || uploading || fabrication
  const rienDuType = candidates.length === 0 && !requete.isLoading

  return (
    <Dialogue
      ouvert
      onOuvert={(ouvert) => { if (!ouvert) onClose() }}
      titre="Choisir une pièce du coffre-fort"
      description={<>Pour : {nom}</>}
      // Une seule fermeture (la croix). Rien du type demandé au coffre-fort : LE geste est de joindre la fiche, sinon de déposer.
      actions={<>
        <Bouton variante={rienDuType && !fiche ? 'principal' : 'secondaire'} disabled={occupe} enCours={uploading} libelleEnCours="Dépôt en cours…" onClick={() => fileInputRef.current?.click()}>
          <Upload aria-hidden size={16} strokeWidth={1.5} />
          Déposer un nouveau fichier
        </Bouton>
      </>}
    >
      <EntreeFichier
        ref={fileInputRef}
        accept={EXTENSIONS_COFFRE}
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) void handleUpload(f)
          e.target.value = ''
        }}
      />
      {error && <Message ton="erreur" onFermer={() => setError(null)}>{error}</Message>}

      {item.source_in_rc && <p className="text-sm text-fg-2">Lu dans le dossier&nbsp;: «&nbsp;{passageLu(item.source_in_rc)}&nbsp;»</p>}

      {fiche && (
        <FicheAJoindre fiche={fiche} principal={rienDuType} disabled={occupe} enCours={fabrication} onJoindre={() => { void joindreFiche() }} />
      )}

      {requete.isLoading ? (
        <div aria-busy="true" className="grid gap-2">
          {[0, 1, 2].map((i) => <Squelette key={i} className="h-14 w-full rounded-lg" />)}
        </div>
      ) : requete.isError && requete.data === undefined ? (
        <EtatErreur
          titre="Le coffre-fort n’a pas pu se charger"
          detail="Vos pièces restent en place. Vous pouvez aussi déposer un nouveau fichier."
          onReessayer={() => { void requete.refetch() }}
          enCours={requete.isFetching}
        />
      ) : documents.length === 0 ? (
        <p className="text-sm text-fg-2">Votre coffre-fort ne contient pas encore de pièce. Déposez le fichier ici : il y sera rangé, puis joint à ce dossier.</p>
      ) : (
        <>
          {/* La recherche n'apparaît que lorsqu'il y a de quoi chercher */}
          {(documents.length > 6 || query.trim()) && (
            <ChampRecherche
              aria-label="Rechercher une pièce par son nom de fichier"
              placeholder="Rechercher par nom de fichier"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          )}
          <div className="-mx-2 grid max-h-80 grid-cols-1 content-start gap-4 overflow-y-auto px-2">
            <Group
              title={typeConnu(required) ? 'Du type demandé' : candidates.length > 0 ? 'Au nom proche' : undefined}
              docs={candidates}
              onLink={handleLink}
              linkingId={linking}
              occupe={occupe}
              emptyText={query.trim() ? 'Aucune de ces pièces ne porte ce nom.' : 'Déposez cette pièce ici : elle sera rangée dans votre coffre-fort, puis jointe à ce dossier.'}
            />
            {others.length > 0 && (
              <Group title="Autres pièces du coffre-fort" docs={others} onLink={handleLink} linkingId={linking} occupe={occupe} />
            )}
          </div>
        </>
      )}
    </Dialogue>
  )
}

function Group({
  title, docs, onLink, linkingId, occupe, emptyText,
}: {
  title?: string
  docs: Document[]
  onLink: (doc: Document) => void
  linkingId: string | null
  occupe: boolean
  emptyText?: string
}) {
  return (
    <section className="grid grid-cols-1 gap-1.5">
      {title && <h3 className="text-sm font-medium text-fg-2">{title}</h3>}
      {docs.length === 0 ? (
        emptyText ? <p className="text-sm text-fg-2">{emptyText}</p> : null
      ) : (
        <ul className="grid grid-cols-1">
          {docs.map((doc) => {
            const { label, tone } = vaultValidityPill(doc)
            return (
              <li key={doc.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-bord py-2.5 last:border-b-0">
                <div className="grid min-w-0 flex-1 basis-48 grid-cols-1 gap-1">
                  <p className="break-words text-sm font-medium text-fg">{doc.file_name}</p>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-fg-3">{DOC_TYPE_LABELS[doc.type] ?? 'Autre pièce'}</span>
                    <PastilleEtat sens={SENS[tone]}>{label}</PastilleEtat>
                  </div>
                </div>
                <Bouton variante="secondaire" className="shrink-0" disabled={occupe} enCours={linkingId === doc.id} libelleEnCours="Rattachement…"
                  aria-label={`Choisir ${doc.file_name}`} onClick={() => onLink(doc)}>
                  Choisir
                </Bouton>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
