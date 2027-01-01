// Le plan du mémoire (B1/B2) : lecture de la réponse du serveur (backend/services/plan_memoire.py, sans IA) et gestes
// du patron (retirer, remettre, renommer, déplacer, ajouter). Tout est pur : l'écran appelle ces fonctions, le serveur
// recalcule sous-critères, sources et propositions à chaque lecture.
//
// Deux formes de plan : les parties A, B et C du modèle, ou les chapitres de l'acheteur quand son dossier donne le plan du
// mémoire. Chaque partie porte alors son `chapitre`. Les numéros sont dans lib/numerosPlan.
import type { ChoixLongueur, Limites } from '@/lib/longueurMemoire'
import type { PartieId } from '@/lib/memoireSections'
import type { CarteResume } from '@/components/etape'
import type { SourceFait } from '@/types'
import { libelleSource } from '@/lib/resumeAO'
import { pourcent } from '@/lib/utils'

export const MAX_PARTIES = 60
export const MAX_CHAPITRES = 30
export const MAX_TITRE = 160
export const MAX_TEXTE_LIBRE = 1000

export interface SourcePlan {
  /** `cadre` : le cadre de mémoire que l'acheteur joint au dossier ; `critere` : un sous-critère que le règlement note. */
  type?: 'cadre' | 'champ' | 'exigence' | 'critere'
  id?: string
  document?: string | null
  page?: number | null
  /** Les mots du dossier, retrouvés et surlignés quand on l'ouvre. */
  extrait?: string | null
}

/** Une demande de l'acheteur : ses mots, le numéro qu'elle a dans son document (« 2.1 », vide sans numéro), l'endroit où il l'écrit. `poids` :
 *  ce qu'un sous-critère noté pèse dans la note, quand le règlement le dit. `condition` : ses mots, quand il ne veut la rubrique que d'une variante. */
export interface DemandePlan { id: string; libelle: string; numero: string; source: SourcePlan; poids?: number | null; condition?: string }

/** Le chapitre d'une partie : une rubrique de l'acheteur ou un sous-critère qu'il note (`att_…`), ou un chapitre que l'entreprise a ajouté
 *  (`chap_<n>`). */
export interface ChapitrePartie { id: string; titre: string }

export interface FichePlan {
  /** null = pas touché : ce que le serveur coche d'avance (`propose`) vaut, à l'écran comme à la rédaction. Une liste, même vide : le choix du patron. */
  references: string[] | null
  personnes: string[] | null
  materiel: string[] | null
  voulu: string
}

export interface CaseProposee { id: string; libelle: string; detail: string | null; coche: boolean }

export interface PartiePlan {
  cle: string
  partie: PartieId
  titre: string
  titre_modele: string | null
  retiree: boolean
  attendue: string | null
  /** null au plan habituel (parties A, B et C). */
  chapitre?: ChapitrePartie | null
  fiche: FichePlan
  /** `id` : celui du chapitre qui répond à ce sous-critère, au plan des critères notés. */
  sous_criteres: { id?: string; critere: string; nom: string; poids: number | null }[]
  attendues: DemandePlan[]
  source: SourcePlan | null
  exigences: { id: string | null; texte: string; source: SourcePlan | null }[]
  propose: { references: CaseProposee[]; personnes: CaseProposee[]; materiel: CaseProposee[] }
}

export interface VuePlan extends Limites {
  parties: PartiePlan[]
  /** Les chapitres, dans l'ordre du plan ; vide au plan habituel. `demande` : ce que l'acheteur y demande, null pour un chapitre ajouté. */
  chapitres: { id: string; titre: string; demande: DemandePlan | null }[]
  /** Le plan que l'acheteur donne ; null s'il n'en donne pas. `origine` : `dossier`, il le demande (cadre joint, liste du règlement) ;
   *  `criteres`, ce sont les sous-critères qu'il note, un ordre conseillé. `suivi` : le plan montré en a tous les chapitres.
   *  `sanction` : la phrase du règlement qui pénalise un mémoire écrit autrement. */
  plan_acheteur: { origine: 'dossier' | 'criteres'; source: SourcePlan; chapitres: number; suivi: boolean; sanction?: string | null } | null
  /** `partie`, `chapitre` : où ajouter une partie pour ce sous-critère (le plus proche par thème). */
  a_couvrir: { critere: string; nom: string; poids: number | null; partie?: PartieId; chapitre?: string | null }[]
  resume: {
    parties: number; retirees: number
    sous_criteres_total: number; sous_criteres_servis: number
    limite_pages: number | null; fiches_remplies: number
  }
  /** La longueur que l'entreprise a choisie pour ce lot ; null quand elle suit le dossier. */
  longueur: ChoixLongueur | null
  enregistre: boolean
  valide: boolean
  valide_le: string | null
  version: number
}

export const PARTIES_PLAN: readonly PartieId[] = ['partie_a', 'partie_b', 'partie_c']

export const TITRES_PARTIES_PLAN: Record<PartieId, string> = {
  partie_a: 'PARTIE A — PRÉSENTATION GÉNÉRALE',
  partie_b: 'PARTIE B — PRÉSENTATION DE LA PRESTATION',
  partie_c: 'PARTIE C — MÉTHODOLOGIE MISE EN ŒUVRE',
}

/** « PARTIE B — PRÉSENTATION DE LA PRESTATION » (le titre du document) → « Partie B — Présentation de la prestation » (l'écran). */
export function titrePartieLisible(partie: PartieId): string {
  const m = /^PARTIE ([A-Z]) — (.+)$/.exec(TITRES_PARTIES_PLAN[partie])
  if (!m) return TITRES_PARTIES_PLAN[partie]
  const reste = m[2].toLocaleLowerCase('fr')
  return `Partie ${m[1]} — ${reste.charAt(0).toLocaleUpperCase('fr')}${reste.slice(1)}`
}

/** Ce que le serveur accepte pour une partie (les sources, sous-critères et propositions sont recalculés par lui). */
export interface PartieEnvoyee {
  cle: string
  titre: string
  retiree: boolean
  attendue: string | null
  chapitre: ChapitrePartie | null
  fiche: FichePlan
}

export interface CorpsPlan {
  parties: PartieEnvoyee[]
  /** Absente : le serveur garde celle qu'il a. */
  longueur?: ChoixLongueur | null
}

export function corpsPlan(parties: readonly PartiePlan[], longueur?: ChoixLongueur | null): CorpsPlan {
  return {
    parties: parties.map((p) => ({
      cle: p.cle, titre: p.titre.slice(0, MAX_TITRE), retiree: p.retiree, attendue: p.attendue, chapitre: p.chapitre ?? null,
      fiche: { ...p.fiche, voulu: p.fiche.voulu.slice(0, MAX_TEXTE_LIBRE) },
    })),
    longueur,
  }
}

const sansChange = <T,>(liste: readonly T[]): T[] => [...liste]

// ── Les groupes : chapitres de l'acheteur, sinon parties A, B et C ───────────

/** Le groupe d'une partie : son chapitre, sinon sa partie A, B ou C. */
export const groupeDe = (p: PartiePlan): string => p.chapitre?.id ?? p.partie

export const enChapitres = (parties: readonly PartiePlan[]): boolean => parties.some((p) => p.chapitre)

export interface GroupePlan { id: string; titre: string; parties: PartiePlan[] }

/** Les parties du plan, regroupées dans l'ordre du mémoire : par chapitre, sinon les parties A, B et C (même vides). */
export function parGroupe(parties: readonly PartiePlan[]): GroupePlan[] {
  if (!enChapitres(parties)) {
    return PARTIES_PLAN.map((partie) => ({
      id: partie, titre: titrePartieLisible(partie), parties: parties.filter((p) => p.partie === partie),
    }))
  }
  const groupes = new Map<string, GroupePlan>()
  for (const p of parties) {
    const id = groupeDe(p)
    const groupe = groupes.get(id) ?? { id, titre: p.chapitre?.titre ?? titrePartieLisible(p.partie), parties: [] }
    groupe.parties.push(p)
    groupes.set(id, groupe)
  }
  return [...groupes.values()]
}

const groupesGardes = (parties: readonly PartiePlan[]): GroupePlan[] =>
  parGroupe(parties.filter((p) => !p.retiree)).filter((g) => g.parties.length > 0)

const net = (titre: string): string => titre.replace(/\s+/g, ' ').trim()

/** La partie qui ouvre un chapitre : la première gardée, quand elle porte le même titre que lui. Dans le mémoire, son texte vient juste
 *  sous le titre du chapitre, sans numéro. */
export function partieQuiOuvre(parties: readonly PartiePlan[], chapitre: string): string | null {
  const premiere = parties.find((p) => !p.retiree && groupeDe(p) === chapitre)
  return premiere?.chapitre && net(premiere.titre) === net(premiere.chapitre.titre) ? premiere.cle : null
}

// ── Les gestes ────────────────────────────────────────────────────────────────

/** Retirer ou remettre une partie (elle reste dans la liste, grisée : on peut la remettre). */
export function basculerRetrait(parties: readonly PartiePlan[], cle: string): PartiePlan[] {
  const gardees = parties.filter((p) => !p.retiree).length
  return parties.map((p) => {
    if (p.cle !== cle) return p
    // la dernière partie gardée ne se retire pas : un plan garde au moins une partie
    if (!p.retiree && gardees <= 1) return p
    return { ...p, retiree: !p.retiree }
  })
}

export function renommer(parties: readonly PartiePlan[], cle: string, titre: string): PartiePlan[] {
  return parties.map((p) => (p.cle === cle ? { ...p, titre: titre.slice(0, MAX_TITRE) } : p))
}

/** Un nouveau titre de chapitre, porté par toutes ses parties. `ouvre` : la partie qui l'ouvrait quand la saisie a commencé, renommée avec
 *  lui (`partieQuiOuvre`, lu à l'entrée dans le champ : un titre en cours de frappe peut égaler un instant celui d'une autre partie). */
export function renommerChapitre(parties: readonly PartiePlan[], id: string, titre: string, ouvre: string | null): PartiePlan[] {
  const nouveau = titre.slice(0, MAX_TITRE)
  return parties.map((p) => {
    if (p.chapitre?.id !== id) return p
    return { ...p, chapitre: { id, titre: nouveau }, titre: p.cle === ouvre ? nouveau : p.titre }
  })
}

/**
 * Monter (-1) ou descendre (+1) d'un cran, parmi les parties GARDÉES. Une partie A, B ou C garde ses parties. Un chapitre laisse partir
 * les siennes chez son voisin, sauf la dernière quand c'est l'acheteur qui le demande : il disparaîtrait du mémoire. La partie qui ouvre
 * un chapitre reste sous son titre : les autres passent après elle.
 */
export function deplacer(parties: readonly PartiePlan[], cle: string, sens: -1 | 1): PartiePlan[] {
  const liste = sansChange(parties)
  const ordre = groupesGardes(liste).flatMap((g) => g.parties)
  const i = ordre.findIndex((p) => p.cle === cle)
  if (i < 0) return liste
  const partie = ordre[i]
  const groupe = groupeDe(partie)
  const ouvre = (p: PartiePlan) => partieQuiOuvre(liste, groupeDe(p)) === p.cle
  let voisine: PartiePlan | undefined = ordre[i + sens]
  if (voisine && groupeDe(voisine) === groupe) {
    if (sens === 1 || !ouvre(voisine)) {
      const [a, b] = [liste.indexOf(partie), liste.indexOf(voisine)]
      liste[a] = voisine
      liste[b] = partie
      return liste
    }
    voisine = ordre[i - 2]
  }
  const seule = ordre.filter((p) => groupeDe(p) === groupe).length === 1
  if (!partie.chapitre || !voisine?.chapitre || (seule && partie.chapitre.id.startsWith('att_'))) return liste
  const autres = liste.filter((p) => p !== partie)
  const apres = sens === -1 || ouvre(voisine)
  autres.splice(autres.indexOf(voisine) + (apres ? 1 : 0), 0, { ...partie, chapitre: { ...voisine.chapitre } })
  return autres
}

export function peutDeplacer(parties: readonly PartiePlan[], cle: string, sens: -1 | 1): boolean {
  return deplacer(parties, cle, sens).some((p, k) => p.cle !== parties[k]?.cle || groupeDe(p) !== groupeDe(parties[k]))
}

/** Où va une partie nouvelle : les chapitres du plan. Un chapitre en plus dont aucune partie n'est gardée n'est pas encore à l'écran : il
 *  n'attend que les parties habituelles qui l'ouvriraient. */
export function groupesOuAjouter(parties: readonly PartiePlan[]): GroupePlan[] {
  const tous = parGroupe(parties)
  const montres = tous.filter((g) => !g.id.startsWith('chap_') || g.parties.some((p) => !p.retiree))
  return montres.length > 0 ? montres : tous
}

/** « Un nouveau chapitre » : une partie nouvelle l'ouvre, sous le même titre que lui. */
export const NOUVEAU_CHAPITRE = 'nouveau'

/** Ajoute une partie nouvelle à la fin d'un groupe : `ou` est la partie A, B ou C, l'identifiant d'un chapitre, ou `NOUVEAU_CHAPITRE`. */
export function ajouter(parties: readonly PartiePlan[], ou: string, titre: string): PartiePlan[] {
  const liste = sansChange(parties)
  const groupes = parGroupe(parties)
  const chapitres = enChapitres(parties)
  if (parties.length >= MAX_PARTIES || (ou === NOUVEAU_CHAPITRE && (!chapitres || groupes.length >= MAX_CHAPITRES))) return liste
  const nom = titre.trim().slice(0, MAX_TITRE) || 'Nouvelle partie'
  // le dernier groupe par défaut : la partie C (méthodologie), ou le dernier chapitre
  const groupe = groupes.find((g) => g.id === ou) ?? groupesOuAjouter(parties).slice(-1)[0]
  const derniere: PartiePlan | undefined = groupe.parties[groupe.parties.length - 1]
  const partie = chapitres ? derniere.partie : (groupe.id as PartieId)
  const nouveau = ou === NOUVEAU_CHAPITRE
  const rang = (motif: RegExp, textes: string[]) => Math.max(0, ...textes.map((t) => Number(motif.exec(t)?.[1] ?? 0))) + 1
  const nouvelle: PartiePlan = {
    // numéro unique dans tout le plan : les ancres « sec-ajout_<n> » du mémoire ne se doublent jamais
    cle: `${partie}.ajout_${rang(/\.ajout_(\d+)$/, parties.map((p) => p.cle))}`, partie, titre: nom,
    titre_modele: null, retiree: false, attendue: null,
    chapitre: nouveau ? { id: `chap_${rang(/^chap_(\d+)$/, groupes.map((g) => g.id))}`, titre: nom } : derniere?.chapitre ?? null,
    fiche: { references: null, personnes: null, materiel: null, voulu: '' },
    sous_criteres: [], attendues: [], source: null, exigences: [], propose: { references: [], personnes: [], materiel: [] },
  }
  const place = nouveau ? liste.length : derniere ? liste.indexOf(derniere) + 1 : liste.filter((p) => p.partie < partie).length
  liste.splice(place, 0, nouvelle)
  return liste
}

/** L'entreprise a ajouté cette partie d'elle-même : elle peut la supprimer. Celle que le dossier demande se retire seulement. */
export const ajoutDeLEntreprise = (p: PartiePlan): boolean => /\.ajout_\d+$/.test(p.cle) && !p.attendue

/** Supprime pour de bon une partie que l'entreprise a ajoutée (une partie du modèle, ou que le dossier demande, est seulement retirée). */
export function supprimerAjout(parties: readonly PartiePlan[], cle: string): PartiePlan[] {
  return parties.filter((p) => p.cle !== cle || !ajoutDeLEntreprise(p))
}

export function changerFiche(parties: readonly PartiePlan[], cle: string, fiche: Partial<FichePlan>): PartiePlan[] {
  return parties.map((p) => (p.cle === cle ? { ...p, fiche: { ...p.fiche, ...fiche } } : p))
}

/** Les cases cochées d'une fiche : le choix du patron, sinon la proposition préremplie. */
export function casesCochees(choix: string[] | null, proposees: readonly CaseProposee[]): Set<string> {
  return new Set(choix ?? proposees.filter((c) => c.coche).map((c) => c.id))
}

/** Une fiche est « remplie » quand le patron y a fait un choix (case, ligne libre). */
export function ficheRemplie(f: FichePlan): boolean {
  return f.voulu.trim().length > 0 || f.references !== null || f.personnes !== null || f.materiel !== null
}

const pluriel = (n: number, un: string, plusieurs: string) => `${n} ${n > 1 ? plusieurs : un}`

/** « 22 parties · 5 sur 5 sous-critères servis · limite 20 pages · 3 fiches remplies » — chaque morceau seulement s'il existe. */
export function resumeDuPlan(vue: Pick<VuePlan, 'resume'>): string {
  const r = vue.resume
  const morceaux = [pluriel(r.parties, 'partie', 'parties')]
  if (r.sous_criteres_total > 0) morceaux.push(`${r.sous_criteres_servis} sur ${r.sous_criteres_total} sous-critères servis`)
  if (r.limite_pages) morceaux.push(`limite ${r.limite_pages} pages`)
  if (r.fiches_remplies > 0) morceaux.push(pluriel(r.fiches_remplies, 'fiche remplie', 'fiches remplies'))
  return morceaux.join(' · ')
}

export const libellePoids = (nom: string, poids: number | null | undefined) => (poids == null ? nom : `${nom} · ${pourcent(poids)}`)

/** Le plan que l'acheteur demande (cadre joint, liste du règlement), et que celui de l'entreprise ne suit pas : l'offre risque gros. */
export const horsDuPlanDemande = (vue: Pick<VuePlan, 'plan_acheteur'>): boolean =>
  vue.plan_acheteur?.origine === 'dossier' && !vue.plan_acheteur.suivi

/** « À remplir uniquement si une offre variante est proposée » : les mots de l'acheteur sur cette partie ou sur son chapitre ; vide sinon. */
export const conditionDe = (partie: PartiePlan, chapitres: VuePlan['chapitres']): string =>
  [...partie.attendues, chapitres.find((c) => c.id === groupeDe(partie))?.demande].find((d) => d?.condition)?.condition ?? ''

/**
 * Ce que le dossier demande et que le plan ne retient pas : les parties retirées qui y répondent, et les chapitres de l'acheteur dont
 * aucune partie n'est gardée (un sous-critère noté se lit déjà dans « À couvrir »). Une rubrique qu'il ne veut que d'une variante n'en est
 * pas une (`conditionDe`). `cle` : la partie à remettre dans le plan.
 */
export function demandesEcartees(parties: readonly PartiePlan[], chapitres: VuePlan['chapitres']): { cle: string; titre: string; source: SourcePlan }[] {
  const gardes = new Set(parties.filter((p) => !p.retiree).map(groupeDe))
  const vides = new Map(chapitres.filter((c) => !gardes.has(c.id) && c.demande?.source.type !== 'critere').map((c) => [c.id, c]))
  const ecartees = []
  for (const p of parties.filter((q) => q.retiree && !conditionDe(q, chapitres))) {
    const chapitre = vides.get(groupeDe(p))
    const siennes = chapitre ? parties.filter((q) => groupeDe(q) === chapitre.id) : []
    if (p.attendues.length > 0) {
      ecartees.push({ cle: p.cle, titre: p.titre, source: p.attendues[0].source })
    } else if (chapitre?.demande && p === siennes[0] && !siennes.some((q) => q.attendues.length > 0)) {
      ecartees.push({ cle: p.cle, titre: chapitre.titre, source: chapitre.demande.source })
    }
  }
  return ecartees
}

/** Combien de parties gardées répondent chacune à une demande du dossier : la retirer l'écarterait (`demandesEcartees`). */
export function partiesDemandees(parties: readonly PartiePlan[], chapitres: VuePlan['chapitres']): number {
  const ecartees = (sans?: PartiePlan) => demandesEcartees(parties.map((p) => (p === sans ? { ...p, retiree: true } : p)), chapitres).length
  const deja = ecartees()
  return parties.filter((p) => !p.retiree && ecartees(p) > deja).length
}

/** Les états de la bande de résumé (voir components/etape/BandeResume) : constantes, pour ne pas répéter l'identifiant technique. */
export const ETAT_PRET = 'pret' as const
export const ETAT_A_VERIFIER = 'a-verifier' as const

/** La carte « Fiches » : « Aucune remplie », « 1 remplie », « 3 remplies ». */
export const libelleFichesRemplies = (n: number): string => (n <= 0 ? 'Aucune remplie' : n === 1 ? '1 remplie' : `${n} remplies`)

/** L'endroit du dossier d'où vient une case de la bande : « Source : RC · page 7 », « Voir dans le dossier ». */
export function sourceDeCarte(source: SourcePlan | null | undefined, voir?: (s: SourcePlan) => void): CarteResume['source'] {
  if (!source?.document) return undefined
  const libelle = libelleSource({ document: source.document, page: source.page ?? null })
  return libelle ? { libelle, onVoir: voir ? () => voir(source) : undefined } : undefined
}

/**
 * La case « Parties » : combien, et d'où vient leur ordre. `acheteur` : le plan que le dossier donne ; `ecartees` : combien de ses demandes
 * le plan ne retient pas (`demandesEcartees`).
 */
export function carteParties(parties: readonly PartiePlan[], acheteur: VuePlan['plan_acheteur'], ecartees: number, voir?: (s: SourcePlan) => void): CarteResume {
  const gardees = parties.filter((p) => !p.retiree)
  const carte: CarteResume = { libelle: 'Parties', valeur: String(gardees.length), etat: ecartees > 0 ? ETAT_A_VERIFIER : undefined }
  if (!enChapitres(parties)) {
    const ajoutees = gardees.filter((p) => p.cle.includes('.ajout_')).length
    const habituelles = parties.length - gardees.length
    const morceaux = [ajoutees > 0 ? pluriel(ajoutees, 'ajoutée', 'ajoutées') : '', habituelles > 0 ? `${pluriel(habituelles, 'habituelle', 'habituelles')} à ajouter si utile` : '']
    return { ...carte, detail: morceaux.filter(Boolean).join(' · ') || 'Le plan du modèle, sans changement' }
  }
  const ids = groupesGardes(parties).map((g) => g.id)
  const siens = ids.filter((id) => id.startsWith('att_')).length
  const combien = pluriel(ids.length, 'chapitre', 'chapitres')
  if (!acheteur?.suivi || siens === 0) return { ...carte, detail: combien }
  if (acheteur.origine === 'criteres') {
    const parCritere = siens < ids.length ? `dont ${pluriel(siens, 'critère noté', 'critères notés')}` : 'un par critère noté'
    return { ...carte, detail: `${combien}, ${parCritere}`, source: sourceDeCarte(acheteur.source, voir) }
  }
  const dontSiens = siens < ids.length ? `dont ${siens} de l’acheteur` : ids.length > 1 ? 'ceux de l’acheteur' : 'celui de l’acheteur'
  return { ...carte, detail: `${combien}, ${dontSiens}`, source: sourceDeCarte(acheteur.source, voir) }
}

/** « Voir dans le dossier » : ouvre la source d'une case dans le panneau du dossier (`useSourceChamp`). */
export const versLeDossier = (ouvrir: (s: SourceFait) => void) => (s: SourcePlan) => {
  if (s.document) ouvrir({ document: s.document, page: s.page ?? null, excerpt: s.extrait ?? null })
}
