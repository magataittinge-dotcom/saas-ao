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

/** Tout en bas de l'écran, pour un plan de l'acheteur mal lu : revenir aux parties A, B et C. */
export function AutrePlan({ onPrendre }: { onPrendre: () => void }) {
  return (
    <SectionEtape
      titre="Un autre plan"
      description="Ces chapitres sont ceux que le dossier donne. S’ils ont été mal lus, le plan habituel range le mémoire en parties A, B et C."
    >
      <div><Bouton variante="secondaire" onClick={onPrendre}>Prendre le plan habituel</Bouton></div>
    </SectionEtape>
  )
}

/** La question avant de changer de plan : ce qui change, ce qui est gardé, et ce que l'offre risque hors du plan de l'acheteur. */
export function ConfirmerPlan({ vers, plan, enCours, erreur, onFermer, onConfirmer }: {
  /** Le plan à prendre. */
  vers: ModeleDePlan
  plan: PlanAcheteur
  enCours: boolean
  erreur: boolean
  onFermer: () => void
  onConfirmer: () => void
}) {
  const habituel = vers === 'habituel'
  const chapitres = `${plan.chapitres} chapitres`
  return (
    <DialogueConfirmation
      ouvert
      onOuvert={(o) => { if (!o) onFermer() }}
      titre={habituel ? 'Prendre le plan habituel\u00a0?' : 'Suivre le plan de l’acheteur\u00a0?'}
      description={habituel
        ? `Le mémoire sera rangé en parties A, B et C, et non dans les ${chapitres} que le dossier donne\u00a0: l’offre peut perdre des points, ou être écartée.`
        : `Votre mémoire sera rangé dans ses ${chapitres}, sous ses titres et dans son ordre.`}
      libelleConfirmer={habituel ? 'Prendre le plan habituel' : 'Suivre le plan de l’acheteur'}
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
