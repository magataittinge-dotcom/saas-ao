// Un dossier déposé fichier par fichier peut atteindre la limite d'envois par minute : le serveur dit alors quand reprendre
// (`Retry-After`), et l'envoi reprend seul. Avant, chaque fichier refusé était perdu : au client de le voir et de le redéposer.
import axios from 'axios'

/** Au-delà, l'écran n'attend pas à la place du client : le refus se dit. */
const ATTENTE_MAX_S = 120
const ESSAIS_MAX = 4

/** Les secondes demandées par le serveur avant un nouvel envoi ; null si ce refus n'est pas une demande de patienter. */
export function attenteDemandee(err: unknown): number | null {
  const reponse = axios.isAxiosError(err) ? err.response : undefined
  if (reponse?.status !== 429 && reponse?.status !== 503) return null
  const secondes = Number(reponse.headers?.['retry-after'])
  return secondes > 0 && secondes <= ATTENTE_MAX_S ? Math.ceil(secondes) : null
}

/** Envoie ; si le serveur demande de patienter, attend et renvoie. `dire` reçoit les secondes qui restent, puis 0 à la reprise. */
export async function envoyerEnPatientant<T>(envoyer: () => Promise<T>, dire: (secondes: number) => void): Promise<T> {
  for (let essai = 1; ; essai++) {
    try {
      return await envoyer()
    } catch (err) {
      const attente = essai < ESSAIS_MAX ? attenteDemandee(err) : null
      if (attente === null) throw err
      // L'heure fait foi, pas le nombre de tours : le navigateur ralentit les minuteries d'un onglet caché.
      const reprise = Date.now() + attente * 1000
      for (let reste = attente; reste > 0; reste = Math.ceil((reprise - Date.now()) / 1000)) {
        dire(reste)
        await new Promise((suite) => { setTimeout(suite, 1000) })
      }
      dire(0)
    }
  }
}
