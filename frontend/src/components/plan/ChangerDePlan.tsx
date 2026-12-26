import { SectionEtape } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { DialogueConfirmation } from '@/components/ui/dialogue'
import { Message } from '@/components/ui/message'
import type { VuePlan } from '@/lib/planMemoire'
import { libelleSource } from './FichePartie'

export type ModeleDePlan = 'acheteur' | 'habituel'

type PlanAcheteur = NonNullable<VuePlan['plan_acheteur']>

/** Le dossier donne le plan du mémoire et celui de l'écran ne le suit pas : ce que l'offre risque, et le geste qui y remédie. */
export function PlanNonSuivi({ plan, onSuivre }: { plan: PlanAcheteur; onSuivre: () => void }) {
  return (
    <Message ton="attention" action={<Bouton variante="secondaire" onClick={onSuivre}>Suivre le plan de l’acheteur</Bouton>}>
      L’acheteur donne le plan du mémoire, en {plan.chapitres} chapitres ({libelleSource(plan.source)}). Le vôtre ne le suit pas&nbsp;: l’offre peut
      perdre des points, ou être écartée.
    </Message>
  )
}

const UN_PAR_CRITERE = 'Prendre un chapitre par critère'

/** Tout en bas de l'écran : revenir aux parties A, B et C, ou prendre un chapitre par critère que le règlement note. */
export function AutrePlan({ plan, onPrendre }: { plan: PlanAcheteur; onPrendre: (modele: ModeleDePlan) => void }) {
  const [description, libelle] = !plan.suivi
    ? [`Le règlement note ${plan.chapitres} critères en détail. Avec un chapitre pour chacun, celui qui note trouve chaque réponse à sa place.`, UN_PAR_CRITERE]
    : plan.origine === 'criteres'
      ? ['Aucun plan imposé n’a été relevé dans le dossier. Le plan habituel range le mémoire en parties A, B et C.', 'Prendre le plan habituel']
      : ['Ces chapitres sont ceux que le dossier donne. S’ils ont été mal lus, le plan habituel range le mémoire en parties A, B et C.', 'Prendre le plan habituel']
  return (
    <SectionEtape titre="Un autre plan" description={description}>
      <div><Bouton variante="secondaire" onClick={() => onPrendre(plan.suivi ? 'habituel' : 'acheteur')}>{libelle}</Bouton></div>
    </SectionEtape>
  )
}

/** Le titre, l'explication et le bouton de la question : ce qui change, et ce que l'offre risque hors du plan que l'acheteur demande. */
function question(vers: ModeleDePlan, { origine, chapitres }: PlanAcheteur): [titre: string, description: string, bouton: string] {
  if (vers === 'habituel') {
    return ['Prendre le plan habituel\u00a0?', origine === 'criteres'
      ? `Le mémoire sera rangé en parties A, B et C, et non en ${chapitres} chapitres, un par critère que le règlement note.`
      : `Le mémoire sera rangé en parties A, B et C, et non dans les ${chapitres} chapitres que le dossier donne\u00a0: l’offre peut perdre des points, ou être écartée.`,
    'Prendre le plan habituel']
  }
  return origine === 'criteres'
    ? [`${UN_PAR_CRITERE}\u00a0?`, `Votre mémoire sera rangé en ${chapitres} chapitres, un par critère que le règlement note, dans son ordre.`, UN_PAR_CRITERE]
    : ['Suivre le plan de l’acheteur\u00a0?', `Votre mémoire sera rangé dans ses ${chapitres} chapitres, sous ses titres et dans son ordre.`, 'Suivre le plan de l’acheteur']
}

/** La question avant de changer de plan. */
export function ConfirmerPlan({ vers, plan, enCours, erreur, onFermer, onConfirmer }: {
  /** Le plan à prendre. */
  vers: ModeleDePlan
  plan: PlanAcheteur
  enCours: boolean
  erreur: boolean
  onFermer: () => void
  onConfirmer: () => void
}) {
  const [titre, description, bouton] = question(vers, plan)
  return (
    <DialogueConfirmation
      ouvert
      onOuvert={(o) => { if (!o) onFermer() }}
      titre={titre}
      description={description}
      libelleConfirmer={bouton}
      libelleAnnuler="Garder ce plan"
      libelleEnCours="Un instant…"
      onConfirmer={onConfirmer}
      enCours={enCours}
      erreur={erreur ? 'Le plan n’a pas pu changer. Le vôtre est gardé\u00a0; réessayez dans un instant.' : null}
    >
      <p className="text-sm text-fg-2">Vos fiches et les parties que vous avez ajoutées sont gardées. Les titres et l’ordre des autres parties changent.</p>
    </DialogueConfirmation>
  )
}
