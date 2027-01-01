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
  /** Quand il compte les mois du chantier (« M0 », « M1 »…) : son premier et son dernier mois. */
  mois: [number, number] | null
  semaines: number | null
  /** Les travaux de ce lot, ou du marché quand il n'a pas de lots ; sinon ceux de toutes les entreprises. */
  du_lot: boolean
  /** Les travaux du lot, à défaut ses ouvrages et les étapes de tous, prêts à reprendre dans le planning du mémoire. */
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

/** « vont du lundi 10 mai 2027 au vendredi 18 juin 2027 », ou « occupent les semaines 9 à 26 », « les mois 2 à 13 », sans année écrite. */
function periode({ debut, fin, numeros, mois, du_lot }: PlanningLu, lot: string | null): string | null {
  const sujet = !du_lot ? 'l’ensemble des travaux' : lot ? 'les travaux de votre lot' : 'vos travaux'
  if (debut && fin) return `${sujet} ${du_lot ? 'vont' : 'va'} du ${dateLongue(debut)} au ${dateLongue(fin)}`
  const occupe = `${sujet} ${du_lot ? 'occupent' : 'occupe'}`
  if (mois) return `${occupe} ${mois[0] === mois[1] ? `le mois ${mois[0]}` : `les mois ${mois[0]} à ${mois[1]}`}`
  if (!numeros) return null
  return `${occupe} ${numeros[0] === numeros[1] ? `la semaine ${numeros[0]}` : `les semaines ${numeros[0]} à ${numeros[1]}`}`
}

const semaines = (n: number) => `${n} semaine${n > 1 ? 's' : ''}`

/** « , dont 3 de travaux » : les passages du lot laissent des semaines vides entre eux. */
function dontTravaux({ du_lot, phases, semaines: total }: PlanningLu): string {
  const occupees = new Set(phases.flatMap((p) => Array.from({ length: p.duree_semaines ?? 0 }, (_, k) => (p.debut_semaine ?? 0) + k))).size
  return du_lot && occupees > 0 && total !== null && occupees < total ? `, dont ${occupees} de travaux` : ''
}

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
        Planning de l’acheteur&nbsp;: {quand}, soit {duree}{dontTravaux(planning)}.
        {taches.length > 0 && ` Il y place ${enumerer(taches.map(tache))}.`}
      </span>
      <Bouton variante="lien" onClick={voir}>Voir dans le dossier</Bouton>
      {du_lot && delai.trim() !== duree && <Bouton variante="lien" onClick={() => onDelai(duree)}>Indiquer {duree}</Bouton>}
    </p>
  )
}
