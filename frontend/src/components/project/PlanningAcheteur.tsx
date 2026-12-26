import EtatElement from '@/components/etape/EtatElement'
import { usePreflight } from '@/components/project/MemoirePreflight'
import { Bouton } from '@/components/ui/bouton'
import { dateLongue } from '@/lib/carteAO'
import { enumerer } from '@/lib/depotDossier'
import type { PhaseTravaux } from '@/lib/planningTravaux'
import type { SourceFait } from '@/types'

/** Ce que le serveur a lu dans le planning joint au dossier ; `semaines` est nul quand rien ne s'y relève (scanné, dessiné à la main). */
export interface PlanningLu {
  debut: string | null
  fin: string | null
  /** Sans année écrite, pas de dates : sa première et sa dernière semaine, telles que l'acheteur les numérote. */
  numeros: [number, number] | null
  semaines: number | null
  /** Les travaux de ce lot, ou du marché quand il n'a pas de lots ; sinon ceux de toutes les entreprises. */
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

/** « vont du lundi 10 mai 2027 au vendredi 18 juin 2027 », ou « occupent les semaines 9 à 26 » quand l'année n'est pas écrite. */
function periode({ debut, fin, numeros, du_lot }: PlanningLu, lot: string | null): string | null {
  const sujet = !du_lot ? 'l’ensemble des travaux' : lot ? 'les travaux de votre lot' : 'vos travaux'
  if (debut && fin) return `${sujet} ${du_lot ? 'vont' : 'va'} du ${dateLongue(debut)} au ${dateLongue(fin)}`
  if (!numeros) return null
  const [de, a] = numeros
  return `${sujet} ${du_lot ? 'occupent' : 'occupe'} ${de === a ? `la semaine ${de}` : `les semaines ${de} à ${a}`}`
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
  const { semaines: nombre, du_lot, taches, source } = planning
  const voir = () => onVoirSource(source)
  const quand = periode(planning, data.lot)
  if (!quand || !nombre) {
    return <EtatElement etat="a-verifier" source={{ libelle: null, onVoir: voir }}
      texte={`Aucune date relevée dans «\u00a0${source.document}\u00a0»\u00a0: ouvrez-le avant d’indiquer votre délai.`} />
  }
  const duree = semaines(nombre)
  return (
    <p data-planning-acheteur="" className="flex flex-wrap items-center gap-x-4 text-sm text-fg-2">
      <span className="min-w-0 break-words">
        Planning de l’acheteur&nbsp;: {quand}, soit {duree}.
        {taches.length > 0 && ` Il y place ${enumerer(taches.map(tache))}.`}
      </span>
      <Bouton variante="lien" onClick={voir}>Voir dans le dossier</Bouton>
      {du_lot && delai.trim() !== duree && <Bouton variante="lien" onClick={() => onDelai(duree)}>Indiquer {duree}</Bouton>}
    </p>
  )
}
