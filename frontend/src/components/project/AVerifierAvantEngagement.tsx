import { ArrowDown } from 'lucide-react'
import { Bouton } from '@/components/ui/bouton'
import { SectionEtape } from '@/components/etape'
import { LigneDeFait, ListeDeFaits } from '@/components/project/ListeDeFaits'
import type { PointAVerifier } from '@/lib/resumeAO'
import type { SourceFait } from '@/lib/carteAO'

/**
 * « À vérifier avant de vous engager » : ce que le dossier impose et qui engage l'entreprise (délai, visite, variantes,
 * garanties, pénalités…), regroupé, chacun avec sa source. Les pénalités tiennent en une ligne et un lien : leur détail vit
 * dans le bloc « Trésorerie du marché » (V3). Aucun avis, aucun chiffre de prix. Le titre dit déjà que tout ici est à
 * vérifier : aucune pastille.
 */
export default function AVerifierAvantEngagement({ points, onVoir, onVoirPenalites }: {
  points: readonly PointAVerifier[]
  onVoir?: (s: SourceFait) => void
  onVoirPenalites?: () => void
}) {
  if (points.length === 0) return null
  return (
    <SectionEtape titre="À vérifier avant de vous engager">
      <ListeDeFaits>
        {points.map((p) => (
          <LigneDeFait key={p.id} fait={p.id} libelle={p.libelle} source={p.source} onVoir={onVoir}>
            {p.valeur}
            {p.precision && <p className="text-sm font-normal text-fg-2">{p.precision}</p>}
            {p.versTresorerie && onVoirPenalites && (
              <Bouton variante="lien" className="ml-3" onClick={onVoirPenalites}>Voir les pénalités <ArrowDown size={14} aria-hidden /></Bouton>
            )}
          </LigneDeFait>
        ))}
      </ListeDeFaits>
    </SectionEtape>
  )
}
