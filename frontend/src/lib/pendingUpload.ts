// C15 — passage des fichiers du DCE déposés à la création de l'AO vers StepUpload.
// Un File ne survit pas à la navigation via l'URL/sessionStorage : on le passe en mémoire, consommé une seule fois au
// montage de StepUpload, avec ce que le navigateur en a écarté : l'écran de dépôt le dit.
import { TOUT_EST_PARTI, type NonEnvoyes } from '@/lib/formatsDepot'

export interface DepotEnAttente { fichiers: File[]; ecartes: NonEnvoyes }

let enAttente: DepotEnAttente | null = null

export function setPendingUpload(fichiers: readonly File[], ecartes: NonEnvoyes = TOUT_EST_PARTI) {
  enAttente = { fichiers: [...fichiers], ecartes }
}

export function takePendingUpload(): DepotEnAttente | null {
  const depot = enAttente
  enAttente = null
  return depot
}
