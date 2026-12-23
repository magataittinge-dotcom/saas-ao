// La marque « contient du texte rédigé par une IA » d'un Word ou d'un PDF (règlement UE 2024/1689, article 50), lue sur l'appareil
// de la personne : le fichier ne part nulle part. Synorix la pose sur chaque mémoire (backend/services/marque_ia.py) ; celle
// qu'un autre outil écrit avec le même vocabulaire public (IPTC) est lue aussi.

export type Verdict = 'marque' | 'aucune' | 'illisible'

/** Les trois termes de l'IPTC qui disent « IA générative » : tout, une partie, une retouche. */
const MARQUE = /DigitalSourceType[\s\S]{0,120}?digitalsourcetype\/(trainedAlgorithmicMedia|compositeSynthetic|compositeWithTrainedAlgorithmicMedia)\b/

const TAILLE_MAX = 1024 * 1024          // des propriétés tiennent en quelques Ko : au-delà, un fichier piégé
const enTexte = (octets: Uint8Array) => new TextDecoder('latin1').decode(octets)     // un caractère par octet

async function decompresser(octets: Uint8Array, format: 'deflate' | 'deflate-raw'): Promise<string> {
  const lecteur = new Blob([octets.slice()]).stream().pipeThrough(new DecompressionStream(format)).getReader()
  let texte = ''
  for (;;) {
    const { done, value } = await lecteur.read()
    if (done) return texte
    texte += enTexte(value)
    if (texte.length > TAILLE_MAX) throw new Error('propriétés trop lourdes')
  }
}

/** Les propriétés personnalisées d'un .docx (une archive ZIP) ; vide s'il n'en a pas. */
async function proprietesDuWord(octets: Uint8Array): Promise<string> {
  const vue = new DataView(octets.buffer, octets.byteOffset, octets.byteLength)
  let fin = octets.length - 22
  while (vue.getUint32(fin, true) !== 0x06054b50) fin -= 1          // la fin du sommaire de l'archive ; introuvable : lève
  let ligne = vue.getUint32(fin + 16, true)
  for (let reste = vue.getUint16(fin + 10, true); reste > 0; reste -= 1) {
    const [nom, extra, commentaire] = [28, 30, 32].map((ecart) => vue.getUint16(ligne + ecart, true))
    if (enTexte(octets.subarray(ligne + 46, ligne + 46 + nom)) === 'docProps/custom.xml') {
      const entree = vue.getUint32(ligne + 42, true)
      const debut = entree + 30 + vue.getUint16(entree + 26, true) + vue.getUint16(entree + 28, true)
      const contenu = octets.subarray(debut, debut + vue.getUint32(ligne + 20, true))
      return vue.getUint16(ligne + 10, true) === 0 ? enTexte(contenu) : decompresser(contenu, 'deflate-raw')
    }
    ligne += 46 + nom + extra + commentaire
  }
  return ''
}

/** Un flux comprimé d'un PDF : la fin de ligne qui le ferme (un octet, deux ou aucun) ferait échouer la décompression. */
async function decompresserFlux(octets: Uint8Array): Promise<string> {
  for (const reste of [1, 2, 0]) {
    try { return await decompresser(octets.subarray(0, octets.length - reste), 'deflate') } catch { /* l'autre fin de ligne */ }
  }
  throw new Error('métadonnées illisibles')
}

/** Les métadonnées XMP d'un PDF, en clair ou comprimées par l'outil qui l'a enregistré. */
async function metadonneesDuPdf(octets: Uint8Array): Promise<string> {
  const brut = enTexte(octets)
  if (/\/Encrypt\b/.test(brut)) throw new Error('PDF chiffré, métadonnées comprises')
  const lues: string[] = []
  for (const { index } of brut.matchAll(/\/Subtype\s*\/XML\b/g)) {
    const flux = brut.indexOf('stream', index)
    const contenu = octets.subarray(flux + (brut[flux + 6] === '\r' ? 8 : 7), brut.indexOf('endstream', flux))
    const comprime = brut.slice(brut.lastIndexOf('obj', index), flux).includes('/FlateDecode')
    lues.push(comprime ? await decompresserFlux(contenu) : enTexte(contenu))
  }
  return lues.join('\n')
}

export async function lireMarque(fichier: Blob): Promise<Verdict> {
  try {
    const octets = new Uint8Array(await fichier.arrayBuffer())
    const tete = enTexte(octets.subarray(0, 1024))
    const proprietes = tete.startsWith('PK') ? await proprietesDuWord(octets) : tete.includes('%PDF-') ? await metadonneesDuPdf(octets) : null
    return proprietes === null ? 'illisible' : MARQUE.test(proprietes) ? 'marque' : 'aucune'
  } catch {
    return 'illisible'
  }
}
