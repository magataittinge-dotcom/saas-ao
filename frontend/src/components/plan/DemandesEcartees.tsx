import { Plus } from 'lucide-react'
import { EtatElement, SectionEtape } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { Carte } from '@/components/ui/carte'
import type { SourcePlan, demandesEcartees } from '@/lib/planMemoire'
import { libelleSource } from './FichePartie'

/** Ce que le dossier demande et que le plan ne retient pas, avec sa source ; un geste le remet à sa place. Rien quand tout y est. */
export default function DemandesEcartees({ demandes, onRemettre, onVoirSource }: {
  demandes: ReturnType<typeof demandesEcartees>
  onRemettre: (cle: string) => void
  onVoirSource: (source: SourcePlan) => void
}) {
  if (demandes.length === 0) return null
  return (
    <SectionEtape titre="Ce que l’acheteur demande" description="Le dossier demande ces parties et votre plan ne les retient pas.">
      <Carte sansMarge>
        <ul aria-label="Ce que l’acheteur demande, hors du plan">
          {demandes.map(({ cle, titre, source }) => (
            <li key={cle} data-ecartee={cle} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-bord px-4 py-3 first:border-t-0 sm:px-5">
              <div className="min-w-0 flex-1 basis-64">
                <p className="break-words text-sm font-medium text-fg">{titre}</p>
                <EtatElement
                  etat="a-couvrir" className="mt-1"
                  source={{ libelle: libelleSource(source), onVoir: source.document ? () => onVoirSource(source) : undefined }}
                />
              </div>
              <Bouton variante="secondaire" onClick={() => onRemettre(cle)} aria-label={`Remettre dans le plan\u00a0: ${titre}`}>
                <Plus aria-hidden /> Remettre dans le plan
              </Bouton>
            </li>
          ))}
        </ul>
      </Carte>
    </SectionEtape>
  )
}
