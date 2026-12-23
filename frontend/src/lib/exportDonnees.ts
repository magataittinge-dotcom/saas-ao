/**
 * « Exporter mes données » (Paramètres > Compte) : une archive avec tous les fichiers de l'entreprise, ses mémoires en
 * Word et ses données (CGV § 7.3 et 7.4). Les phrases vivent ici, les routes dans backend/routers/users.py et file_serve.py.
 */
import axios from 'axios'
import { api, API_URL } from '@/services/api'
import { messageErreur } from './erreurs'
import { tailleFichier } from './tailleFichier'

/** Réponse de POST /users/me/export : l'adresse de l'archive, valable deux minutes, et ce qu'elle contiendra. */
export interface ArchivePrete {
  url: string
  fichiers: number
  octets: number
}

/** Le serveur le refuse aussi (403) : l'archive porte les données de toute l'entreprise. */
export const PHRASE_MEMBRE_EXPORT = 'L’export des données est réservé à l’administrateur de votre entreprise : adressez-vous à lui.'

export function phraseExport({ fichiers, octets }: Pick<ArchivePrete, 'fichiers' | 'octets'>): string {
  const quoi = fichiers === 0 ? 'vos données' : fichiers === 1 ? '1 fichier' : `${fichiers.toLocaleString('fr-FR')} fichiers`
  const taille = tailleFichier(octets)
  return `Téléchargement commencé : ${quoi}${taille && `, ${taille}`}. Votre navigateur vous dit quand il est terminé.`
}

export async function messageRefusExport(err: unknown): Promise<string> {
  if (axios.isAxiosError(err) && err.response?.status === 429) return 'Vous avez déjà demandé plusieurs copies : réessayez dans une heure.'
  return messageErreur(err, 'La copie de vos données n’a pas pu être préparée. Réessayez dans un instant.')
}

/**
 * Demande l'archive, puis laisse le navigateur la télécharger : elle peut peser des gigaoctets, elle ne passe jamais par
 * la mémoire de la page. Un lien, et non un changement d'adresse : un refus du serveur est un téléchargement en échec,
 * pas une page blanche à la place de Synorix.
 */
export async function exporterMesDonnees(): Promise<string> {
  const { data } = await api.post<ArchivePrete>('/users/me/export')
  const lien = document.createElement('a')
  lien.href = `${API_URL}${data.url}`
  lien.download = ''      // le nom du fichier est celui que donne le serveur
  document.body.appendChild(lien)
  lien.click()
  lien.remove()
  return phraseExport(data)
}
