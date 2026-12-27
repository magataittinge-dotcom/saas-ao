/**
 * Le geste de chaque offre au mur d'abonnement (rapport E2E-2, bug 3). Le serveur refuse une seconde souscription (409) à une
 * organisation qui paie déjà : son offre est marquée « Votre offre », sans bouton, et changer d'offre passe par le portail de
 * paiement, comme dans Paramètres > Abonnement. Sans offre payante (essai) : la page de paiement, comme avant.
 * Une offre plus petite que la sienne n'a pas de bouton non plus : au quota, y passer ne rendrait pas une seule analyse.
 */
import { trouverOffre } from '@/lib/offres'

export type GesteOffre = 'paiement' | 'actuelle' | 'inferieure' | 'portail'

export function gesteOffre(planOrganisation: string | null | undefined, offreId: string): GesteOffre {
  const sienne = trouverOffre(planOrganisation)
  if (!sienne) return 'paiement'
  if (sienne.id === offreId) return 'actuelle'
  return (trouverOffre(offreId)?.analysesParMois ?? 0) < sienne.analysesParMois ? 'inferieure' : 'portail'
}
