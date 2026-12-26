import { useQueryClient } from '@tanstack/react-query'
import PlanningTravaux from '@/components/memoire/PlanningTravaux'
import { usePhasesAcheteur } from '@/components/project/MemoirePreflight'
import { Bouton } from '@/components/ui/bouton'
import type { PhaseTravaux } from '@/lib/planningTravaux'
import { api } from '@/services/api'

/** Sous la partie qui porte le planning, une fois le mémoire rédigé : le poser, le changer ou le retirer, sans rien faire rédiger. */
export default function PlanningDuMemoire({ projectId, params, phases, desactive, onRange }: {
  projectId: string
  params: { lot: string }
  phases: readonly PhaseTravaux[]
  desactive: boolean
  /** Le serveur l'a rangé : le mémoire est relu. */
  onRange: () => void
}) {
  const client = useQueryClient()
  const { phases: acheteur, echec, relire } = usePhasesAcheteur(projectId)
  const ranger = async (nouvelles: PhaseTravaux[]) => {
    await api.put(`/projects/${projectId}/memoire/planning`, { phases: nouvelles }, { params })
    onRange()
    void client.invalidateQueries({ queryKey: ['relecture-memoire', projectId] })
  }
  return (
    <div className="mt-6 border-t border-bord pt-3">
      <PlanningTravaux phases={phases} acheteur={acheteur} ou="ici, dans le Word et le PDF" onEnregistrer={ranger} desactive={desactive} />
      {echec && phases.length === 0 && <Bouton variante="lien" onClick={() => void relire()}>Relire le planning de l’acheteur</Bouton>}
    </div>
  )
}
