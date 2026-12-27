// Export du dossier — décision de Mohamed du 25/10 (export « 0/N »).
// Plus jamais de fraction « 0/N » : on dit ce qui est vrai — N exigences
// relevées (chacune avec sa source si l'extrait a été retrouvé dans le DCE),
// et « dont M confirmées par vous » seulement si M > 0. Synorix ne pose jamais
// « confirmée » tout seul : seul le geste de l'utilisateur.

import { enumerer } from '@/lib/depotDossier'
import { nTableaux, phraseTableaux, type ComptesPieces, type ComptesTableaux, type EtatDesPieces, type EtatDesTableaux } from '@/lib/resumePieces'

const pluriel = (n: number, mot: string) => `${n} ${mot}${n > 1 ? 's' : ''}`

export function resumeExigences(total: number, avecSource: number, confirmees: number): string {
  if (total === 0) return "Les exigences apparaissent après l’analyse du dossier"
  let texte = `${pluriel(total, 'exigence')} ${total > 1 ? 'relevées' : 'relevée'}`
  if (avecSource >= total) texte += total > 1 ? ', chacune avec sa source' : ', avec sa source'
  if (confirmees > 0) texte += `, dont ${confirmees} ${confirmees > 1 ? 'confirmées' : 'confirmée'} par vous`
  if (avecSource < total) texte += ` · ${total - avecSource} à vérifier dans le dossier`
  return texte
}

export function compteGroupe(total: number, confirmees: number): string {
  const n = pluriel(total, 'exigence')
  if (confirmees === 0) return n
  if (total === 1) return `${n}, confirmée par vous`
  return `${n}, dont ${confirmees} ${confirmees > 1 ? 'confirmées' : 'confirmée'} par vous`
}

// Groupes de confirmation → catégories réelles (backend services/exigences.py).
export const GROUPES_EXIGENCES = [
  { id: 'candidature', label: 'Candidature' },
  { id: 'offre_technique', label: 'Offre technique' },
  { id: 'execution', label: 'Exécution' },
] as const
export type GroupeExigences = (typeof GROUPES_EXIGENCES)[number]['id']

// Le score de conformité du serveur ne compte que les pièces dont l'entreprise
// est responsable (checklist_matcher._SCORED_GROUPS) : le gate fait de même.
const GROUPES_DU_SCORE = new Set(['fournir', 'completer'])
export function lignesDuScore<T extends { document_group?: string }>(lignes: T[]): T[] {
  return lignes.filter((l) => GROUPES_DU_SCORE.has(l.document_group ?? 'fournir'))
}

/** Pièces écartées et points signalés par le ZIP (en-tête X-Export-Warnings). */
export function lireAvertissementsExport(valeur: unknown): string[] {
  if (typeof valeur !== 'string' || !valeur) return []
  try {
    const liste: unknown = JSON.parse(valeur)
    return Array.isArray(liste) ? liste.filter((a): a is string => typeof a === 'string') : []
  } catch {
    return []
  }
}

// ── Pièces ──────────────────────────────────────────────────────────────────
// La règle des statuts vit dans lib/statutPiece.ts, les comptes dans lib/resumePieces.ts. Ici, ce que Déposer en dit : une pièce
// déposée part dans le dossier (`jointe`, un FAIT du serveur, décision du 25/10, point 3), même s'il y reste une date, une
// signature ou un texte à vérifier ; une pièce à joindre ou dont la validité est passée n'y est pas.

const SANS_TABLEAU: ComptesTableaux = { total: 0, aRemplir: 0, aRelire: 0 }

/** « a, b et c » */
const enumere = (mots: string[]) => (mots.length > 1 ? `${mots.slice(0, -1).join(', ')} et ${mots[mots.length - 1]}` : mots.join(''))

/** « 6 pièces à joindre », « 1 à renouveler » : seulement ce qui se compte, et le mot « pièce » une fois, au premier compte. */
const piecesDites = (...comptes: [number, string][]): string[] =>
  comptes.filter(([n]) => n > 0).map(([n, etat], i) => `${i === 0 ? pluriel(n, 'pièce') : n} ${etat}`)

/** S6 — ce qui ne sera pas dans le dossier : les pièces à joindre, celles dont la validité est passée, les tableaux de prix à remplir. */
export function phraseHorsDossier(c: ComptesPieces, tableaux: ComptesTableaux = SANS_TABLEAU): string | null {
  const pieces = piecesDites([c.aJoindre, 'à joindre'], [c.perimees, 'à renouveler'])
  const prix = tableaux.aRemplir > 0 ? [`${nTableaux(tableaux.aRemplir)} à remplir`] : []
  const n = c.aJoindre + c.perimees + tableaux.aRemplir
  if (n === 0) return null
  const pronom = prix.length > 0 ? 'Il' : 'Elle'
  return `${enumere([...pieces, ...prix])}. ${n > 1 ? `${pronom}s ne seront` : `${pronom} ne sera`} pas dans le dossier.`
}

/** Ce qui part dans le dossier et reste à vérifier avant le dépôt : une date ou une signature à confirmer, une pièce valable moins
 *  longtemps que la remise, un formulaire ou un tableau de prix à relire (B7). */
export function phraseAVerifier(c: ComptesPieces, tableaux: ComptesTableaux = SANS_TABLEAU): string | null {
  const aRenouveler = c.aRenouveler - c.perimees
  const pieces = piecesDites([c.aConfirmer, 'à confirmer'], [aRenouveler, 'à renouveler'])
  const aRelire = [c.aRelire > 0 && pluriel(c.aRelire, 'formulaire'), nTableaux(tableaux.aRelire)].filter((m): m is string => Boolean(m))
  if (aRelire.length > 0) aRelire.push(`${aRelire.pop()} à relire`)
  const n = c.aConfirmer + aRenouveler + c.aRelire + tableaux.aRelire
  if (n === 0) return null
  const depose = aRelire.length > 0
    ? n > 1 ? 'Ils partent dans le dossier tels que vous les avez déposés.' : 'Il part dans le dossier tel que vous l’avez déposé.'
    : n > 1 ? 'Elles partent dans le dossier telles que vous les avez déposées.' : 'Elle part dans le dossier telle que vous l’avez déposée.'
  return `${enumere([...pieces, ...aRelire])} avant le dépôt. ${depose}`
}

/**
 * Le héros de l'export : ce qu'il reste à faire avant le dépôt, en une ligne, sans couleur d'alarme (un travail à faire, pas une
 * alerte). Chaque reste est nommé, jamais « N points de contrôle » ; « prêt » seulement quand rien ne reste, mémoire compris.
 */
export function ligneEtatDossier({ pieces: c, tableaux, memoire }: {
  pieces: EtatDesPieces
  tableaux: EtatDesTableaux
  /** Ce qui reste du mémoire technique (« à rédiger », « à compléter et à resserrer ») ; vide ou `null` : rien. */
  memoire: string | null
}): string {
  const reste = [
    ...piecesDites([c.aJoindre, 'à joindre'], [c.aRenouveler, 'à renouveler'], [c.aConfirmer, 'à confirmer']),
    c.aRelire > 0 && `${pluriel(c.aRelire, 'formulaire')} à relire`, phraseTableaux(tableaux),
    memoire && `mémoire technique ${memoire}`,
  ].filter(Boolean)
  return reste.length > 0 ? `Avant le dépôt\u00a0: ${reste.join(' · ')}` : 'Dossier prêt pour le dépôt'
}

/**
 * A12 — la dernière étape, dite sous « Télécharger le dossier » : le dépôt se fait hors de Synorix, sur la plateforme de
 * l'acheteur, avant la date de remise. `jour` : « 12 novembre » ; `heure` : « 14 h » ou « 14 h 30 » ; `passee` : la date
 * de remise est derrière nous (la coquille de l'AO le dit déjà : la phrase ne redonne pas une date dépassée). `aSigner` :
 * ce que Synorix écrit à l'export, sans signature, quand le règlement veut signé ce qui se dépose.
 */
export function phraseDepot(remise: { jour: string; heure?: string | null; passee: boolean } | null, aSigner: string[] = []): string {
  const debut = `Dernière étape, hors Synorix\u00a0: ${aSigner.length > 0 ? `signez ${enumerer(aSigner)}, puis ` : ''}déposez ce dossier sur la plateforme de l’acheteur`
  if (!remise || !remise.jour) return `${debut} avant la date de remise.`
  if (remise.passee) return `${debut}.`
  return `${debut} avant le ${remise.jour}${remise.heure ? ` à ${remise.heure}` : ''}.`
}
