import type { AxiosResponse } from 'axios'
import { api } from '@/services/api'
import { typeAffichable } from '@/lib/adresseSure'
import { nomTrame } from '@/lib/nomTrame'

/** Un PDF ou une image se lit dans un onglet ; un Word ou un tableur se télécharge. */
export const seLitDansUnOnglet = (nom: string | null | undefined): boolean => /\.(pdf|png|jpe?g|webp|gif)$/i.test(nom ?? '')

/** Enregistre un fichier reçu du serveur, sous le nom qu'il lui donne (`secours` s'il n'en donne pas). */
export function enregistrerFichier({ data, headers }: Pick<AxiosResponse<Blob>, 'data' | 'headers'>, secours: string): void {
  // Une en-tête lue par axios n'est pas toujours un texte (liste, nombre) : seul un texte est pris.
  const texte = (valeur: unknown) => (typeof valeur === 'string' ? valeur : undefined)
  const url = URL.createObjectURL(new Blob([data]))
  const lien = document.createElement('a')
  lien.href = url
  lien.download = nomTrame(secours, { entete: texte(headers['content-disposition']), mime: texte(headers['content-type']) ?? data.type })
  lien.click()
  URL.revokeObjectURL(url)
}

/**
 * Télécharge une pièce d'un AO telle qu'elle a été déposée. La trame d'un formulaire s'ouvrait dans un onglet par `/preview`, qui
 * montre d'un Word sa copie en PDF : impossible à remplir.
 */
export async function telechargerPiece(projet: string, piece: string, secours: string): Promise<void> {
  enregistrerFichier(await api.get<Blob>(`/projects/${projet}/documents/${piece}/download`, { responseType: 'blob' }), secours)
}

/** Le formulaire que l'acheteur a mis en annexe de son règlement : cette page seule. */
export async function telechargerModele(projet: string, ligne: string, secours: string): Promise<void> {
  enregistrerFichier(await api.get<Blob>(`/projects/${projet}/checklist/${ligne}/modele`, { responseType: 'blob' }), secours)
}

/** Le tableau de prix que Synorix prépare quand le dossier n'a pas de trame : les ouvrages du cahier des charges, aucun prix. */
export async function telechargerTableauVierge(projet: string, ligne: string, secours: string): Promise<void> {
  enregistrerFichier(await api.get<Blob>(`/projects/${projet}/checklist/${ligne}/tableau-vierge`, { responseType: 'blob', timeout: 90_000 }), secours)
}

/** L'attestation d'acceptation du dossier, que l'acheteur demande sans en donner le modèle : une page au nom de l'entreprise. */
export async function telechargerAttestation(projet: string, ligne: string, secours: string): Promise<void> {
  enregistrerFichier(await api.get<Blob>(`/projects/${projet}/checklist/${ligne}/attestation`, { responseType: 'blob' }), secours)
}

/** Un formulaire Word de l'acheteur, l'identité de l'entreprise déjà écrite. Un ancien Word passe par LibreOffice : quelques secondes. */
export async function telechargerFormulaire(projet: string, trame: string, secours: string): Promise<void> {
  enregistrerFichier(await api.get<Blob>(`/projects/${projet}/formulaires/${trame}`, { responseType: 'blob', timeout: 90_000 }), secours)
}

/** Le cadre de réponse de l'acheteur, rempli des renvois au mémoire : le fichier du dossier téléchargé. Le mémoire se met en page pour
 *  que ses pages soient justes : il faut quelques secondes. */
export async function telechargerCadre(projet: string, ligne: string, secours: string): Promise<void> {
  enregistrerFichier(await api.get<Blob>(`/projects/${projet}/export/cadre/${ligne}`, { responseType: 'blob', timeout: 180_000 }), secours)
}

/**
 * Montre une pièce dans un onglet. Les routes /api exigent le jeton (Bearer) : un lien nu ouvrait un onglet « 401 » (recette
 * finale). La pièce est lue avec le jeton, puis montrée dans l'onglet ouvert pendant le clic. Un navigateur qui refuse l'onglet
 * la télécharge.
 */
export async function ouvrirPiece(projet: string, piece: string, secours: string): Promise<void> {
  const onglet = window.open('', '_blank')
  if (!onglet) return telechargerPiece(projet, piece, secours)
  onglet.opener = null // P2-3 : l'onglet ne peut pas agir sur Synorix
  try {
    const { data } = await api.get<Blob>(`/projects/${projet}/documents/${piece}/preview`, { responseType: 'blob' })
    onglet.location.href = URL.createObjectURL(new Blob([data], { type: typeAffichable(data.type) }))
  } catch (err) {
    onglet.close()
    throw err
  }
}
