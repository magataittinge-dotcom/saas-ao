// Ce que le dépôt d'un dossier accepte (Nouvel appel d'offres, écrans d'accueil, étape Dépôt), et ce qu'il dit des fichiers écartés.
import type { FileRejection } from 'react-dropzone'
import { enumerer } from '@/lib/depotDossier'

/** Un document rédigé, comme l'ancien mémoire qu'on importe (`_IMPORT_EXTENSIONS`, routers/memoire_config.py). */
export const FORMATS_REDIGES = {
  'application/pdf': ['.pdf'],
  'application/msword': ['.doc'],
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
  'application/vnd.oasis.opendocument.text': ['.odt'],
}
export const NOMS_REDIGES = 'PDF, Word ou OpenDocument'

/** Les formats que le serveur lit (`_ALLOWED_EXTENSIONS`, routers/projects.py). */
export const FORMATS_ACCEPTES = {
  ...FORMATS_REDIGES,
  'application/vnd.ms-excel': ['.xls'],
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
  'application/vnd.ms-excel.sheet.macroEnabled.12': ['.xlsm'],
  'application/vnd.oasis.opendocument.spreadsheet': ['.ods'],
  'application/zip': ['.zip'],
  'application/x-zip-compressed': ['.zip'],
}
export const POIDS_MAX = 2 * 1024 ** 3
export const FORMATS_DEPOT = 'PDF, Word, Excel, OpenDocument ou ZIP, jusqu’à 2 Go par fichier'

/** Les fichiers d'un dépôt qui ne sont pas partis : combien, pourquoi, et s'il reste un geste à faire (les plans DWG n'en demandent pas). */
export interface NonEnvoyes { nombre: number; phrases: string[]; aReprendre: boolean }
export const TOUT_EST_PARTI: NonEnvoyes = { nombre: 0, phrases: [], aReprendre: false }

export const reunirNonEnvoyes = (a: NonEnvoyes, b: NonEnvoyes): NonEnvoyes => ({
  nombre: a.nombre + b.nombre, phrases: [...a.phrases, ...b.phrases], aReprendre: a.aReprendre || b.aReprendre,
})

const UN_A_UN = 3
const extension = (nom: string) => /\.[^.\s]{1,8}$/.exec(nom)?.[0].toLowerCase() ?? 'sans extension'

/** Un dossier de l'acheteur porte ses plans DWG et ses photos par dizaines : au-delà de trois, une phrase pour tous. */
export function dUnAutreFormat(noms: readonly string[]): string[] {
  if (noms.length <= UN_A_UN) return noms.map((nom) => `${nom}\u00a0: ce format n’est pas lu. ${FORMATS_DEPOT}.`)
  const comptes = new Map<string, number>()
  for (const nom of noms) comptes.set(extension(nom), (comptes.get(extension(nom)) ?? 0) + 1)
  const lesPlusNombreux = [...comptes].sort(([, a], [, b]) => b - a)
  const autres = lesPlusNombreux.splice(4).reduce((somme, [, n]) => somme + n, 0)
  const parFormat = lesPlusNombreux.map(([format, n]) => `${n} ${format}`)
  return [`${noms.length} fichiers d’un format qui n’est pas lu\u00a0: ${enumerer(autres ? [...parFormat, `${autres} d’un autre`] : parFormat)}. ${FORMATS_DEPOT}.`]
}

/** Les fichiers que l'appareil n'a pas pu ouvrir : déplacés depuis, ou restés dans le nuage. */
export const nonOuverts = (noms: readonly string[]): NonEnvoyes => ({
  nombre: noms.length,
  phrases: noms.length > UN_A_UN
    ? [`${noms.length} fichiers n’ont pas pu être ouverts sur votre appareil. Vérifiez qu’ils s’ouvrent, puis déposez-les.`]
    : noms.map((nom) => `${nom}\u00a0: ce fichier n’a pas pu être ouvert sur votre appareil. Vérifiez qu’il s’ouvre, puis déposez-le.`),
  aReprendre: noms.length > 0,
})

/** Ce que le navigateur écarte avant l'envoi ; `seuls` : rien d'autre n'a été déposé, le geste est à refaire. */
export function fichiersEcartes(refus: readonly Pick<FileRejection, 'file' | 'errors'>[], seuls: boolean): NonEnvoyes {
  const archives: string[] = [], lourds: string[] = [], autres: string[] = []
  for (const { file, errors } of refus) {
    const pile = /\.(rar|7z)$/i.test(file.name) ? archives : errors.some((e) => e.code === 'file-invalid-type') ? autres : lourds
    pile.push(file.name)
  }
  return {
    nombre: refus.length,
    phrases: [
      ...archives.map((nom) => `${nom}\u00a0: les archives .rar et .7z ne sont pas lues. Convertissez-la en .zip, puis déposez-la.`),
      ...lourds.map((nom) => `${nom}\u00a0: ce fichier dépasse 2 Go.`),
      ...dUnAutreFormat(autres),
    ],
    aReprendre: refus.length > 0 && (seuls || archives.length + lourds.length > 0),
  }
}
