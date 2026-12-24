import { api } from '@/services/api'
import { typeAffichable } from '@/lib/adresseSure'
import { nomTrame } from '@/lib/nomTrame'

/** Un PDF ou une image se lit dans un onglet ; un Word ou un tableur se télécharge. */
export const seLitDansUnOnglet = (nom: string | null | undefined): boolean => /\.(pdf|png|jpe?g|webp|gif)$/i.test(nom ?? '')

/**
 * Télécharge une pièce d'un AO telle qu'elle a été déposée, sous son nom (`secours` si le serveur ne le donne pas). La trame
 * d'un formulaire s'ouvrait dans un onglet par `/preview`, qui montre d'un Word sa copie en PDF : impossible à remplir.
 */
export async function telechargerPiece(projet: string, piece: string, secours: string): Promise<void> {
  const { data, headers } = await api.get<Blob>(`/projects/${projet}/documents/${piece}/download`, { responseType: 'blob' })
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
