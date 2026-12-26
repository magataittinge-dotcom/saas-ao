import type { ChecklistItem } from '@/types'
import { SectionEtape } from '@/components/etape'
import LigneARemplir from '@/components/project/LigneARemplir'
import { LigneDuCoffre } from '@/components/project/CandidatureSectionVault'
import { ListePieces } from '@/components/project/LignePiece'
import { demandeDe } from '@/lib/statutPiece'

/**
 * Ce que le dépôt n'exige pas, à la fin de l'étape : les pièces à réunir maintenant se voient d'abord. Un règlement réel en demandait
 * une seule au dépôt et vingt au candidat retenu ou selon le cas : elle se cherchait au milieu des autres. Rien n'est caché : une
 * pièce se prépare ici en avance, avec les mêmes gestes.
 */
export default function AutresPieces({ items, onPickFromVault, onOpenSource, echeance }: {
  items: ChecklistItem[]
  onPickFromVault: (item: ChecklistItem) => void
  onOpenSource?: (item: ChecklistItem) => void
  /** Date limite de remise (AAAA-MM-JJ). */
  echeance?: string | null
}) {
  const attribution = items.filter((i) => demandeDe(i) === 'attribution')
  const selonLeCas = items.filter((i) => demandeDe(i) !== 'attribution')
  const section = (titre: string, description: string, lignes: ChecklistItem[]) => lignes.length > 0 && (
    <SectionEtape titre={titre} description={description}>
      <ListePieces>
        {lignes.map((item) => (item.document_group === 'completer'
          ? <LigneARemplir key={item.id} item={item} echeance={echeance} onOpenSource={onOpenSource} />
          : <LigneDuCoffre key={item.id} item={item} echeance={echeance} onOpenSource={onOpenSource} onPick={() => onPickFromVault(item)} />))}
      </ListePieces>
    </SectionEtape>
  )
  return (
    <>
      {section('Selon votre cas', 'Facultatives, ou demandées seulement dans le cas que le règlement décrit.', selonLeCas)}
      {section('Pour l’attribution', 'L’acheteur les demande à l’entreprise retenue\u00a0: elles ne sont pas exigées au dépôt.', attribution)}
    </>
  )
}
