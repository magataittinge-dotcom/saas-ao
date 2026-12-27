import type { Document, DocumentType, VaultCategory } from '@/types'
import { motsSignificatifs } from '@/lib/motsSignificatifs'
import { statutDocument } from '@/lib/statutPiece'

/** ok = vert (prêt), attention = ambre (à confirmer), alert = rouge (validité dépassée), neutral = gris. */
export type VaultPillTone = 'ok' | 'neutral' | 'attention' | 'alert'

/** B1 — pastille de validité d'une pièce du coffre (modale « Choisir ») : l'état dit par le serveur, avec les mots des pièces d'un
 *  dossier (lib/statutPiece). */
export function vaultValidityPill(doc: Pick<Document, 'status' | 'valable_jusqu_au' | 'remplacee'>): { label: string; tone: VaultPillTone } {
  const s = statutDocument(doc)
  return { label: s.texte, tone: s.code === 'pret' ? 'ok' : s.perimee ? 'alert' : s.action ? 'attention' : 'neutral' }
}

// Ordre d'affichage des sections du coffre-fort (« Non classés » traité à part, en tête).
export const VAULT_CATEGORY_ORDER: VaultCategory[] = [
  'attestations_sociales_fiscales',
  'documents_legaux',
  'assurances',
  'qualifications',
  'references_moyens',
  'autres',
]

export const VAULT_CATEGORY_LABELS: Record<VaultCategory, string> = {
  attestations_sociales_fiscales: 'Attestations sociales et fiscales',
  documents_legaux: 'Documents légaux',
  assurances: 'Assurances',
  qualifications: 'Qualifications',
  references_moyens: 'Références et moyens',
  autres: 'Autres',
  unclassified: 'À ranger',
}

/** Une rubrique où l'on range. */
export type Rubrique = Exclude<VaultCategory, 'unclassified'>

// Tous les types du coffre-fort, chacun dans sa rubrique : ceux du serveur (services/vault_classifier.py, `TYPE_TO_CATEGORY`).
export const CATEGORY_TYPES: Record<Rubrique, DocumentType[]> = {
  attestations_sociales_fiscales: ['urssaf', 'fiscal', 'pro_btp', 'cibtp'],
  documents_legaux: ['kbis', 'rib', 'pouvoir', 'declaration_honneur', 'dume'],
  assurances: ['decennale', 'rc_civile', 'trc', 'dommages_ouvrage'],
  qualifications: ['qualibat', 'rge', 'caces', 'amiante_ss4'],
  references_moyens: ['chiffre_affaires', 'effectifs', 'organigramme_doc', 'attestation_travaux'],
  autres: ['autre'],
}

/** Les types du coffre-fort qui répondent à une pièce demandée (services/checklist_builder.py, `_VAULT_TYPES_FOR`). */
export const typesDuCoffre = (demande: string): string[] => (demande === 'qualibat_rge' ? ['qualibat', 'rge'] : [demande])

/** Le coffre-fort a-t-il une place pour ce que la ligne demande ? « Titres d'études » ou « Outillage » n'en ont pas : seul leur nom les dit. */
export const typeConnu = (demande: string): boolean => typesDuCoffre(demande).some((t) => t !== 'autre' && t in DOC_TYPE_LABELS)

const MOTS_DE_PIECE = new Set(['attestation', 'declaration', 'certificat', 'liste', 'piece', 'document', 'fiche', 'copie', 'indication', 'note', 'entreprise', 'pdf', 'jpg', 'jpeg', 'png', 'docx', 'xlsx'])

/** « Matériel.pdf » et « Déclaration de l'outillage, du matériel et de l'équipement technique » : un mot commun, qui ne dit pas seulement « une pièce ». */
function nomProche(fichier: string, nom: string): boolean {
  const voulus = motsSignificatifs(nom)
  return [...motsSignificatifs(fichier)].some((m) => voulus.has(m) && !MOTS_DE_PIECE.has(m))
}

/** « Choisir » : les pièces du type demandé d'abord, avec celles sans type dont le nom ressemble à ce que la ligne demande (``nom``) ;
 *  puis les autres. La recherche porte sur le nom de fichier. */
export function piecesProposees(documents: readonly Document[], demande: string, recherche: string, nom = ''): { duType: Document[]; autres: Document[] } {
  const q = recherche.trim().toLowerCase()
  const trouves = documents.filter((d) => !q || d.file_name.toLowerCase().includes(q))
  const convient = (d: Document) => (d.type === 'autre' ? nomProche(d.file_name, nom) : typesDuCoffre(demande).includes(d.type))
  return { duType: trouves.filter(convient), autres: trouves.filter((d) => !convient(d)) }
}

/** Où ranger cette pièce : là où elle est déjà ; sinon sous le type que la ligne demande, ou « Autre » si le coffre-fort ne le connaît pas. */
export function classementPropose(doc: Pick<Document, 'type' | 'category'>, typeDemande = 'urssaf'): { type: DocumentType; category: Rubrique } {
  if (doc.category !== 'unclassified') return { type: doc.type, category: doc.category }
  const voulus = typesDuCoffre(typeDemande)
  for (const category of Object.keys(CATEGORY_TYPES) as Rubrique[]) {
    const type = CATEGORY_TYPES[category].find((t) => voulus.includes(t))
    if (type) return { type, category }
  }
  return { type: 'autre', category: 'autres' }
}

// Les règles de date du serveur (services/vault_classifier.py) ; backend/tests/test_pieces_du_coffre_pretes.py compare les deux.
export const MOIS_DE_VALIDITE: Record<string, number> = { urssaf: 6, fiscal: 6, pro_btp: 6, cibtp: 6, kbis: 3, chiffre_affaires: 12, effectifs: 12 }
export const SANS_DATE_DE_FIN: string[] = ['rib', 'pouvoir', 'declaration_honneur', 'dume', 'organigramme_doc', 'attestation_travaux']

/** Sous les dates d'une pièce : ce qu'il suffit d'indiquer. Rien à dire une fois la date de fin donnée. */
export function consigneDates(type: string, emise: string, fin: string): string | null {
  if (fin || type === 'autre') return null
  if (SANS_DATE_DE_FIN.includes(type)) return 'Cette pièce n’a pas de date de fin\u00a0: elle est prête sans date.'
  const mois = MOIS_DE_VALIDITE[type]
  if (!mois) return 'Sans date de fin, la validité de la pièce reste à confirmer.'
  const duree = mois === 12 ? 'un an' : `${mois} mois`
  return emise ? `Synorix compte ${duree} à partir de la date d’émission.` : `La date d’émission suffit\u00a0: Synorix compte ${duree} à partir de ce jour.`
}

export const DOC_TYPE_LABELS: Record<string, string> = {
  urssaf: 'Attestation URSSAF', kbis: 'Kbis', decennale: 'Décennale',
  rc_civile: 'Responsabilité civile', trc: 'Assurance tous risques chantier', dommages_ouvrage: 'Assurance dommages-ouvrage',
  qualibat: 'Qualibat', rge: 'Label RGE (Reconnu garant de l’environnement)', pro_btp: 'PRO BTP',
  cibtp: 'CIBTP', fiscal: 'Attestation fiscale', dc1: 'Lettre de candidature (DC1)', dc2: 'Déclaration du candidat (DC2)',
  rib: 'RIB', caces: 'CACES', amiante_ss4: 'Amiante SS4',
  declaration_honneur: "Déclaration sur l’honneur", pouvoir: 'Pouvoir habilité',
  organigramme_doc: 'Organigramme', chiffre_affaires: "Chiffre d’affaires",
  effectifs: 'Effectifs', attestation_travaux: 'Attestations de bonne exécution',
  dume: 'Document unique de marché européen (DUME)', autre: 'Autre',
}
