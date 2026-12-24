// Un dossier décompressé, glissé tel quel, part en un seul envoi, comme l'archive qu'il était : le serveur y lit ses sous-dossiers, et
// « Lot 2/CCTP.pdf » garde son lot. Envoyées une à une, ses pièces les perdaient, et cent pièces attendaient la limite d'envois par
// minute. Rien n'est compressé ni gardé en mémoire : l'archive renvoie aux fichiers de l'appareil, lus au moment de l'envoi.

/** Ce que le serveur prend dans un envoi (routers/projects.py) : mille fichiers, deux gigaoctets avec les en-têtes. */
const LIMITES = { fichiers: 1000, octets: 1.9 * 1024 ** 3 }
const BLOC = 4 * 1024 * 1024

/** Ce qui part en un envoi : un fichier, ou un dossier et le nombre de ses fichiers. */
export interface Envoi { nom: string; fichier: File; nombre: number }
interface Membre { chemin: string; fichier: File; crc: number }

/** « /DCE/Lot 2/CCTP.pdf », posé par react-dropzone : ses dossiers, puis son nom. « ./CCTP.pdf » n'en a pas. */
const segments = (fichier: File): string[] =>
  ((fichier as File & { path?: string }).path ?? fichier.name).split('/').filter((s) => s !== '' && s !== '.')

/** Le dossier glissé ; null si ce sont des fichiers, ou plusieurs dossiers à la fois. */
export function dossierGlisse(fichiers: readonly File[]): string | null {
  const racines = new Set(fichiers.map((f) => (segments(f).length > 1 ? segments(f)[0] : null)))
  return racines.size === 1 ? [...racines][0] : null
}

/** Les envois d'un dépôt : ses fichiers un à un ou, dès qu'un dossier en fait partie, une archive rangée comme lui. */
export async function preparerEnvois(
  deposes: readonly File[], avancer: (part: number) => void, limites = LIMITES,
): Promise<{ envois: Envoi[]; illisibles: string[] }> {
  if (!deposes.some((f) => segments(f).length > 1)) return { envois: deposes.map((fichier) => ({ nom: fichier.name, fichier, nombre: 1 })), illisibles: [] }
  const racine = dossierGlisse(deposes)
  const total = deposes.reduce((somme, f) => somme + f.size, 0)
  const paquets: Membre[][] = []
  const illisibles: string[] = []
  let lus = 0, poids = 0
  for (const fichier of deposes) {
    let crc: number
    try {
      crc = await crc32(fichier, (octets) => { lus += octets; avancer(lus / total) })
    } catch {
      illisibles.push(fichier.name)       // déplacé depuis, ou resté dans le nuage : les autres partent
      continue
    }
    if (paquets.length === 0 || paquets[paquets.length - 1].length >= limites.fichiers || poids + fichier.size > limites.octets) {
      paquets.push([])
      poids = 0
    }
    paquets[paquets.length - 1].push({ chemin: segments(fichier).slice(racine === null ? 0 : 1).join('/'), fichier, crc })
    poids += fichier.size
  }
  const nom = racine ?? 'Dossier'
  return { envois: paquets.map((membres) => ({ nom, fichier: archive(`${nom}.zip`, membres), nombre: membres.length })), illisibles }
}

const TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})

/** La somme de contrôle qu'une archive porte pour chaque fichier. */
async function crc32(fichier: Blob, lu: (octets: number) => void): Promise<number> {
  let crc = -1
  for (let debut = 0; debut < fichier.size; debut += BLOC) {
    const octets = new Uint8Array(await fichier.slice(debut, debut + BLOC).arrayBuffer())
    for (let i = 0; i < octets.length; i++) crc = TABLE[(crc ^ octets[i]) & 0xff] ^ (crc >>> 8)
    lu(octets.length)
  }
  return ~crc >>> 0
}

type Champ = readonly [taille: 2 | 4, valeur: number]

function enTete(...champs: Champ[]): ArrayBuffer {
  const vue = new DataView(new ArrayBuffer(champs.reduce((somme, [taille]) => somme + taille, 0)))
  let place = 0
  for (const [taille, valeur] of champs) {
    if (taille === 2) vue.setUint16(place, valeur, true)
    else vue.setUint32(place, valeur, true)
    place += taille
  }
  return vue.buffer as ArrayBuffer
}

/** Une archive ZIP sans compression, aux noms en UTF-8. */
function archive(nom: string, membres: readonly Membre[]): File {
  const corps: BlobPart[] = [], sommaire: BlobPart[] = []
  let place = 0, longueur = 0
  for (const { chemin, fichier, crc } of membres) {
    const nomDuMembre = new TextEncoder().encode(chemin)
    // Version 2.0, noms en UTF-8, sans compression, le 1er janvier 1980 ; puis la somme, le poids deux fois, la longueur du nom
    const commun: Champ[] = [[2, 20], [2, 0x0800], [2, 0], [2, 0], [2, 0x21], [4, crc], [4, fichier.size], [4, fichier.size], [2, nomDuMembre.length], [2, 0]]
    corps.push(enTete([4, 0x04034b50], ...commun), nomDuMembre, fichier)
    sommaire.push(enTete([4, 0x02014b50], [2, 20], ...commun, [2, 0], [2, 0], [2, 0], [4, 0], [4, place]), nomDuMembre)
    place += 30 + nomDuMembre.length + fichier.size
    longueur += 46 + nomDuMembre.length
  }
  const fin = enTete([4, 0x06054b50], [2, 0], [2, 0], [2, membres.length], [2, membres.length], [4, longueur], [4, place], [2, 0])
  return new File([...corps, ...sommaire, fin], nom, { type: 'application/zip' })
}
