// UN SEUL calcul des comptes, partagé par « Décider », « Pièces » (résumé, barre du bas, liste) et « Déposer » : prêtes + à joindre +
// à renouveler + à confirmer + à relire = les pièces demandées au dépôt. Les statuts viennent de lib/statutPiece.ts ; aucune règle
// nouvelle.
// Les pièces « si concerné », « facultatif », « pour l'attribution » et « non concerné » ne sont pas demandées maintenant, même
// prêtes : elles sortent du total et sont comptées à part.
import type { CarteResume } from '@/components/etape'
import { statutPiece, type CodeStatutPiece, type EntreeStatutPiece, type StatutPiece } from '@/lib/statutPiece'

export interface ComptesPieces {
  pretes: number
  /** Rien n'est encore déposé. */
  aJoindre: number
  /** Valables moins longtemps que la date de remise. */
  aRenouveler: number
  /** Parmi elles, celles dont la validité est déjà passée : elles ne partent pas dans le dossier, les autres si. */
  perimees: number
  /** Dans le dossier, avec une date de validité ou une signature à confirmer. */
  aConfirmer: number
  /** B7 — formulaires déposés « À relire » : dans le dossier, à relire avant le dépôt ; jamais comptés « à joindre ». */
  aRelire: number
  /** Pièces demandées au dépôt = pretes + aJoindre + aRenouveler + aConfirmer + aRelire. */
  total: number
  /** Facultatives, « si concerné » ou pour l'attribution : non demandées maintenant. */
  autres: number
  /** Parmi elles, celles qui sont prêtes : elles partent dans le dossier. */
  autresPretes: number
}

/** Ce qu'il faut savoir des pièces pour dire ce qui reste : aussi ce que le serveur compte pour Mes AO. */
export type EtatDesPieces = Pick<ComptesPieces, 'pretes' | 'aJoindre' | 'aRenouveler' | 'aConfirmer' | 'aRelire'>

export function comptesDetailles(pieces: readonly EntreeStatutPiece[], echeance: string | null): ComptesPieces {
  const c = { pretes: 0, aJoindre: 0, aRenouveler: 0, perimees: 0, aConfirmer: 0, aRelire: 0, autres: 0, autresPretes: 0 }
  for (const p of pieces) {
    const { code, perimee } = statutPiece(p, echeance)
    if (code === 'pret') c.pretes += 1
    else if (code === 'a-joindre') c.aJoindre += 1
    else if (code === 'a-confirmer' || code === 'a-signer') c.aConfirmer += 1
    else if (code === 'a-relire') c.aRelire += 1
    else if (code === 'a-renouveler') {
      c.aRenouveler += 1
      if (perimee) c.perimees += 1
    } else if (code !== 'non-concerne') {
      c.autres += 1
      if (code === 'pret-en-plus') c.autresPretes += 1
    }
  }
  return { ...c, total: c.pretes + c.aJoindre + c.aRenouveler + c.aConfirmer + c.aRelire }
}

/**
 * Les pièces hors du total (facultatives, « si concerné », pour l'attribution) : elles se nomment, elles ne se cachent pas.
 * « 9 facultatives ou pour l’attribution, dont 6 déjà prêtes » ; rien quand il n'y en a pas. Le total demandé au dépôt est le même qu'à l'Export.
 */
export function phrasePiecesAutres({ autres, autresPretes }: Pick<ComptesPieces, 'autres' | 'autresPretes'>): string | null {
  if (autres === 0) return null
  const pretes = autresPretes === 0 ? '' : `, ${autresPretes < autres ? `dont ${autresPretes} ` : ''}déjà ${autresPretes > 1 ? 'prêtes' : 'prête'}`
  return `${autres} facultative${autres > 1 ? 's' : ''} ou pour l’attribution${pretes}`
}

/** Pourquoi ces pièces sont à renouveler : leur validité est passée, ou s'arrête avant la remise. */
function causeRenouvellement({ aRenouveler, perimees }: ComptesPieces): string {
  if (aRenouveler === 0) return 'Aucune pièce ne périme avant la remise.'
  if (perimees === aRenouveler) return aRenouveler > 1 ? 'Leur validité est passée.' : 'Sa validité est passée.'
  return `${aRenouveler > 1 ? 'Valables' : 'Valable'} moins longtemps que la date de remise.`
}

/** Le mot et l'état d'une pièce, pour EtatElement : « Prêt », « À renouveler… », « À joindre »… */
export function etatDeStatut({ code, texte, perimee }: StatutPiece): { etat: 'pret' | 'a-verifier' | 'a-couvrir'; texte: string; perimee: boolean } {
  return { etat: code === 'pret' || code === 'pret-en-plus' ? 'pret' : code === 'a-joindre' ? 'a-couvrir' : 'a-verifier', texte, perimee }
}

const RANGS: readonly CodeStatutPiece[] = ['a-joindre', 'a-renouveler', 'a-confirmer', 'a-signer', 'a-relire', 'pret', 'si-concerne', 'facultatif', 'attribution']

/** Les pièces rangées sous leur état : ce que le dépôt attend encore, ce qui est prêt, les cas particuliers, puis l'attribution. L'état est dit une fois. */
export function rangerParEtat<P extends EntreeStatutPiece>(pieces: readonly P[], echeance: string | null): { statut: StatutPiece; pieces: { item: P; validite: string | null }[] }[] {
  const groupes: { statut: StatutPiece; pieces: { item: P; validite: string | null }[] }[] = []
  for (const item of pieces) {
    const lu = statutPiece(item, echeance)
    const statut = lu.code === 'attribution' ? { ...lu, mot: 'Pour l’attribution — à préparer' } : lu
    const groupe = groupes.find((g) => g.statut.mot === statut.mot && g.statut.perimee === statut.perimee)
    if (groupe) groupe.pieces.push({ item, validite: lu.validite })
    else groupes.push({ statut, pieces: [{ item, validite: lu.validite }] })
  }
  const rang = ({ code, mot }: StatutPiece) => (code !== 'pret-en-plus' ? RANGS.indexOf(code) : mot === 'Prêt' ? RANGS.indexOf('pret') : RANGS.length)
  return groupes.sort((a, b) => rang(a.statut) - rang(b.statut))
}

/** Les cases du résumé de l'étape Déposer. */
export function cartesPieces(pieces: readonly EntreeStatutPiece[], echeance: string | null): CarteResume[] {
  const c = comptesDetailles(pieces, echeance)
  return [
    {
      // « Prêtes : Aucune » (les pièces : au féminin), jamais « Aucun »
      libelle: 'Prêtes', valeur: String(c.pretes), rien: 'Aucune', etat: c.total > 0 && c.pretes === c.total ? 'pret' : 'neutre', jauge: { rempli: c.pretes, total: c.total },
      detail: `sur ${c.total} ${c.total > 1 ? 'pièces demandées' : 'pièce demandée'} au dépôt${phrasePiecesAutres(c) ? `, plus ${phrasePiecesAutres(c)}` : ''}`,
    },
    { libelle: 'À joindre', valeur: String(c.aJoindre), rien: 'Aucune', etat: c.aJoindre > 0 ? 'a-verifier' : 'pret' },
    { libelle: 'À renouveler', valeur: String(c.aRenouveler), rien: 'Aucune', etat: c.aRenouveler > 0 ? 'a-verifier' : 'pret', detail: causeRenouvellement(c) },
    // Une case seulement quand elle compte quelque chose (jamais « À confirmer : Aucune », ni « À relire : Aucune »)
    ...(c.aConfirmer > 0 ? [{
      libelle: 'À confirmer', valeur: String(c.aConfirmer), rien: 'Aucune' as const, etat: 'a-verifier' as const,
      detail: c.aConfirmer > 1 ? 'Dans le dossier\u00a0: leur date de validité ou leur signature reste à confirmer.' : 'Dans le dossier\u00a0: sa date de validité ou sa signature reste à confirmer.',
    }] : []),
    ...(c.aRelire > 0 ? [{
      libelle: 'À relire', valeur: String(c.aRelire), rien: 'Aucune' as const, etat: 'a-verifier' as const,
      detail: c.aRelire > 1 ? 'Ils partent dans le dossier : relisez-les avant le dépôt.' : 'Il part dans le dossier : relisez-le avant le dépôt.',
    }] : []),
  ]
}

/** Une bande de quatre cases au plus : au-delà, celles que la phrase du dessus et la liste du dessous disent déjà. */
export function quatreAuPlus(cartes: CarteResume[]): CarteResume[] {
  return ['À relire', 'À confirmer', 'À renouveler'].reduce((c, libelle) => (c.length > 4 ? c.filter((x) => x.libelle !== libelle) : c), cartes)
}

export interface ComptesTableaux {
  /** Tableaux de prix demandés au dépôt = déposés + à relire + à remplir. */
  total: number
  aRemplir: number
  aRelire: number
}

export type EtatDesTableaux = Pick<ComptesTableaux, 'aRemplir' | 'aRelire'>

/** Les tableaux de prix (DPGF, BPU, DQE) : hors du score du serveur, donc comptés à part, avec les mêmes statuts. */
export function comptesTableaux(lignes: readonly EntreeStatutPiece[]): ComptesTableaux {
  const { total, aJoindre, aRelire } = comptesDetailles(lignes, null)
  return { total, aRemplir: aJoindre, aRelire }
}

/** Les comptes d'un dossier, sur sa liste entière : les pièces que l'entreprise fournit ou complète, et les tableaux de prix à part. */
export function comptesDuDossier(lignes: readonly (EntreeStatutPiece & { document_group?: string })[], echeance: string | null): { pieces: ComptesPieces; tableaux: ComptesTableaux } {
  const du = (...groupes: string[]) => lignes.filter((l) => groupes.includes(l.document_group ?? 'fournir'))
  return { pieces: comptesDetailles(du('fournir', 'completer'), echeance), tableaux: comptesTableaux(du('workflow')) }
}

/** « 1 tableau de prix », « 2 tableaux de prix » ; aucun, `null`. */
export const nTableaux = (n: number): string | null => (n > 0 ? `${n} ${n > 1 ? 'tableaux' : 'tableau'} de prix` : null)

/** « 1 tableau de prix à remplir · 2 tableaux de prix à relire » : ce qu'il en reste à faire ; rien, `null`. */
export function phraseTableaux({ aRemplir, aRelire }: EtatDesTableaux): string | null {
  return [aRemplir > 0 && `${nTableaux(aRemplir)} à remplir`, aRelire > 0 && `${nTableaux(aRelire)} à relire`].filter(Boolean).join(' · ') || null
}

/** La case « Tableau de prix » du résumé de l'étape Déposer ; aucune quand le dépôt n'en demande pas. */
export function cartePrix(c: ComptesTableaux): CarteResume[] {
  if (c.total === 0) return []
  const seul = c.total === 1
  const [n, mot] = c.aRemplir > 0 ? [c.aRemplir, 'à remplir'] : c.aRelire > 0 ? [c.aRelire, 'à relire'] : [c.total, seul ? 'déposé' : 'déposés']
  return [{
    libelle: seul ? 'Tableau de prix' : 'Tableaux de prix', valeur: seul ? mot[0].toUpperCase() + mot.slice(1) : `${n} ${mot}`,
    etat: c.aRemplir > 0 ? 'neutre' : c.aRelire > 0 ? 'a-verifier' : 'pret',
  }]
}

/**
 * Les pièces de l'étape, dites en une phrase de faits (jury, tour 1 : trois cases dont deux « Aucune », une pastille « Prêt »
 * sur « À renouveler : Aucune », des zéros dans la barre du bas) : ce qui est prêt sur ce qui est demandé au dépôt, puis
 * seulement ce qui existe (à renouveler, tableaux de prix encore à remplir, facultatives). Jamais un zéro.
 */
export function phraseResumePieces(c: ComptesPieces, tableaux?: ComptesTableaux): string {
  const prix = tableaux ? phraseTableaux(tableaux) : null
  if (c.total === 0) {
    const reste = [c.autres > 0 ? `Aucune pièce n’est demandée au dépôt\u00a0; ${phrasePiecesAutres(c)}` : null, prix].filter(Boolean).join(' · ')
    return reste && `${reste}.`
  }
  const demandees = `${c.total} ${c.total > 1 ? 'pièces demandées' : 'pièce demandée'} au dépôt`
  const tete = c.pretes === c.total ? `${demandees} : ${c.total > 1 ? 'toutes sont prêtes' : 'elle est prête'}`
    : c.aJoindre === c.total ? `${demandees}, à joindre`
    : c.pretes === 0 ? demandees
    : `${c.pretes} ${c.pretes > 1 ? 'pièces prêtes' : 'pièce prête'} sur ${demandees}`
  const suite = [
    c.pretes === 0 && c.aJoindre > 0 && c.aJoindre < c.total ? `${c.aJoindre} à joindre` : null,
    c.aRenouveler > 0 ? `${c.aRenouveler} à renouveler avant la remise` : null,
    c.aConfirmer > 0 ? `${c.aConfirmer} à confirmer` : null,
    c.aRelire > 0 ? `${c.aRelire} à relire` : null,
    prix,
    phrasePiecesAutres(c),
  ].filter(Boolean)
  return `${[tete, ...suite].join(' · ')}.`
}

/** Le bilan de la barre du bas : seulement ce qui se compte (« 3 prêtes · 11 à joindre »), jamais « 0 prête ». */
export function phraseComptesUtiles(c: EtatDesPieces, tableaux?: EtatDesTableaux): string {
  return [
    c.pretes > 0 ? `${c.pretes} ${c.pretes > 1 ? 'prêtes' : 'prête'}` : null,
    c.aJoindre > 0 ? `${c.aJoindre} à joindre` : null,
    c.aRenouveler > 0 ? `${c.aRenouveler} à renouveler` : null,
    c.aConfirmer > 0 ? `${c.aConfirmer} à confirmer` : null,
    c.aRelire > 0 ? `${c.aRelire} à relire` : null,
    tableaux ? phraseTableaux(tableaux) : null,
  ].filter(Boolean).join(' · ')
}

/** Le premier reste de l'étape Pièces, sous son nom dans le fil des étapes : « 14 à joindre », sinon « 1 à renouveler »… ; `null` :
 *  tout est prêt. */
export function premierReste(c: EtatDesPieces, t: EtatDesTableaux): string | null {
  const restes: [number, string][] = [
    [c.aJoindre, 'à joindre'], [c.aRenouveler, 'à renouveler'], [c.aConfirmer, 'à confirmer'], [t.aRemplir, 'à remplir'], [c.aRelire + t.aRelire, 'à relire'],
  ]
  const reste = restes.find(([n]) => n > 0)
  return reste ? reste.join(' ') : null
}
