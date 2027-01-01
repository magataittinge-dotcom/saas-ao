import { SectionEtape } from '@/components/etape'
import { Carte } from '@/components/ui/carte'
import { conditionDe, type PartiePlan, type VuePlan } from '@/lib/planMemoire'
import PartieHabituelle from './PartieHabituelle'

/**
 * La section « Parties habituelles, à ajouter si utile » : les parties du modèle que le plan ne retient pas par défaut,
 * en rangées à filet dans une seule carte (deux colonnes sur ordinateur). Rien ne s'affiche quand il n'y en a pas.
 */
export default function PartiesHabituelles({ parties, chapitres, onAjouter }: {
  parties: readonly PartiePlan[]
  chapitres: VuePlan['chapitres']
  onAjouter: (cle: string) => void
}) {
  if (parties.length === 0) return null
  return (
    <SectionEtape
      titre="Parties habituelles, à ajouter si utile"
      description="Le dossier ne demande pas ces parties : elles restent hors du plan. Ajoutez celles qui servent votre réponse ; chacune dit où elle ira."
    >
      <Carte sansMarge>
        <ul className="grid min-w-0 md:grid-cols-2 md:gap-x-6" aria-label="Parties habituelles, à ajouter si utile">
          {parties.map((p) => <PartieHabituelle key={p.cle} partie={p} condition={conditionDe(p, chapitres)} onAjouter={() => onAjouter(p.cle)} />)}
        </ul>
      </Carte>
    </SectionEtape>
  )
}
