// Ce que le dépôt d'un dossier accepte (Nouvel appel d'offres, écrans d'accueil, étape Dépôt), et ce qu'il dit des fichiers écartés.
import type { FileRejection } from 'react-dropzone'
import { enumerer } from '@/lib/depotDossier'
import type { FichierEcarte } from '@/services/upload'

/** Un document rédigé, comme l'ancien mémoire qu'on importe (`_IMPORT_EXTENSIONS`, routers/memoire_config.py). */
export const FORMATS_REDIGES = {
  'application/pdf': ['.pdf'],
  'application/msword': ['.doc'],
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
  'application/vnd.oasis.opendocument.text': ['.odt'],
  'application/rtf': ['.rtf'],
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
  'application/x-7z-compressed': ['.7z'],
  'application/vnd.rar': ['.rar'],
}
export const POIDS_MAX = 2 * 1024 ** 3
export const FORMATS_DEPOT = 'PDF, Word, Excel, OpenDocument, ZIP, 7z ou RAR, jusqu’à 2 Go par fichier'

/** Les fichiers d'un dépôt restés hors du dossier : combien, pourquoi, et s'il reste un geste à faire (les plans DWG n'en demandent pas). */
export interface NonEnvoyes { nombre: number; phrases: string[]; aReprendre: boolean }
export const TOUT_EST_PARTI: NonEnvoyes = { nombre: 0, phrases: [], aReprendre: false }

export const reunirNonEnvoyes = (a: NonEnvoyes, b: NonEnvoyes): NonEnvoyes => ({
  nombre: a.nombre + b.nombre, phrases: [...a.phrases, ...b.phrases], aReprendre: a.aReprendre || b.aReprendre,
})

const UN_A_UN = 3
const extension = (nom: string) => /\.[^.\s]{1,8}$/.exec(nom)?.[0].toLowerCase() ?? 'sans extension'
export const estArchive = (nom: string) => /\.(zip|7z|rar)$/i.test(nom)

/** Une phrase par fichier ; au-delà de trois, une seule, qui nomme les premiers. */
function chacun(noms: readonly string[], un: string, plusieurs: string): string[] {
  const autres = noms.length - UN_A_UN
  if (autres <= 0) return noms.map((nom) => `${nom}\u00a0: ${un}`)
  return [`${noms.slice(0, UN_A_UN).join(', ')} et ${autres > 1 ? `${autres} autres` : 'un autre'} ${plusieurs}`]
}

/** Protégée, en plusieurs morceaux, abîmée, ou rangée trop loin dans une autre : déposée à part, elle ne s'ouvrirait pas mieux. */
const aDecompresser = (archives: readonly string[]) => chacun(archives,
  'cette archive n’a pas pu être ouverte. Décompressez-la sur votre appareil, puis déposez le dossier obtenu.',
  'sont des archives qui n’ont pas pu être ouvertes. Décompressez-les sur votre appareil, puis déposez les dossiers obtenus.')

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
  phrases: chacun(noms, 'ce fichier n’a pas pu être ouvert sur votre appareil. Vérifiez qu’il s’ouvre, puis déposez-le.',
    'n’ont pas pu être ouverts sur votre appareil. Vérifiez qu’ils s’ouvrent, puis déposez-les.'),
  aReprendre: noms.length > 0,
})

/** Les réglages que Windows et macOS posent dans un dossier : personne ne les a déposés. */
const DU_SYSTEME = /^(\.|~\$|(desktop\.ini|(eh)?thumbs\.db)$)/i

/** Ce que le navigateur écarte avant l'envoi ; `seuls` : rien d'autre n'a été déposé, le geste est à refaire. */
export function fichiersEcartes(refus: readonly Pick<FileRejection, 'file' | 'errors'>[], seuls: boolean): NonEnvoyes {
  const lourds: string[] = [], autres: string[] = []
  for (const { file, errors } of refus) {
    if (DU_SYSTEME.test(file.name)) continue
    (errors.some((e) => e.code === 'file-invalid-type') ? autres : lourds).push(file.name)
  }
  const nombre = lourds.length + autres.length
  return {
    nombre,
    phrases: [...chacun(lourds, 'ce fichier dépasse 2 Go.', 'dépassent 2 Go.'), ...dUnAutreFormat(autres)],
    aReprendre: nombre > 0 && (seuls || lourds.length > 0),
  }
}

/** Ce que le serveur a laissé hors du dossier en ouvrant une archive : un plan DWG est un fait, un règlement vide est à redéposer. */
export function restesDehors(ecartes: readonly FichierEcarte[]): NonEnvoyes {
  const noms = (raison: FichierEcarte['raison']) => ecartes.filter((e) => e.raison === raison).map((e) => e.nom)
  const [fermes, vides, formats] = [noms('illisible'), noms('vide'), noms('format')]
  const archives = [...fermes, ...formats].filter(estArchive)
  const illisibles = fermes.filter((nom) => !estArchive(nom))
  return {
    nombre: ecartes.length,
    phrases: [
      ...chacun(illisibles, 'ce fichier n’a pas pu être ouvert. Déposez-le à part.', 'n’ont pas pu être ouverts. Déposez-les à part.'),
      ...chacun(vides, 'ce fichier est vide. Téléchargez-le à nouveau, puis déposez-le.', 'sont vides. Téléchargez-les à nouveau, puis déposez-les.'),
      ...aDecompresser(archives),
      ...dUnAutreFormat(formats.filter((nom) => !estArchive(nom))),
    ],
    aReprendre: illisibles.length + vides.length + archives.length > 0,
  }
}
