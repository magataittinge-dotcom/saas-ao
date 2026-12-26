// Statuts positifs des pièces (bloc 9, tranche 1) — fonction pure, sans JSX.
//
// Une pièce n'est jamais « manquante » ou « expirée » à l'écran : elle est
// « À joindre », « Prêt — valable jusqu'au … », « À renouveler », « Si concerné »,
// « Facultatif » ou « Pour l'attribution ». Prête sans être demandée au dépôt, elle ne
// compte pas parmi les pièces du dépôt (« pret-en-plus »). L'ambre est réservé à ce qui demande
// une action (À joindre, À renouveler, une date ou une signature à confirmer).
//
// Les faits viennent du serveur (GET /checklist) :
//   • jointe / valable_jusqu_au : la pièce part dans le dossier (plan du ZIP),
//     même s'il y reste une date ou une signature à confirmer, un texte à relire ;
//   • obligation / phase : ce que l'analyse a lu dans le dossier, à défaut l'extrait
//     du RC (checklist_matcher.lire_obligation, lire_phase) ;
//   • status : état de la ligne (expire, warning, non_applicable…).
//
// Durées de validité (note_validite) — sourcées, jamais inventées :
//   • attestation URSSAF « datant de moins de six mois » : règle, Code du travail,
//     art. D8222-5 ;
//   • Kbis 3 mois, attestation de régularité fiscale 6 mois, certificats Pro BTP
//     et CIBTP 6 mois : usages courants des acheteurs, pas des textes
//     (D8222-5 cite l'extrait K ou Kbis sans durée ; service-public F21000) ;
//   • chiffre d'affaires des « trois derniers exercices disponibles », effectifs des
//     « trois dernières années » : arrêté du 22 mars 2019, art. 2 et 3. Refaits
//     chaque année.

export type CodeStatutPiece =
  | 'a-joindre' | 'pret' | 'pret-en-plus' | 'a-renouveler' | 'a-confirmer' | 'a-signer' | 'a-relire'
  | 'si-concerne' | 'facultatif' | 'attribution' | 'non-concerne' | 'remplacee'

export interface EntreeStatutPiece {
  status: string
  jointe?: boolean
  /** Date de fin de validité de la pièce liée (AAAA-MM-JJ), jointe ou non. */
  valable_jusqu_au?: string | null
  signature_required?: boolean
  signature_confirmed?: boolean
  obligation?: 'obligatoire' | 'si_concerne' | 'facultatif' | string
  phase?: 'depot' | 'attribution' | string
  /** Quelqu'un a choisi ou déposé la pièce ; vide : Synorix l'a trouvée au coffre-fort. */
  depose_le?: string | null
  /** B7 — formulaire rempli déposé, que le serveur n'a pas pu relier à l'entreprise (ni raison sociale ni SIRET dans son
   *  texte, scan sans texte), ou tableau de prix à relire ; pourquoi : `motif` (schemas/compliance.py, `a_relire`). */
  a_relire?: boolean
}

export interface StatutPiece {
  code: CodeStatutPiece
  /** L'état seul : « Prêt », « À renouveler ». */
  mot: string
  /** Ce que dit sa date : « valable jusqu’au 01/03/2027 », « fin de validité le 30/09/2026 ». */
  validite: string | null
  /** Les deux ensemble : « Prêt — valable jusqu’au 01/03/2027 ». */
  texte: string
  /** Classes sémantiques (styles/pieces.css) : jamais de couleur en dur dans le JSX. */
  classe: string
  /** Vrai si le statut demande une action de l'utilisateur (ambre). */
  action: boolean
  /** La validité est passée : la pièce ne part pas dans le dossier (rouge). */
  perimee: boolean
}

export function dateFr(iso: string): string {
  const [a, m, j] = iso.slice(0, 10).split('-')
  return `${j}/${m}/${a}`
}

const fait = (code: CodeStatutPiece, mot: string, action: boolean, validite: string | null = null, perimee = false): StatutPiece => ({
  code, mot, validite, action, perimee,
  texte: validite ? `${mot} — ${validite}` : mot,
  classe: `statut-piece statut-piece--${code}${perimee ? ' statut-piece--perimee' : ''}`,
})
const jourDe = (iso: string | null | undefined): string | null => (iso ? iso.slice(0, 10) : null)
const valable = (fin: string | null) => fin && `valable jusqu’au ${dateFr(fin)}`
const finie = (fin: string | null) => fin && `fin de validité le ${dateFr(fin)}`
const aRenouveler = (fin: string | null) => fait('a-renouveler', 'À renouveler', true, finie(fin), true)

/** La pièce attend-elle encore « Je confirme avoir signé ce document » ? */
export const signatureAConfirmer = (p: Pick<EntreeStatutPiece, 'signature_required' | 'signature_confirmed'>): boolean =>
  !!p.signature_required && !p.signature_confirmed

/**
 * Statut d'une pièce. `echeance` (AAAA-MM-JJ, date limite de remise) permet de
 * dire « À renouveler avant le dépôt » quand la pièce prête cesse d'être
 * valable avant la remise ; sans échéance connue, la pièce reste « Prêt ».
 */
export function statutPiece(p: EntreeStatutPiece, echeance?: string | null): StatutPiece {
  if (p.status === 'non_applicable') return fait('non-concerne', 'Non concerné', false)
  const demande = statutDeLaDemande(p)
  const fichier = statutDuFichier(p, echeance)
  // Synorix a mis cette pièce du coffre-fort sur une ligne que le dépôt n'exige pas : sa date ne retarde pas le dépôt, elle se dit.
  if (demande.code !== 'a-joindre' && !p.depose_le && (fichier?.code === 'a-renouveler' || fichier?.code === 'a-confirmer')) {
    return fait(demande.code, demande.code === 'attribution' ? 'Pour l’attribution' : demande.mot, false, fichier.mot[0].toLowerCase() + fichier.mot.slice(1))
  }
  // Prête, mais que le dépôt n'exige pas : elle part dans le dossier, sans compter parmi les pièces demandées au dépôt.
  if (fichier?.code === 'pret' && demande.code !== 'a-joindre') {
    return fait('pret-en-plus', demande.code === 'attribution' ? 'Prêt pour l’attribution' : 'Prêt', false, fichier.validite)
  }
  return fichier ?? demande
}

function statutDuFichier(p: EntreeStatutPiece, echeance?: string | null): StatutPiece | null {
  const fin = jourDe(p.valable_jusqu_au)
  if (p.status === 'expire') return aRenouveler(fin)
  if (!p.jointe) return null
  // B7 : un formulaire déposé à relire n'a pas de date de validité ; il se relit, puis se remplace au besoin.
  if (p.a_relire) return fait('a-relire', 'À relire', true)
  if (p.status === 'warning') return fait('a-confirmer', 'Date de validité à confirmer', true)
  if (fin && echeance && fin < echeance.slice(0, 10)) return fait('a-renouveler', 'À renouveler avant le dépôt', true, valable(fin))
  if (signatureAConfirmer(p)) return fait('a-signer', 'Signature à confirmer', true)
  return fait('pret', 'Prêt', false, valable(fin))
}

/** Ce que l'acheteur demande de cette pièce, qu'elle soit prête ou non : « a-joindre » au dépôt, sinon à l'attribution ou selon le cas. */
export const demandeDe = (p: Pick<EntreeStatutPiece, 'phase' | 'obligation'>): CodeStatutPiece => statutDeLaDemande(p).code

function statutDeLaDemande(p: Pick<EntreeStatutPiece, 'phase' | 'obligation'>): StatutPiece {
  if (p.phase === 'attribution') return fait('attribution', 'Pour l’attribution — à préparer', false)
  if (p.obligation === 'facultatif') return fait('facultatif', 'Facultatif', false)
  if (p.obligation === 'si_concerne') return fait('si-concerne', 'Si concerné', false)
  return fait('a-joindre', 'À joindre', true)
}

/** Note de durée de validité d'un type de pièce du coffre, avec sa source. */
export function noteValidite(typeDocument: string): string | null {
  switch (typeDocument) {
    case 'urssaf': return 'Attestation URSSAF : valable 6 mois (Code du travail, art. D8222-5)'
    case 'kbis': return 'Kbis : 3 mois, usage courant des acheteurs'
    case 'fiscal': return 'Attestation fiscale : 6 mois, usage courant des acheteurs'
    case 'pro_btp': return 'Certificat Pro BTP : 6 mois, usage courant des acheteurs'
    case 'cibtp': return 'Certificat CIBTP : 6 mois, usage courant des acheteurs'
    case 'chiffre_affaires': return 'Chiffre d’affaires : les trois derniers exercices, à refaire chaque année (arrêté du 22 mars 2019, art. 2)'
    case 'effectifs': return 'Effectifs : les trois dernières années, à refaire chaque année (arrêté du 22 mars 2019, art. 3)'
    default: return null
  }
}

/**
 * Statut d'une pièce du coffre-fort, hors de tout AO : mêmes mots que les pièces d'un dossier. « Prêt » exige une pièce reconnue,
 * et datée si elle doit l'être (jamais un simple fichier reçu) : c'est le serveur qui le dit (services/vault_classifier.py).
 * « Remplacée » : sa validité est passée et la suivante est déjà au coffre-fort, plus rien n'est à faire.
 */
export function statutDocument(d: { status: string; valable_jusqu_au?: string | null; remplacee?: boolean }): StatutPiece {
  const fin = jourDe(d.valable_jusqu_au)
  if (d.status === 'expired') return d.remplacee ? fait('remplacee', 'Remplacée', false, finie(fin)) : aRenouveler(fin)
  if (d.status === 'valid' || d.status === 'expiring_soon') return fait('pret', 'Prêt', false, valable(fin))
  return fait('a-confirmer', 'Date de validité à confirmer', true)
}

/**
 * « Déposé le 12/11/2026 par Fatima B. » — la date et l'auteur du geste qui a posé
 * la pièce (choix au coffre, formulaire rempli déposé), lus sur la ligne. Date dans
 * le fuseau de Paris (l'instant arrive en UTC). Rien tant que personne n'a rien posé.
 */
export function noteDepot(
  d: { depose_le?: string | null; depose_par?: string | null },
): string | null {
  if (!d.depose_le) return null
  const instant = new Date(d.depose_le)
  if (Number.isNaN(instant.getTime())) return null
  const jour = new Intl.DateTimeFormat('fr-FR', {
    timeZone: 'Europe/Paris', day: '2-digit', month: '2-digit', year: 'numeric',
  }).format(instant)
  return d.depose_par ? `Déposé le ${jour} par ${d.depose_par}` : `Déposé le ${jour}`
}
