import EtatElement from '@/components/etape/EtatElement'
import { usePreflight } from '@/components/project/MemoirePreflight'
import { Bouton } from '@/components/ui/bouton'
import { dateLongue } from '@/lib/carteAO'
import { enumerer } from '@/lib/depotDossier'
import type { PhaseTravaux } from '@/lib/planningTravaux'
import type { SourceFait } from '@/types'

/** Ce que le serveur a lu dans le planning joint au dossier ; `debut` est nul quand aucune date ne s'y relève (dessiné, scanné). */
export interface PlanningLu {
  debut: string | null
  fin: string | null
  semaines: number | null
  /** Les dates de ce lot ; sinon celles de tous les travaux. */
  du_lot: boolean
  /** Les travaux du lot, prêts à reprendre dans le planning du mémoire. */
  phases: PhaseTravaux[]
  /** Quand aucune ligne ne nomme le lot : celles qui nomment un de ses ouvrages. */
  taches: { nom: string; debut: string; fin: string }[]
  source: SourceFait
}

interface Props {
  projectId: string
  delai: string
  onDelai: (delai: string) => void
  onVoirSource: (source: SourceFait) => void
}

/** « Pose des faux plafonds, du 15 juin au 28 juin 2027 ». */
const tache = ({ nom, debut, fin }: PlanningLu['taches'][number]) => {
  const [du, au] = [debut, fin].map((iso) => dateLongue(iso).split(' ').slice(1))
  return `«\u00a0${nom}\u00a0» ${du.join(' ') === au.join(' ') ? `le ${au.join(' ')}` : `du ${(du[2] === au[2] ? du.slice(0, 2) : du).join(' ')} au ${au.join(' ')}`}`
}

const semaines = (n: number) => `${n} semaine${n > 1 ? 's' : ''}`

/** À côté du délai que l'entreprise annonce : ce que l'acheteur prévoit, ou qu'il faut ouvrir son planning avant de répondre. */
export default function PlanningAcheteur({ projectId, delai, onDelai, onVoirSource }: Props) {
  const { data, isError, refetch } = usePreflight(projectId)
  if (isError && !data) {
    return (
      <p className="flex flex-wrap items-center gap-x-4 text-sm text-fg-2">
        Le planning de l’acheteur n’a pas pu être relevé.
        <Bouton variante="lien" onClick={() => void refetch()}>Réessayer</Bouton>
      </p>
    )
  }
  const planning = data?.planning_acheteur
  if (!planning) return null
  const { debut, fin, semaines: nombre, du_lot, taches, source } = planning
  const voir = () => onVoirSource(source)
  if (!debut || !fin || !nombre) {
    return <EtatElement etat="a-verifier" source={{ libelle: null, onVoir: voir }}
      texte={`Aucune date relevée dans «\u00a0${source.document}\u00a0»\u00a0: ouvrez-le avant d’indiquer votre délai.`} />
  }
  const duree = semaines(nombre)
  return (
    <p data-planning-acheteur="" className="flex flex-wrap items-center gap-x-4 text-sm text-fg-2">
      <span className="min-w-0 break-words">
        Planning de l’acheteur&nbsp;: {du_lot ? 'les travaux de votre lot vont' : 'l’ensemble des travaux va'} du {dateLongue(debut)} au {dateLongue(fin)}, soit {duree}.
        {taches.length > 0 && ` Il y place ${enumerer(taches.map(tache))}.`}
      </span>
      <Bouton variante="lien" onClick={voir}>Voir dans le dossier</Bouton>
      {du_lot && delai.trim() !== duree && <Bouton variante="lien" onClick={() => onDelai(duree)}>Indiquer {duree}</Bouton>}
    </p>
  )
}
