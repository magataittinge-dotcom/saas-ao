import { useClerk } from '@clerk/clerk-react'
import EcranEnChargement from '@/components/common/EcranEnChargement'
import { ConnexionInterrompue, ServiceConnexionMuet } from './EcransHorsRouteur'

export type EcranSession = 'attente' | 'hors-ligne' | 'service-muet'

/**
 * L'écran d'une adresse connectée tant que Clerk ne sait pas qui est là. Seul l'échec de Clerk (`error` : son script n'est
 * pas arrivé) sort de l'attente : hors ligne, l'écran qui se relève seul ; sinon, celui qui dit que le service de connexion
 * ne répond pas. Tout autre état attend sur un squelette : jamais une page blanche.
 */
export function ecranSansSession(statut: string | undefined, enLigne: boolean): EcranSession {
  if (statut !== 'error') return 'attente'
  return enLigne ? 'service-muet' : 'hors-ligne'
}

/** Le squelette d'un écran posé seul dans la page, hors de la coquille : il garde les marges de la page, au téléphone aussi. */
export function AttenteEcran() {
  return <div className="conteneur py-6"><EcranEnChargement /></div>
}

export function EcranSansSession({ ecran }: { ecran: EcranSession }) {
  return ecran === 'attente' ? <AttenteEcran /> : ecran === 'hors-ligne' ? <ConnexionInterrompue /> : <ServiceConnexionMuet />
}

/** Posé par les routes connectées à la place de leur écran, le temps que `useAuth` sache qui est là. */
export function AttenteSession() {
  const { status } = useClerk()
  return <EcranSansSession ecran={ecranSansSession(status, typeof navigator === 'undefined' ? true : navigator.onLine)} />
}
