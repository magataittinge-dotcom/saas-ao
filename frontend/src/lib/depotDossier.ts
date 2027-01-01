// Étape « Dépôt du dossier » : les cartes du résumé, tirées des pièces déjà reconnues — pur, sans réseau.
import type { CarteResume } from '@/components/etape'
import { lotsConsultes } from '@/lib/lotsSource'
import { libelleType, reunit, valeurListe } from '@/lib/typesPieces'
import { tailleFichier } from '@/lib/tailleFichier'
import type { LotUnique } from '@/lib/lotUnique'
import type { Remplacement, ReponseDepot } from '@/services/upload'
import type { Project, ProjectDocument, ProjectDocumentType } from '@/types'

/** Statuts du projet pendant que le serveur lit le dossier (l'utilisateur peut avoir quitté la page). */
export const ETATS_LECTURE_SERVEUR: readonly string[] = ['uploading', 'extracting_zip', 'extracting_text', 'detecting_lots']

/** Les pièces clés d'un dossier, et leur nom dans une phrase. */
const PIECES_CLES: readonly { types: readonly ProjectDocumentType[]; nom: string }[] = [
  { types: ['rc'], nom: 'le règlement' },
  { types: ['ccap'], nom: 'les clauses administratives' },
  { types: ['cctp'], nom: 'les clauses techniques' },
  { types: ['dpgf_template', 'bpu_template', 'dqe_template'], nom: 'le tableau des prix' },
  { types: ['acte_engagement_template'], nom: 'l’acte d’engagement' },
]
const piecesReconnues = (documents: readonly Pick<ProjectDocument, 'type'>[]) => PIECES_CLES.filter(({ types }) => documents.some((d) => types.some((type) => type === d.type || reunit(d.type, type))))

/** Fichiers déposés, pièces clés reconnues (règlement, clauses, prix, engagement), et ce qui reste à classer. Rien sans pièce. */
export function cartesDepot(documents: readonly Pick<ProjectDocument, 'type' | 'file_size'>[], project?: Pick<Project, 'lots_detectes'> | null, lotUnique?: LotUnique | null): CarteResume[] {
  if (documents.length === 0) return []
  const reconnues = piecesReconnues(documents)
  const aClasser = documents.filter((d) => !d.type || d.type === 'autre').length
  const total = documents.reduce((s, d) => s + (d.file_size || 0), 0)
  const cartes: CarteResume[] = [
    { libelle: 'Fichiers déposés', valeur: String(documents.length), etat: 'neutre', detail: total > 0 ? tailleFichier(total) : undefined },
    {
      libelle: 'Pièces clés reconnues', valeur: `${reconnues.length} sur ${PIECES_CLES.length}`, etat: reconnues.length > 0 ? 'pret' : 'a-verifier',
      jauge: { rempli: reconnues.length, total: PIECES_CLES.length },
      detail: reconnues.length ? reconnues.map(({ types }) => libelleType(types[0])).join(' · ') : 'Choisissez le type de chaque pièce dans la liste.',
    },
    { libelle: 'À classer', valeur: String(aClasser), etat: aClasser > 0 ? 'a-verifier' : 'pret', detail: aClasser > 0 ? 'Indiquez ce que sont ces fichiers dans la liste ci-dessous.' : 'Tous les fichiers sont reconnus.' },
  ]
  // Un lot (ou un marché unique) : la carte le dit, il n'y a rien à choisir à l'étape suivante. « Lot unique » en grand ; la
  // désignation (longue, au choix du maître d'ouvrage) en texte normal sous la valeur, deux lignes au plus.
  if (lotUnique) cartes.push({ libelle: 'Lots détectés', valeur: 'Lot unique', designation: lotUnique.designation, etat: 'neutre', detail: 'L’analyse se lance depuis cette page.' })
  else {
    const lots = lotsConsultes(project?.lots_detectes).length
    if (lots > 0) cartes.push({ libelle: 'Lots détectés', valeur: String(lots), etat: 'neutre', detail: 'À choisir à l’étape suivante.' })
  }
  return cartes
}

type PieceTypee = Pick<ProjectDocument, 'type' | 'en_lecture'>
const sansType = (d: PieceTypee): boolean => !d.type || d.type === 'autre'

/** Les fichiers que Synorix n'a pas su ranger, une fois ouverts : le seul geste que l'écran de dépôt demande. */
export const estAClasser = (d: PieceTypee): boolean => sansType(d) && !d.en_lecture

/** Aucun règlement parmi les fichiers, une fois tous ouverts : son texte peut le révéler. */
export const sansReglement = (documents: readonly PieceTypee[]): boolean =>
  documents.length > 0 && !documents.some((d) => d.en_lecture || d.type === 'rc' || reunit(d.type, 'rc'))

/** L'avis de publicité d'un dossier sans règlement : souvent le seul à dire la remise et les critères. */
export const avisSansReglement = <D extends PieceTypee>(documents: readonly D[]): D | null =>
  (sansReglement(documents) ? documents.find((d) => d.type === 'avis') : undefined) ?? null

/** Ce que Synorix a reconnu. Un nom qui ne dit rien (« Document1.pdf ») attend le texte de la pièce. */
export const reconnueComme = (d: PieceTypee): string => (sansType(d) && d.en_lecture ? 'Synorix ouvre ce fichier…' : libelleType(valeurListe(d.type)))

export const enumerer = (mots: string[]): string => (mots.length <= 1 ? mots[0] ?? '' : `${mots.slice(0, -1).join(', ')} et ${mots[mots.length - 1]}`)

/**
 * Le dossier déposé, dit en une ligne de faits sous le titre de la liste (jury, tour 1 : quatre cases égales, deux traitements
 * dans la même rangée, des pastilles « Prêt » sur des comptes) : combien de fichiers et leur poids, les pièces clés reconnues
 * en mots du métier et les additifs de l'acheteur, les lots repérés. Ce qui reste à classer n'est pas ici : c'est l'exception, dite à part (`estAClasser`).
 */
export function faitsDepot(documents: readonly Pick<ProjectDocument, 'type' | 'file_size'>[], project?: Pick<Project, 'lots_detectes'> | null, lotUnique?: LotUnique | null): string {
  if (documents.length === 0) return ''
  const total = documents.reduce((s, d) => s + (d.file_size || 0), 0)
  const additifs = documents.filter((d) => d.type === 'additif').length
  const reconnues = [...piecesReconnues(documents).map(({ nom }) => nom), ...(additifs ? [additifs > 1 ? `${additifs} additifs` : 'un additif'] : [])]
  const lots = lotsConsultes(project?.lots_detectes).length
  const faits = [
    `${documents.length} ${documents.length > 1 ? 'fichiers' : 'fichier'}${total > 0 ? `, ${tailleFichier(total)}` : ''}`,
    reconnues.length > 0 ? `Synorix a reconnu ${enumerer(reconnues)}` : null,
    lotUnique ? null : lots > 1 ? `${lots} lots repérés, à choisir à l’étape suivante` : null,
  ]
  return `${faits.filter(Boolean).join('. ')}.`
}

/**
 * Ce que tous les envois d'un même dépôt ont trouvé déjà au dossier. Une pièce reçue dans ce dépôt n'est pas une « ancienne » :
 * un dossier glissé fichier par fichier, ou une archive par lot, apportent chacun leur « CCTP.pdf ». Sauf quand son nom le dit
 * (« RC.pdf » à côté de « RC modifié.pdf »). De trois versions, seule la dernière remplace les autres.
 */
export function reunirConstats(envois: readonly ReponseDepot[]): { dejaPresentes: string[]; remplacements: Remplacement[] } {
  const recues = new Set(envois.flatMap((e) => ('documents' in e ? e.documents.map((d) => d.id) : [e.id])))
  const proposes = envois.flatMap((e) => e.remplacements ?? []).filter((r) => r.dit_par_le_nom || !recues.has(r.ancienne))
  const depassees = new Set(proposes.map((r) => r.ancienne))
  return {
    dejaPresentes: envois.flatMap((e) => e.deja_presentes ?? []),
    remplacements: proposes.filter((r) => !depassees.has(r.nouvelle)).map(({ ancienne, nouvelle }) => ({ ancienne, nouvelle })),
  }
}

export const phraseDejaPresentes = (noms: readonly string[]): string => (noms.length === 1
  ? `«\u00a0${noms[0]}\u00a0» n’a pas été ajouté\u00a0: il est déjà au dossier, à l’identique.`
  : `${noms.length} fichiers n’ont pas été ajoutés\u00a0: ils sont déjà au dossier, à l’identique.`)

export interface PaireDePieces { ancienne: ProjectDocument; nouvelle: ProjectDocument }

/** Les questions sans réponse de chaque AO, le temps de la visite : passer à l'étape suivante, puis revenir, les effaçait. */
export const questionsEnAttente = new Map<string, readonly Remplacement[]>()

/** Les questions encore à poser, avec les noms du moment : une pièce supprimée ou remplacée depuis n'en pose plus. */
export function pairesAPoser(remplacements: readonly Remplacement[], documents: readonly ProjectDocument[]): PaireDePieces[] {
  const pieces = new Map(documents.map((d) => [d.id, d]))
  return remplacements.flatMap((r) => {
    const ancienne = pieces.get(r.ancienne), nouvelle = pieces.get(r.nouvelle)
    return ancienne && nouvelle ? [{ ancienne, nouvelle }] : []
  })
}
