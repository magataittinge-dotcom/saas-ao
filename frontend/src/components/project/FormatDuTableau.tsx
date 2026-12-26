import { useRef } from 'react'
import { Upload } from 'lucide-react'
import EntreeFichier from '@/components/depot/EntreeFichier'
import { Bouton } from '@/components/ui/bouton'
import type { useGeste } from '@/hooks/useGestesPiece'
import { nomARemplir } from '@/lib/nomsPieces'
import { libelleSource } from '@/lib/resumeAO'
import { api } from '@/services/api'
import type { ChecklistItem, FormatDemande, FormatDePrix } from '@/types'

const NOMS: Record<FormatDePrix, string> = { tableur: 'Excel', pdf: 'PDF' }
const FICHIERS: Record<FormatDePrix, string> = { tableur: '.xlsx,.xlsm,.xls,.ods', pdf: '.pdf' }
/** Comme services/pieces_ajoutees.py. */
const NOM_MAX = 200

/** « Format demandé : Excel et PDF ». Des faits lus dans le dossier, dans ses mots. */
export function phraseFormat({ formats, souhaite, exclu }: FormatDemande): string {
  const demandes = formats.map((f) => NOMS[f]).join(' et ')
  if (!demandes) return `Format souhaité\u00a0: ${NOMS[souhaite ?? 'tableur']}`
  const suite = exclu ? `, et non ${NOMS[exclu]}` : souhaite ? `, avec une version ${NOMS[souhaite]} si possible` : ''
  return `Format demandé\u00a0: ${demandes}${suite}`
}

/** Le nom sous lequel la seconde version part dans le dossier : le serveur l'y reconnaît. */
export const nomDeLaVersion = (item: ChecklistItem, format: FormatDePrix): string => {
  const suffixe = `, version ${NOMS[format]}`
  return nomARemplir(item).slice(0, NOM_MAX - suffixe.length) + suffixe
}

/**
 * Le format que l'acheteur demande pour ce tableau de prix, avec sa source, et la seconde version à déposer quand il en veut deux :
 * elle rejoint les pièces ajoutées, du côté de l'offre.
 */
export default function FormatDuTableau({ item, source, piece, gestes }: {
  item: ChecklistItem & { format_demande: FormatDemande }
  /** Celle que la ligne dit déjà. */
  source: string | null
  piece: string
  gestes: Pick<ReturnType<typeof useGeste>, 'enCours' | 'changer' | 'relire'>
}) {
  const entree = useRef<HTMLInputElement>(null)
  // Le fichier refusé, la ligne est déjà là : « Réessayer », ou un autre fichier, s'y dépose sans en créer une seconde.
  const creee = useRef<string | null>(null)
  const format = item.format_demande
  const { reste } = format
  const lue = format.document ? libelleSource({ document: format.document, page: format.page ?? null }) : null

  const deposer = (fichier: File, voulu: FormatDePrix) => {
    void gestes.changer('version-jointe', async () => {
      creee.current ??= (await api.post<ChecklistItem>(`/projects/${item.project_id}/checklist`,
        { nom: nomDeLaVersion(item, voulu), dossier: 'offre', origine: 'fichier' }, { params: item.lot ? { lot: item.lot } : undefined })).data.id
      const formulaire = new FormData()
      formulaire.append('file', fichier)
      try {
        await api.post(`/projects/${item.project_id}/checklist/${creee.current}/upload-completed`, formulaire)
      } catch (err) {
        await gestes.relire()       // sa ligne se montre parmi les pièces ajoutées, à compléter là ou ici
        throw err
      }
      creee.current = null
    }, `La version ${NOMS[voulu]} n’a pas pu être déposée.`)
  }

  return (
    <div data-format-demande="" className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 break-words text-sm text-fg-2">
      <span>{phraseFormat(format)}{lue && lue !== source ? ` (${lue})` : ''}</span>
      {reste && (
        <>
          {format.formats.includes(reste) && <span className="font-medium text-ambre-ink">Version {NOMS[reste]} à joindre</span>}
          <Bouton variante="lien" disabled={gestes.enCours !== null} enCours={gestes.enCours === 'version-jointe'} libelleEnCours="Dépôt…"
            aria-label={`Déposer la version ${NOMS[reste]}\u00a0: ${piece}`} onClick={() => entree.current?.click()}>
            <Upload aria-hidden size={14} strokeWidth={1.5} />
            Déposer la version {NOMS[reste]}
          </Bouton>
          <EntreeFichier ref={entree} accept={FICHIERS[reste]} onChange={(e) => {
            const fichier = e.target.files?.[0]
            e.target.value = ''
            if (fichier) deposer(fichier, reste)
          }} />
        </>
      )}
    </div>
  )
}
