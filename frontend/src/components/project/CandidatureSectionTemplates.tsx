import type { ChecklistItem } from '@/types'
import { SectionEtape } from '@/components/etape'
import LigneARemplir from '@/components/project/LigneARemplir'
import { ListePieces } from '@/components/project/LignePiece'
import { estCahier } from '@/lib/nomsPieces'

// Ordre d'affichage : acte d'engagement en tête, puis les formulaires de candidature, puis le reste ; à la fin, ce qui part sans rien déposer. Lot par lot quand il y en a
// plusieurs : c'est l'ordre du serveur, gardé.
const ORDRE_FORMULAIRES = ['acte_engagement_template', 'dc1_template', 'dc2_template', 'declaration_honneur']
const rang = (i: ChecklistItem) => {
  const idx = ORDRE_FORMULAIRES.indexOf(i.document_type_required)
  return idx !== -1 ? idx : ORDRE_FORMULAIRES.length + (estCahier(i) || i.cadre?.restantes.length === 0 ? 1 : 0)
}

export default function CandidatureSectionTemplates({ items, onOpenSource, echeance }: {
  items: ChecklistItem[]
  onOpenSource?: (item: ChecklistItem) => void
  /** Date limite de remise (AAAA-MM-JJ). */
  echeance?: string | null
}) {
  if (items.length === 0) return null
  return (
    <SectionEtape
      titre="Formulaires de l’acheteur"
      description="Téléchargez la trame de l’acheteur (ou le formulaire officiel), complétez-la, puis déposez-la ici ou glissez-la sur sa ligne."
    >
      <ListePieces>
        {[...items].sort((a, b) => rang(a) - rang(b)).map((item) => (
          <LigneARemplir key={item.id} item={item} echeance={echeance} onOpenSource={onOpenSource} />
        ))}
      </ListePieces>
    </SectionEtape>
  )
}
