import { DialogueConfirmation } from '@/components/ui/dialogue'
import { libelleLancer, paragraphesConfirmation, type Estimation } from '@/lib/coutAnalyse'

/** Ce que la fenêtre annonce : le chiffre du serveur, le nombre de lots choisis, la phrase du serveur après un 412. */
export interface DevisAConfirmer {
  devis: Estimation
  nbLots: number
  phraseServeur: string | null
}

/**
 * La confirmation du coût, demandée avant l'appel dès que l'analyse compte pour plus d'une analyse (1a-3). C'est le dialogue du
 * système (piège de focus, Échap, « Annuler » à gauche) : le coût, ce qu'il en reste, puis le moyen de payer moins. « Annuler »
 * ne décompte rien. Après un refus 412 (le dossier a changé), la même fenêtre se rouvre avec le nouveau chiffre.
 */
export default function ConfirmationLecture({ demande, onAnnuler, onConfirmer }: {
  demande: DevisAConfirmer | null
  onAnnuler: () => void
  onConfirmer: () => void
}) {
  const [cout, ...suite] = demande ? paragraphesConfirmation(demande.devis, demande.nbLots, demande.phraseServeur) : ['']
  return (
    <DialogueConfirmation
      ouvert={demande !== null}
      onOuvert={(ouvert) => { if (!ouvert) onAnnuler() }}
      titre={`Lancer l’analyse de ce dossier\u00a0?`}
      description={cout}
      libelleConfirmer={demande ? libelleLancer(demande.devis.unites) : 'Lancer'}
      onConfirmer={onConfirmer}
    >
      {suite.filter(Boolean).map((p) => <p key={p} className="text-sm text-fg-2">{p}</p>)}
    </DialogueConfirmation>
  )
}
