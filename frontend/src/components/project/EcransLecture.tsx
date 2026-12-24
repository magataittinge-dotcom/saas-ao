import SubscriptionWall from '@/components/common/SubscriptionWall'
import ProgressDisplay, { type StepDescriptor } from '@/components/common/ProgressDisplay'
import type { LectureEnCours } from '@/hooks/useLancerLecture'

// La fenêtre affichée dès le clic sur « Lire ce dossier ».
const ANALYSIS_STEPS_FOR_DISPLAY: StepDescriptor[] = [
  { key: 'preparation',     label: 'Analyse des documents',                 estimated_s: 2 },
  { key: 'analyzing_pass1', label: 'Analyse des exigences administratives', estimated_s: 50 },
  { key: 'analyzing_pass2', label: 'Analyse des exigences techniques',      estimated_s: 50 },
  { key: 'finalizing',      label: 'Finalisation',                          estimated_s: 5 },
]

/** La grille des offres (quota atteint, refus 402) et la fenêtre de progression de la lecture. */
export default function EcransLecture({ lecture }: { lecture: LectureEnCours }) {
  // Le flux est celui de tout ce qui se passe sur l'AO : « terminé » ou « en échec » y parlent d'un travail d'avant, jamais de
  // l'analyse qu'on est en train de lancer.
  const { step, progress, detail, phase } = lecture.analysisSse
  const enRoute = phase === 'in_progress'
  return (
    <>
      <SubscriptionWall open={lecture.showPaywall} onClose={lecture.fermerPaywall} feature="analysis" message={lecture.paywallMessage} />
      {lecture.isAnalyzing && (
        <ProgressDisplay
          variant="modal"
          title="Analyse du dossier en cours"
          steps={ANALYSIS_STEPS_FOR_DISPLAY}
          currentStep={enRoute ? step : null}
          progress={enRoute ? progress : 0}
          detail={enRoute ? detail : 'Synorix lance l’analyse du dossier.'}
          phase={enRoute ? phase : 'pending'}
          onCancel={lecture.annuler}
        />
      )}
    </>
  )
}
