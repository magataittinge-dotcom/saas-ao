// Carte « L'AO en 30 secondes » (bloc 9, tranche 4) — fonction pure, sans JSX.
//
// Elle résume l'AO en quelques faits, calculés SANS appel IA depuis l'analyse déjà
// en base : l'AO (infos du marché), les champs critiques lus dans le RC (chacun avec
// sa source), la checklist des pièces et la fiche de décision. Un fait sans donnée
// n'est pas affiché. Aucun avis ni conseil sur les prix : le montant du marché n'est
// pas repris ici (il n'est affiché nulle part ailleurs) ; les critères de jugement
// sont rapportés tels que le RC les pondère.

import { echeanceAO, etatEcheance, type EcheanceSource } from '@/lib/echeance'
import { jourIsoParis, premierDuMois } from '@/lib/dateParis'
import { espacesFr } from '@/lib/espacesFr'
import { comptesDetailles, phraseComptesUtiles, type ComptesPieces } from '@/lib/resumePieces'
import { lotsConsultes } from '@/lib/lotsSource'
import type { EntreeStatutPiece } from '@/lib/statutPiece'
import { pourcent } from '@/lib/utils'
import type { InfosMarche, SourceFait, StatutVisite, VisiteLue } from '@/types'

export type { SourceFait }

/** La remise lue au règlement, et ce qui cloche dans la façon dont il l'écrit. */
export interface RemiseLue {
  date: string
  heure: string | null
  jour_ecrit?: string
  annee_ecrite?: { annee: number; preuve: string }
}

export interface ChampsCritiquesCarte {
  date_limite_remise?: { value: RemiseLue | null; source: SourceFait | null }
  visite_site?: { value: VisiteLue | null; source: SourceFait | null }
  criteres?: { value: CritereNote[] | null; source: SourceFait | null }
  delai_execution?: { value: string | null; source: SourceFait | null }
}

export interface ProjetCarte {
  name?: string
  deadline?: string | null
  echeance?: EcheanceSource | null
  echeance_dossier?: EcheanceSource | null
  maitre_ouvrage?: string | null
  selected_lot_name?: string | null
  lots_detectes?: { nom: string; hors_consultation?: boolean }[] | null
  criteres_jugement?: CritereNote[] | null
  infos_marche?: {
    objet?: string | null
    maitre_ouvrage?: string | null
    maitre_oeuvre?: string | null
    lots?: string[] | null
    date_limite_reponse?: string | null
    duree_marche?: string | null
    additifs?: InfosMarche['additifs']
  } | null
}

export interface ConditionsCarte {
  /** Conditions relevées dans le DCE (ou qui correspondent au profil). */
  relevees: number
  /** Conditions à confirmer par l'utilisateur. */
  aConfirmer: number
}

export type IdFaitCarte =
  | 'acheteur' | 'oeuvre' | 'objet' | 'lots' | 'remise' | 'visite' | 'pieces' | 'criteres' | 'delai' | 'decision'

export interface FaitCarte {
  id: IdFaitCarte
  libelle: string
  valeur: string
  /** Complément discret : temps restant, date de visite… */
  reste?: string
  /** Une phrase dessous : ce que dit la source, quand la valeur en est une autre (date de remise corrigée). */
  note?: string
  /** Source dans le DCE, si elle existe. */
  source?: SourceFait | null
  /** Le fait demande une action de l'utilisateur (ambre). */
  action?: boolean
  /** Fait sur toute la largeur de la carte (texte long). */
  large?: boolean
  /** Pièces : les nombres derrière le libellé (bande de résumé de l'étape Décider). */
  comptes?: ComptesPieces
}

export interface EntreeCarte {
  projet: ProjetCarte
  champs?: ChampsCritiquesCarte | null
  pieces?: readonly EntreeStatutPiece[] | null
  conditions?: ConditionsCarte | null
  maintenant?: Date
}

const VISITE: Record<StatutVisite, string> = {
  obligatoire: 'Obligatoire', facultative: 'Facultative', aucune: 'Aucune visite prévue', non_mentionnee: 'Non mentionnée dans le dossier',
}

/** « Facultative, mais notée » : personne n'y oblige, et ne pas la faire coûte des points. « Recommandée, … » : ce que l'acheteur a répondu à un
 *  candidat, pour ce lot. */
export const statutVisite = (v: Pick<VisiteLue, 'statut' | 'notee' | 'conseillee' | 'compte' | 'exigee_pour'>): string => {
  if (v.statut !== 'facultative') return VISITE[v.statut]
  if (v.notee) return v.conseillee ? 'Recommandée, et notée' : 'Facultative, mais notée'
  if (v.compte) return `${v.conseillee ? 'Recommandée, et' : 'Facultative, mais'} prise en compte dans l’analyse des offres`
  return v.conseillee ? 'Recommandée par l’acheteur' : v.exigee_pour ? 'Facultative pour ce lot' : VISITE.facultative
}

const MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
  'septembre', 'octobre', 'novembre', 'décembre']
const JOURS = ['dimanche', 'lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi']

/** « vendredi 20 novembre 2026 » à partir d'AAAA-MM-JJ (sans fuseau, sans Intl). */
export function dateLongue(iso: string): string {
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (!m) return iso
  const jour = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
  return premierDuMois(`${JOURS[jour.getDay()]} ${Number(m[3])} ${MOIS[Number(m[2]) - 1]} ${m[1]}`)
}

/** « le jeudi 11 juillet 2024 à 14 h » ; tous ceux que le règlement propose, l'année une fois ; « du … au … » pour une période ou plus de quatre.
 *  `aPartirDu` : sans les jours déjà passés, tant qu'il en reste un où aller. */
export function joursDeVisite({ date, jours: proposes = [], periode, heures = {} }: Pick<VisiteLue, 'date' | 'jours' | 'periode' | 'heures'>, aPartirDu?: Date): string | null {
  const aSonHeure = (iso: string) => (heures[iso] ? ` ${heures[iso]}` : '')
  const restants = aPartirDu && !periode ? proposes.filter((j) => j >= jourIsoParis(aPartirDu)) : []
  const jours = restants.length > 0 ? restants : proposes
  const seul = jours.length === 1 ? jours[0] : date
  if (jours.length < 2) return seul ? `le ${dateLongue(seul)}${aSonHeure(seul)}` : null
  const dernier = jours[jours.length - 1]
  const dits = jours.map((j) => (j === dernier || j.slice(0, 4) !== dernier.slice(0, 4) ? dateLongue(j) : dateLongue(j).slice(0, -5)))
  const commune = jours.every((j) => heures[j] && heures[j] === heures[dernier])
  if (periode) return `du ${dits[0]} au ${dits[dits.length - 1]}${heures[dernier] ? `, ${heures[dernier]}` : ''}`
  if (jours.length > 4) return `${jours.length} jours proposés, du ${dits[0]} au ${dits[dits.length - 1]}${commune ? `, ${heures[dernier]}` : ''}`
  const chacun = commune ? dits : dits.map((d, i) => d + aSonHeure(jours[i]))
  return `jours proposés\u00a0: ${chacun.slice(0, -1).join(', ')} ou ${chacun[chacun.length - 1]}${commune ? `, chaque fois ${heures[dernier]}` : ''}`
}

/** Une visite obligatoire dont le dernier jour est derrière nous : faite, son attestation se joint ; manquée, l'offre peut être écartée. */
export function visitePassee({ statut, date, jours = [], limites = [] }: VisiteLue, maintenant: Date = new Date()): boolean {
  const dernier = jours[jours.length - 1] ?? date ?? limites.find((l) => l.quoi === 'visite')?.date
  return statut === 'obligatoire' && !!dernier && dernier < jourIsoParis(maintenant)
}

/** « À demander au plus tard 8 jours calendaires avant la remise des offres. » : ce que le règlement fixe à la demande, à l'annonce, à la visite. */
export function limitesDeVisite({ limites = [] }: Pick<VisiteLue, 'limites'>): string | null {
  const dites = limites.map(({ quoi, delai, date }) => quoi === 'annonce'
    ? (delai ? `Prévenez l’acheteur au plus tard ${delai} avant la visite.` : 'Sur inscription ou rendez-vous auprès de l’acheteur.')
    : `${quoi === 'demande' ? 'À demander' : 'À faire'} au plus tard ${date ? `le ${dateLongue(date)}` : `${delai} avant la remise des offres`}.`)
  return dites.join(' ') || null
}

/** « Aucune visite du mercredi 23 décembre 2026 au dimanche 3 janvier 2027. » : les jours où le règlement n'en organise pas. */
export function joursSansVisite({ sans = [] }: Pick<VisiteLue, 'sans'>): string | null {
  const dits = sans.map(([du, au]) => (du === au ? `le ${dateLongue(du)}` : `du ${dateLongue(du)} au ${dateLongue(au)}`))
  return dits.length ? `Aucune visite ${dits.join(', ni ')}.` : null
}

/** « Le règlement indique le vendredi 20 mars 2026, 12h00. » : dit quand la date suivie en est une autre ; un additif qui l'a changée est nommé. */
export function rappelReglement(r: EcheanceSource, infos: ProjetCarte['infos_marche']): string {
  const additif = (infos?.additifs?.date_limite_reponse ?? infos?.additifs?.heure_limite_reponse)?.source.document
  return `${additif ? `«\u00a0${additif}\u00a0»` : 'Le règlement'} indique le ${dateLongue(r.date)}${r.heure ? `, ${r.heure}` : ''}.`
}

/** « lundi 16 février 2027 » au règlement, un mardi (`remise.jour_contredit`) : la question est prête dans les questions à l'acheteur. */
export const jourContredit = (ecrit: string, date: string): string =>
  `Le règlement écrit «\u00a0${ecrit}\u00a0», et ce jour est un ${dateLongue(date).split(' ')[0]}\u00a0: à faire confirmer par l’acheteur.`

/** « 15 janvier 2026 » au règlement, et la visite le 2 décembre 2026 (`remise.annee_contredite`) : la question est prête elle aussi. */
export const anneeContredite = ({ annee, preuve }: NonNullable<RemiseLue['annee_ecrite']>, date: string): string =>
  `Le règlement écrit «\u00a0${annee}\u00a0», alors que ${espacesFr(preuve)}\u00a0: Synorix retient ${date.slice(0, 4)}. Vérifiez la date sur la plateforme de l’acheteur.`

const noteDeLaRemise = ({ jour_ecrit, annee_ecrite }: RemiseLue, date: string): string | undefined =>
  annee_ecrite ? anneeContredite(annee_ecrite, date) : jour_ecrit ? jourContredit(jour_ecrit, date) : undefined

/** Le même jour, et la même heure ou aucune : le règlement dit la même chose, et il donne l'heure et la source. */
const memeRemise = (suivie: EcheanceSource, reglement: EcheanceSource): boolean =>
  suivie.date.slice(0, 10) === reglement.date.slice(0, 10) && (!suivie.heure || suivie.heure === reglement.heure)

function tempsRestant(source: EcheanceSource, maintenant: Date): { texte: string; action: boolean } | null {
  const e = etatEcheance(source, maintenant)
  if (e.etat === 'sans_date') return null
  // Passée : le bandeau de l'AO le dit, une fois, avec la date et le geste (« Mettre à jour le statut ») ; le fait ne le redit pas.
  if (e.etat === 'passee') return null
  if (e.etat === 'aujourdhui') {
    return { texte: source.heure ? `aujourd’hui, avant ${source.heure}` : 'aujourd’hui', action: true }
  }
  const jours = e.jours ?? 0
  return { texte: jours === 1 ? 'demain' : `dans ${jours} jours`, action: e.etat === 'proche' }
}

const texteNet = (v: string | null | undefined) => (v ?? '').replace(/\s+/g, ' ').trim()

/** « Valeur technique 60 % · Prix 40 % ». Insécables (jury, tour 3 : « Valeur technique 50 » / « % » en fin de ligne à 390 px) :
 *  le poids tient à son signe et au critère. Un règlement qui les classe sans les pondérer : les noms seuls. */
export const listeCriteres = (criteres: readonly { nom: string; poids: number | null }[]): string =>
  criteres.filter((c) => c && c.nom).map((c) => (c.poids == null ? texteNet(c.nom) : `${texteNet(c.nom)}\u00a0${pourcent(c.poids)}`)).join(' · ')

interface CritereNote { nom: string; poids: number | null; sous_criteres?: { nom: string; poids: number | null }[] }

const SOUS_CRITERES_DITS = 3
const NOM_COURT = 70
const enBref = (nom: string) => (nom.length <= NOM_COURT ? nom : `${nom.slice(0, NOM_COURT).replace(/[\s,;:(–-]+\S*$/, '').replace(/\s*\([^)]*$/, '')}…`)

/** Ce qui pèse le plus dans la note, hors prix : « Planning détaillé à la semaine (22), … sur 60 ». Rien si le règlement ne chiffre pas ses
 *  sous-critères, s’ils ne font pas la note du critère, ou s’ils changent d’un lot à l’autre. */
export function plusNotes(criteres: readonly CritereNote[]): string | undefined {
  const technique = criteres.filter((c) => c?.nom && !/\bprix\b/i.test(c.nom)).reduce<CritereNote | null>((m, c) => ((m?.poids ?? 0) >= (c.poids ?? 0) ? m : c), null)
  const sous = (technique?.sous_criteres ?? []).filter((s) => s?.nom && s.poids)
  const somme = sous.reduce((n, s) => n + (s.poids ?? 0), 0)
  if (!technique?.poids || sous.length < 2 || Math.abs(somme - technique.poids) > 0.5 || [technique, ...sous].some((c) => /\blots?\b/i.test(c.nom))) return undefined
  const dits = [...sous].sort((a, b) => (b.poids ?? 0) - (a.poids ?? 0)).slice(0, SOUS_CRITERES_DITS)
  return `Le plus noté dans «\u00a0${texteNet(technique.nom)}\u00a0»\u00a0: ${dits.map((s) => `${enBref(texteNet(s.nom))} (${String(s.poids).replace('.', ',')})`).join(', ')}, sur ${String(technique.poids).replace('.', ',')}.`
}

export function construireCarteAO(e: EntreeCarte): FaitCarte[] {
  const { projet, champs } = e
  const maintenant = e.maintenant ?? new Date()
  const infos = projet.infos_marche ?? {}
  const faits: FaitCarte[] = []

  const acheteur = texteNet(infos.maitre_ouvrage ?? projet.maitre_ouvrage)
  if (acheteur) faits.push({ id: 'acheteur', libelle: 'Acheteur', valeur: acheteur })

  const oeuvre = texteNet(infos.maitre_oeuvre)
  if (oeuvre) faits.push({ id: 'oeuvre', libelle: 'Maîtrise d’œuvre', valeur: oeuvre })

  const objet = texteNet(infos.objet)
  if (objet) faits.push({ id: 'objet', libelle: 'Objet', valeur: objet, large: true })

  const lots = texteNet(projet.selected_lot_name)
    || (infos.lots?.length ? infos.lots.map(texteNet).join(' · ') : '')
    || lotsConsultes(projet.lots_detectes).map((l) => texteNet(l.nom)).join(' · ')
  if (lots) faits.push({ id: 'lots', libelle: (lots.includes(' · ') ? 'Lots' : 'Lot'), valeur: lots, large: lots.length > 50 })

  // Remise des offres : le champ lu dans le RC (avec sa source), sauf si l'échéance de l'AO est une autre date (reportée par
  // l'acheteur, venue de l'avis) : elle s'affiche, et le règlement est rappelé dessous avec sa source.
  const lue = champs?.date_limite_remise
  const reglement: EcheanceSource | null = lue?.value?.date ? lue.value : null
  const suivie = echeanceAO(projet)
  const corrigee = Boolean(projet.deadline && suivie && !(reglement && memeRemise(suivie, reglement)))
  const echeance = corrigee ? suivie : reglement ?? suivie
  if (echeance?.date && /^\d{4}-\d{2}-\d{2}/.test(echeance.date)) {
    const reste = tempsRestant(echeance, maintenant)
    const rappel = corrigee ? reglement ?? projet.echeance_dossier : null
    faits.push({
      id: 'remise', libelle: 'Remise des offres',
      valeur: `${dateLongue(echeance.date)}${echeance.heure ? ` · ${echeance.heure}` : ''}`,
      reste: reste?.texte, action: reste?.action,
      note: rappel ? rappelReglement(rappel, projet.infos_marche) : !corrigee && lue?.value ? noteDeLaRemise(lue.value, echeance.date) : undefined,
      source: reglement ? lue?.source ?? null : null,
    })
  }

  const visite = champs?.visite_site?.value
  if (visite) {
    const obligatoire = visite.statut === 'obligatoire'
    faits.push({
      id: 'visite', libelle: 'Visite du site',
      valeur: statutVisite(visite),
      reste: `${joursDeVisite(visite, maintenant) ?? (obligatoire ? 'date à planifier' : '')}${visitePassee(visite, maintenant) ? ', date passée' : ''}` || undefined,
      action: obligatoire && !visite.date,
      source: champs?.visite_site?.source ?? null,
    })
  }

  // Les mêmes comptes et les mêmes mots qu'à l'étape Pièces, et jamais un zéro (« 14 à joindre · 0 prête »).
  const comptes = comptesDetailles(e.pieces ?? [], echeance?.date ?? null)
  if (comptes.total > 0) faits.push({ id: 'pieces', libelle: 'Pièces', valeur: phraseComptesUtiles(comptes), action: comptes.pretes < comptes.total, comptes })

  const notes = champs?.criteres?.value ?? projet.criteres_jugement ?? []
  const criteres = listeCriteres(notes)
  if (criteres) faits.push({ id: 'criteres', libelle: 'Critères de jugement', valeur: criteres, note: plusNotes(notes), source: champs?.criteres?.source ?? null, large: true })

  const delai = texteNet(champs?.delai_execution?.value) || texteNet(infos.duree_marche)
  if (delai) {
    faits.push({
      id: 'delai', libelle: 'Délai d’exécution', valeur: delai,
      source: champs?.delai_execution?.value ? champs.delai_execution.source : null, large: delai.length > 40,
    })
  }

  if (e.conditions && e.conditions.relevees + e.conditions.aConfirmer > 0) {
    const { relevees, aConfirmer } = e.conditions
    faits.push({
      id: 'decision', libelle: 'Fiche de décision',
      valeur: `${relevees} ${relevees > 1 ? 'conditions relevées' : 'condition relevée'} dans le dossier`,
      reste: aConfirmer > 0 ? `${aConfirmer} à confirmer par vous` : undefined,
    })
  }

  return faits
}

/** « 14h00 » → « 14 h », « 9h30 » → « 9 h 30 » : l'heure écrite comme dans le bandeau de l'AO (une seule écriture par page). Affichage. */
export function heureLisible(texte: string): string {
  return texte.replace(/\b(\d{1,2})\s?h\s?(\d{2})\b/g, (_, h: string, m: string) => (m === '00' ? `${h}\u00a0h` : `${h}\u00a0h\u00a0${m}`))
}
