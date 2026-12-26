import { useRef, useState } from 'react'
import { FolderOpen, Plus, Upload } from 'lucide-react'
import EntreeFichier from '@/components/depot/EntreeFichier'
import { SectionEtape } from '@/components/etape'
import LigneARemplir, { FORMATS_REMPLIS } from '@/components/project/LigneARemplir'
import { ListePieces } from '@/components/project/LignePiece'
import { LigneDuCoffre } from '@/components/project/CandidatureSectionVault'
import { Bouton } from '@/components/ui/bouton'
import { GroupeRadio } from '@/components/ui/case'
import { Champ, GroupeChamp } from '@/components/ui/champ'
import { Dialogue } from '@/components/ui/dialogue'
import { Message } from '@/components/ui/message'
import { useGeste } from '@/hooks/useGestesPiece'
import { messageErreur } from '@/lib/erreurs'
import { api } from '@/services/api'
import type { ChecklistItem } from '@/types'

type Cote = 'candidature' | 'offre'
/** Comme services/pieces_ajoutees.py. */
const NOM_MAX = 200

/**
 * Les pièces que l'entreprise ajoute elle-même : ce que Synorix n'a pas relevé dans le règlement, ou ce qu'elle veut joindre de plus.
 * Leurs lignes sont celles des autres pièces ; elles seules se retirent de la liste.
 */
export default function PiecesAjoutees({ projectId, lot, items, echeance, onPickFromVault }: {
  projectId: string
  /** Le lot que l'écran montre : le serveur refuse l'ajout si un autre est maintenant ouvert. */
  lot: string
  items: ChecklistItem[]
  echeance?: string | null
  onPickFromVault: (item: ChecklistItem) => void
}) {
  const [ouvert, setOuvert] = useState(false)
  return (
    <SectionEtape
      titre="Pièces que vous ajoutez"
      description="Ce que cette liste ne montre pas, ou ce que vous voulez joindre de plus&nbsp;: un planning, un certificat, un tableau de prix signé en PDF."
      action={<Bouton variante="secondaire" onClick={() => setOuvert(true)}><Plus aria-hidden size={16} strokeWidth={1.5} />Ajouter une pièce</Bouton>}
    >
      {items.length > 0 && (
        <ListePieces>
          {items.map((i) => i.source_kind === 'vault'
            ? <LigneDuCoffre key={i.id} item={i} echeance={echeance} onPick={() => onPickFromVault(i)} />
            : <LigneARemplir key={i.id} item={i} echeance={echeance} />)}
        </ListePieces>
      )}
      {ouvert && (
        <Dialogue ouvert onOuvert={setOuvert} titre="Ajouter une pièce" taille="petit">
          <AjoutDePiece projectId={projectId} lot={lot} onFini={() => setOuvert(false)} onPickFromVault={onPickFromVault} />
        </Dialogue>
      )}
    </SectionEtape>
  )
}

/** Son nom, le côté du dossier où elle part, puis d'où elle vient : un fichier à déposer, ou le coffre-fort. */
export function AjoutDePiece({ projectId, lot, onFini, onPickFromVault }: {
  projectId: string
  lot: string
  onFini: () => void
  onPickFromVault: (item: ChecklistItem) => void
}) {
  const { relire } = useGeste(projectId)
  const [nom, setNom] = useState('')
  const [cote, setCote] = useState<Cote>('offre')
  const [enCours, setEnCours] = useState<'fichier' | 'coffre' | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)
  const entree = useRef<HTMLInputElement>(null)
  // Le fichier refusé (format, taille), la ligne est déjà là : un nouvel essai y dépose l'autre fichier, sans en créer une seconde.
  const creee = useRef<ChecklistItem | null>(null)

  const ajouter = async (origine: 'fichier' | 'coffre', suite: (ligne: ChecklistItem) => Promise<unknown>, defaut: string) => {
    setErreur(null)
    setEnCours(origine)
    try {
      creee.current ??= (await api.post<ChecklistItem>(`/projects/${projectId}/checklist`, { nom, dossier: cote, origine }, { params: { lot } })).data
      await suite(creee.current)
      await relire()
      onFini()
    } catch (err) {
      if (creee.current) await relire()
      setErreur(await messageErreur(err, defaut))
    } finally {
      setEnCours(null)
    }
  }
  const deposer = (fichier: File) => ajouter('fichier', (ligne) => {
    const formulaire = new FormData()
    formulaire.append('file', fichier)
    return api.post(`/projects/${projectId}/checklist/${ligne.id}/upload-completed`, formulaire)
  }, 'Le fichier n’a pas pu être déposé.')
  const choisir = () => ajouter('coffre', async (ligne) => { onPickFromVault(ligne) }, 'La pièce n’a pas pu être ajoutée.')

  const pret = nom.trim() !== '' && enCours === null
  const fige = enCours !== null || creee.current !== null
  return (
    <>
      <GroupeChamp libelle="Nom de la pièce">
        <Champ value={nom} maxLength={NOM_MAX} disabled={fige} autoComplete="off" placeholder="Planning d’exécution" onChange={(e) => setNom(e.target.value)} />
      </GroupeChamp>
      <div className="grid gap-1">
        <p className="text-xs font-medium text-fg-2">Où la ranger dans votre dossier</p>
        <GroupeRadio libelle="Où la ranger dans votre dossier" valeur={cote} onChange={setCote} disabled={fige}
          options={[{ valeur: 'offre', libelle: 'Avec l’offre' }, { valeur: 'candidature', libelle: 'Avec la candidature' }]} />
      </div>
      {erreur && <Message ton="erreur" onFermer={() => setErreur(null)}>{erreur}</Message>}
      <EntreeFichier ref={entree} accept={FORMATS_REMPLIS} onChange={(e) => {
        const fichier = e.target.files?.[0]
        e.target.value = ''
        if (fichier) void deposer(fichier)
      }} />
      <div className="flex flex-wrap justify-end gap-2 max-[768px]:flex-col-reverse max-[768px]:[&>*]:w-full">
        {creee.current === null && (
          <Bouton variante="secondaire" disabled={!pret} enCours={enCours === 'coffre'} libelleEnCours="Ajout…" onClick={() => { void choisir() }}>
            <FolderOpen aria-hidden size={16} strokeWidth={1.5} />
            Choisir au coffre-fort
          </Bouton>
        )}
        <Bouton variante="principal" disabled={!pret} enCours={enCours === 'fichier'} libelleEnCours="Dépôt…" onClick={() => entree.current?.click()}>
          <Upload aria-hidden size={16} strokeWidth={1.5} />
          Déposer un fichier
        </Bouton>
      </div>
    </>
  )
}
