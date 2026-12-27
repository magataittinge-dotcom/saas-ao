// Ce que dit un titre ou un nom de fichier, mot à mot : de quoi en rapprocher deux sans IA (parties du plan, pièces du coffre-fort).
const MOTS_VIDES = new Set([
  'de', 'du', 'des', 'la', 'le', 'les', 'l', 'd', 'et', 'au', 'aux', 'a', 'en', 'un', 'une', 'pour', 'par', 'sur', 'dans', 'avec', 'ou',
  'ce', 'ces', 'son', 'sa', 'ses', 'notre', 'nos', 'votre',
  'dedie', 'dediee', 'detaille', 'detaillee', 'complet', 'complete', 'propre', 'specifique', 'general', 'generale',
  'chantier', 'travaux',        // de quoi parle tout le mémoire : « Références chantiers » n'est pas « Effectifs dédiés au chantier »
])

export const plier = (texte: string): string =>
  texte.replace(/[’‘]/g, "'").toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '')

/** Un pluriel simple ramené au singulier (« matériels » → « materiel »). */
const singulier = (mot: string): string => (mot.length > 3 && /[sx]$/.test(mot) ? mot.slice(0, -1) : mot)

/** Les mots significatifs d'un titre : pliés, au singulier, sans mot vide ni mot de moins de trois lettres. */
export function motsSignificatifs(titre: string): Set<string> {
  const mots = plier(titre).split(/[^a-z0-9]+/).filter(Boolean)
  const gardes = new Set<string>()
  for (const m of mots) {
    const s = singulier(m)
    if (s.length < 3 || MOTS_VIDES.has(m) || MOTS_VIDES.has(s)) continue
    gardes.add(s)
  }
  return gardes
}
