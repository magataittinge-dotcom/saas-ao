import { useRef } from 'react'
import { Upload } from 'lucide-react'
import { Sigle } from '@/components/common/Sigle'
import EntreeFichier from '@/components/depot/EntreeFichier'
import { SectionEtape } from '@/components/etape'
import LigneARemplir, { FORMATS_REMPLIS, estDevis } from '@/components/project/LigneARemplir'
import { LignePiece, ListePieces } from '@/components/project/LignePiece'
import { Bouton } from '@/components/ui/bouton'
import { useGeste } from '@/hooks/useGestesPiece'
import { api } from '@/services/api'
import { espacesFr } from '@/lib/espacesFr'
import { nomARemplir } from '@/lib/nomsPieces'
import type { ChecklistItem } from '@/types'

const auForfait = (l: ChecklistItem) => l.document_type_required.startsWith('dpgf')

/** Le règlement demande des prix unitaires (BPU, DQE) et l'acheteur a fourni un prix au forfait (DPGF) pour ce lot, ou l'inverse : le tableau fourni.
 * La ligne qui a sa propre trame le dit d'abord (`provenance`). */
export function fourniALaPlace(item: ChecklistItem, lignes: ChecklistItem[]): string | undefined {
  const autre = lignes.find((l) => l.template_project_doc_id && auForfait(l) !== auForfait(item) && (!l.lot || !item.lot || l.lot === item.lot))
  return autre && espacesFr(nomARemplir(autre))
}

/**
 * Les tableaux de prix (DPGF, BPU, DQE), à remplir et à déposer : la même section aux étapes Pièces et Déposer. Ils avaient deux
 * portes qui s'ignoraient : le dossier pouvait partir avec deux tableaux, donc deux prix, ou en réclamer un déjà déposé.
 */
export default function TableauxDePrix({ projectId, lignes, echeance, onOpenSource, ajout }: {
  projectId: string
  lignes: ChecklistItem[]
  echeance?: string | null
  onOpenSource?: (item: ChecklistItem) => void
  /** Étape Déposer : aucun tableau n'est demandé, l'entreprise peut en joindre un, à ce lot. */
  ajout?: { lot: string }
}) {
  if (lignes.length === 0 && !ajout) return null
  return (
    <SectionEtape
      titre="Tableaux de prix"
      description={lignes.length > 0 && lignes.every(estDevis) ? 'Le dossier demande un devis et ne donne pas de tableau à remplir\u00a0: établissez le vôtre, puis déposez-le ici ou glissez-le sur sa ligne. En Excel, Synorix vérifie sa forme (lignes remplies, total lu). Il ne commente jamais vos prix.' : lignes.length > 0 && !lignes.some((l) => l.template_project_doc_id) ? 'Remplissez votre tableau, puis déposez-le ici ou glissez-le sur sa ligne. En Excel, Synorix vérifie sa forme (lignes remplies, total lu). Il ne commente jamais vos prix.' : lignes.length > 0 ? <>Le <Sigle code="DPGF" /> ou les <Sigle code="BPU" /> de l’acheteur&nbsp;: téléchargez la trame, remplissez-la, puis déposez-la ici ou glissez-la sur sa ligne. Synorix vérifie la forme du tableau (lignes remplies, total lu, lignes et quantités de l’acheteur inchangées). Il ne commente jamais vos prix.</> : undefined}
    >
      <ListePieces>
        {lignes.length > 0
          ? lignes.map((l) => <LigneARemplir key={l.id} item={l} echeance={echeance} onOpenSource={onOpenSource} tableauFourni={fourniALaPlace(l, lignes)} />)
          : <AjouterUnTableau projectId={projectId} params={ajout} />}
      </ListePieces>
    </SectionEtape>
  )
}

/** Le dossier n'a pas de tableau de prix et le règlement n'en demande pas : l'entreprise peut joindre le sien, il prend sa ligne. */
function AjouterUnTableau({ projectId, params }: { projectId: string; params?: { lot: string } }) {
  const { enCours, changer, pied } = useGeste(projectId)
  const entree = useRef<HTMLInputElement>(null)
  const recevoir = (fichiers: File[]) => {
    if (!fichiers[0]) return
    const formulaire = new FormData()
    formulaire.append('file', fichiers[0])
    void changer('depot', () => api.post(`/projects/${projectId}/dpgf-upload`, formulaire, { params }), 'Le tableau n’a pas pu être déposé.')
  }
  return (
    <LignePiece
      id="ajout"
      nom="Votre tableau de prix"
      sous={<>
        <p className="mt-0.5 text-sm text-fg-2">Le dossier de l’acheteur ne contient pas de tableau de prix&nbsp;: déposez le vôtre si le règlement en demande un.</p>
        <EntreeFichier ref={entree} accept={FORMATS_REMPLIS} onChange={(e) => {
          const fichiers = Array.from(e.target.files ?? [])
          e.target.value = ''
          recevoir(fichiers)
        }} />
      </>}
      etat={null}
      actions={(
        <Bouton variante="secondaire" enCours={enCours !== null} libelleEnCours="Dépôt…" onClick={() => entree.current?.click()}>
          <Upload aria-hidden size={16} strokeWidth={1.5} />
          Déposer un tableau
        </Bouton>
      )}
      pied={pied}
      onFichiers={enCours ? undefined : recevoir}
    />
  )
}
