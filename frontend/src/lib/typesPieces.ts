// Types de pièces du dossier (« Reconnu comme ») : un libellé lisible pour chaque
// type que le serveur sait poser (backend/models/project.py), jamais « RC » par défaut.
import type { ProjectDocumentType } from '@/types'

const LIBELLES: Record<ProjectDocumentType, string> = {
  rc: 'Règlement de la consultation (RC)',
  cctp: 'Clauses techniques (CCTP)',
  ccap: 'Clauses administratives (CCAP)',
  ccp: 'Clauses administratives et techniques (CCP)',
  pieces_reunies: 'Règlement et clauses en un fichier',
  additif: 'Additif ou réponse de l’acheteur',
  acte_engagement_template: "Acte d’engagement",
  dpgf_template: 'Tableau des prix (DPGF)',
  bpu_template: 'Prix unitaires (BPU)',
  dqe_template: 'Quantités estimées (DQE)',
  plan: 'Plans',
  notice: 'Notices',
  diagnostic: 'Diagnostics',
  dt: 'Réseaux (concessionnaires)',
  pgc_sps: 'Coordination sécurité (PGC SPS)',
  planning: 'Planning',
  avis: 'Avis de publicité',
  information: 'Pour information',
  autre: 'Autre',
  // posés par Synorix, jamais choisis à la main
  dc1_template: 'Lettre de candidature (DC1)',
  dc2_template: 'Déclaration du candidat (DC2)',
  cadre_reponse: 'Cadre de réponse',
  attestation_visite_template: 'Attestation de visite',
  dc4_template: 'Déclaration de sous-traitance (DC4)',
}

/** Les fichiers qui en réunissent plusieurs, et lesquelles (PIECES_REUNIES, backend/models/project.py). */
const REUNIES: Record<string, readonly string[]> = { ccp: ['ccap', 'cctp'], pieces_reunies: ['rc', 'ccap', 'cctp'] }

/** Un fichier de ce type réunit-il cette pièce à d'autres ? */
export const reunit = (type: string, piece: string): boolean => (REUNIES[type] ?? []).includes(piece)

// Anciennes chaînes que le serveur n'accepte plus comme type.
const ALIAS: Record<string, ProjectDocumentType> = {
  dpgf: 'dpgf_template',
  acte_engagement: 'acte_engagement_template',
}

// Types proposés dans la liste déroulante (ordre d'affichage).
const CHOISISSABLES: readonly ProjectDocumentType[] = [
  'rc', 'cctp', 'ccap', 'ccp', 'pieces_reunies', 'additif', 'acte_engagement_template', 'dpgf_template', 'bpu_template', 'dqe_template',
  'plan', 'notice', 'diagnostic', 'dt', 'pgc_sps', 'planning', 'avis', 'information', 'autre',
]

/** Le type tel que la base le connaît ; null : Synorix ne le connaît pas. */
function connu(type: string): ProjectDocumentType | null {
  const vu = ALIAS[type] ?? type
  return vu in LIBELLES ? (vu as ProjectDocumentType) : null
}

export function typeConnu(type: string): boolean {
  return connu(type) !== null
}

/** Libellé affiché : le vrai type, ou « Autre » si Synorix ne le connaît pas. */
export function libelleType(type: string): string {
  return LIBELLES[valeurListe(type)]
}

/** Options de la liste déroulante, avec le type courant s'il n'est pas dans la liste. */
export function optionsType(courant: string): { value: ProjectDocumentType; label: string }[] {
  const vu = connu(courant)
  const valeurs = vu === null || CHOISISSABLES.includes(vu) ? CHOISISSABLES : [...CHOISISSABLES, vu]
  return valeurs.map((value) => ({ value, label: LIBELLES[value] }))
}

/** Valeur à lier à la liste déroulante pour ce type (jamais une valeur hors liste). */
export function valeurListe(type: string): ProjectDocumentType {
  return connu(type) ?? 'autre'
}
