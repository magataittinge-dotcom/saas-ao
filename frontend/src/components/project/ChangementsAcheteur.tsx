import { Bouton } from '@/components/ui/bouton'
import { SectionEtape } from '@/components/etape'
import { LigneDeFait, ListeDeFaits } from '@/components/project/ListeDeFaits'
import type { ExigencesDAdditif, PointChange } from '@/lib/additifs'
import { heureLisible, type SourceFait } from '@/lib/carteAO'

/**
 * « Ce que l'acheteur a changé » : chaque fait du marché qu'un additif ou une réponse modifie, avec sa valeur d'avant et le
 * passage qui le dit, puis les exigences que ces pièces ajoutent. Ailleurs, l'écran ne montre que la valeur du moment.
 */
export default function ChangementsAcheteur({ points, exigences, onVoir, onVoirExigences }: {
  points: readonly PointChange[]
  exigences: readonly ExigencesDAdditif[]
  onVoir: (s: SourceFait) => void
  onVoirExigences: (piece: string) => void
}) {
  if (points.length === 0 && exigences.length === 0) return null
  return (
    <SectionEtape titre="Ce que l’acheteur a changé" description="Ses additifs et ses réponses l’emportent sur le reste du dossier.">
      <ListeDeFaits>
        {points.map((p) => (
          <LigneDeFait key={p.fait} fait={p.fait} libelle={p.libelle} source={p.source} onVoir={onVoir}>
            {heureLisible(p.valeur)}
            <span className="block text-sm font-normal text-fg-2">{p.avant ? `${p.quoi ?? 'Avant'}\u00a0: ${heureLisible(p.avant)}` : 'Le dossier ne le disait pas.'}</span>
          </LigneDeFait>
        ))}
        {exigences.map(({ piece, nombre }) => (
          <LigneDeFait key={piece} fait="exigences" libelle="Exigences"
            action={<Bouton variante="lien" onClick={() => onVoirExigences(piece)}>{nombre > 1 ? 'Voir ces exigences' : 'Voir cette exigence'}</Bouton>}>
            {nombre} {nombre > 1 ? 'exigences ajoutées' : 'exigence ajoutée'} par «&nbsp;{piece}&nbsp;»
          </LigneDeFait>
        ))}
      </ListeDeFaits>
    </SectionEtape>
  )
}
