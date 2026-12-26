// Le nom lisible d'une pièce de la checklist : jamais une clé brute (« dc1 », « acte_engagement_template », « attestation-visite »).
// Les sigles sont donnés sous leur forme développée, comme dans le lexique (lib/lexique.ts).
import { developper } from '@/lib/lexique'

const cle = (type: string) => type.trim().toLowerCase().replace(/_template$/, '').replace(/[\s_-]+/g, '_')

const NOMS: Record<string, string> = {
  dc1: 'Lettre de candidature (DC1)',
  dc2: 'Déclaration du candidat (DC2)',
  dc4: 'Déclaration de sous-traitance (DC4)',
  dume: 'Document unique de marché européen (DUME)',
  ae: 'Acte d’engagement (AE)',
  acte_engagement: 'Acte d’engagement (AE)',
  attestation_visite: 'Attestation de visite',
  declaration_honneur: 'Déclaration sur l’honneur',
  cadre_reponse: 'Cadre de réponse',
  dpgf: 'Tableau des prix (DPGF)',
  bpu: 'Prix unitaires (BPU)',
  dqe: 'Quantités estimées (DQE)',
  kbis: 'Extrait Kbis',
  urssaf: 'Attestation de vigilance (Urssaf)',
  fiscal: 'Attestation de régularité fiscale',
  pro_btp: 'Certificat Pro BTP',
  cibtp: 'Certificat CIBTP',
  decennale: 'Assurance décennale',
  rc_civile: 'Assurance de responsabilité civile',
  rc_pro: 'Assurance de responsabilité civile professionnelle',
  qualibat: 'Certification Qualibat',
  rib: 'Relevé d’identité bancaire',
  references: 'Références de chantiers',
  chiffre_affaires: 'Chiffre d’affaires',
  bilans: 'Bilans',
  organigramme: 'Organigramme',
  cahier: 'Cahier des clauses de l’acheteur',
}

// Les formes développées viennent du lexique : un seul endroit où elles s'écrivent.
NOMS.dc1 = `${capitaliser(developper('DC1'))}`
NOMS.dc2 = capitaliser(developper('DC2'))
NOMS.dc4 = capitaliser(developper('DC4'))
NOMS.dume = capitaliser(developper('DUME'))
NOMS.ae = NOMS.acte_engagement = capitaliser(developper('AE'))

function capitaliser(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1)
}

/** Le lot d'une pièce demandée lot par lot : « lot2 » → « Lot 2 ». Rien pour une pièce commune ou demandée pour tout le dossier. */
export function nomLot(lot: string | null | undefined): string | null {
  return lot && lot !== 'all' ? lot.replace(/^lot\s*/i, 'Lot\u00a0') : null
}

/** Le CCAP ou le CCTP que le règlement demande avec l'offre : un fichier de l'acheteur, joint tel quel (services/cahiers_acheteur.py). */
export const estCahier = (piece: { document_type_required: string }): boolean => piece.document_type_required === 'cahier'

/** Le cadre de réponse de l'acheteur, en tableur : il se remet à côté du mémoire (services/cadre_tableur.py). */
const estCadre = (piece: { document_type_required: string }): boolean => piece.document_type_required === 'cadre_reponse'

/** Une pièce que l'entreprise a ajoutée elle-même à la liste (services/pieces_ajoutees.py). */
export const estAjoutee = (piece: { document_type_required: string }): boolean => piece.document_type_required.startsWith('ajout_')

/** Un formulaire que l'acheteur a fait pour ce marché : plan d'action environnemental, engagement d'insertion (services/formulaires_acheteur.py). */
const estPropreAuMarche = (piece: { document_type_required: string }): boolean => piece.document_type_required === 'autre'

/** Une pièce à remplir porte son nom usuel ; un tableau de prix, un cahier, un cadre de réponse, un formulaire propre au marché ou une pièce ajoutée, celui que le serveur lui donne : il peut y en avoir plusieurs. */
export function nomARemplir(piece: { document_type_required: string; document_group?: string; details?: string | null }): string {
  return nomPiece(piece.document_type_required, piece.document_group === 'workflow' || estCahier(piece) || estCadre(piece) || estPropreAuMarche(piece) || estAjoutee(piece) ? piece.details : null)
}

/** `details` : le libellé métier posé par le serveur quand il existe ; sinon le nom connu du type ; sinon le type, mis en forme. */
export function nomPiece(typeRequis: string, details?: string | null): string {
  // le serveur n'écrit plus « (N exigences du RC regroupées) » dans le libellé, et la retire des pièces anciennes (12/11/2026)
  const d = (details ?? '').trim()
  const connu = NOMS[cle(typeRequis)]
  if (d && !/^[a-z0-9_-]+$/i.test(d)) return d
  if (connu) return connu
  const brut = (d || typeRequis).trim().replace(/_template$/i, '').replace(/[_-]+/g, ' ')
  return capitaliser(brut)
}
