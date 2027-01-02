// L'étape « Décider » : ce que lit l'écran sans rien décider à la place de l'utilisateur — fonctions pures, 0 € API.
//  • `cartesResumeAO` : les quatre cartes de la bande de résumé (remise, visite, pièces, exigences), tirées des faits de
//    « L'AO en 30 secondes » (lib/carteAO.ts) ;
//  • `pointsAVerifier` : « À vérifier avant de vous engager » — délais, visite, variantes, garanties, pénalités (une ligne et un
//    lien : le détail des pénalités vit dans le bloc trésorerie, V3). Jamais un avis ni un chiffre de prix ;
//  • `texteACopier` : la question prête à poser sur le profil d'acheteur.
import type { CarteResume } from '@/components/etape'
import { sourceAdditif } from '@/lib/additifs'
import type { FaitCarte, SourceFait, ChampsCritiquesCarte } from '@/lib/carteAO'
import { espacesFr } from '@/lib/espacesFr'
import { usageIA, type ChampUsageIA } from '@/lib/usageIA'
import { formeMarche, type ChampFormeMarche } from '@/lib/formeMarche'
import { heuresInsertion, type ChampInsertion } from '@/lib/insertionSociale'
import { optionsPrevues, prestationsImposees, type ChampPrestations } from '@/lib/prestationsSupplementaires'
import { enumerer } from '@/lib/depotDossier'
import { motsSignificatifs } from '@/lib/motsSignificatifs'
import { dateLongue, joursDeVisite, joursSansVisite, limitesDeVisite, statutVisite, visitePassee } from '@/lib/carteAO'
import { phraseComptesUtiles } from '@/lib/resumePieces'
import { phraseExigences } from '@/lib/analyseLibelles'
import { pourcent } from '@/lib/utils'
import type { InfosMarche, PointAEclaircir, VisiteLue } from '@/types'

const AVERIFIER_RC = 'À vérifier dans le règlement'

const VISITE_PASSEE = 'Cette date est passée. Si vous avez fait la visite, joignez son attestation à l’étape Pièces. Sinon, demandez à l’acheteur si elle peut encore se faire avant de vous engager.'

/** Le règlement ne demande pas la visite, une autre pièce si : la source du fait est cette pièce. */
const VISITE_AU_REGLEMENT: Record<NonNullable<VisiteLue['reglement']>, string> = {
  conseillée: 'Le règlement la conseille seulement, cette pièce l’exige avant l’offre.',
  facultative: 'Le règlement la dit facultative, cette pièce l’exige avant l’offre.',
  aucune: 'Le règlement n’en prévoit aucune, cette pièce en exige une avant l’offre.',
}

/** « RC · page 4 » : la pièce et la page, sans rien inventer. */
export function libelleSource(s: { document: string; page: number | null } | null | undefined): string | null {
  if (!s?.document) return null
  return s.page ? `${s.document} · page ${s.page}` : s.document
}

const vers = (s: SourceFait | null | undefined, voir?: (s: SourceFait) => void) => {
  const libelle = libelleSource(s)
  return s && libelle ? { libelle, onVoir: voir ? () => voir(s) : undefined } : undefined
}

const JOUR_SEMAINE = /^(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+/

export function cartesResumeAO(
  faits: readonly FaitCarte[],
  exigences: { total: number; obligatoires: number } | null,
  voir?: (s: SourceFait) => void,
  questions?: DateQuestions | null,
): CarteResume[] {
  const f = Object.fromEntries(faits.map((x) => [x.id, x])) as Partial<Record<FaitCarte['id'], FaitCarte>>
  const cartes: CarteResume[] = []

  const remise = f.remise
  if (remise) {
    // « vendredi 20 novembre 2026 · 12h00 » : la date en grand, le jour de la semaine, l'heure et le temps restant en dessous
    const [date, ...suite] = remise.valeur.split(' · ')
    const jour = date.match(JOUR_SEMAINE)?.[1]
    cartes.push({
      libelle: 'Remise des offres', valeur: date.replace(JOUR_SEMAINE, ''), etat: remise.action ? 'a-verifier' : 'neutre',
      detail: [jour, ...suite, remise.reste].filter(Boolean).join(' · ') || undefined, source: vers(remise.source, voir),
    })
  } else {
    cartes.push({ libelle: 'Remise des offres', valeur: AVERIFIER_RC, etat: 'a-verifier' })
  }

  // La visite du site est dans « À vérifier avant de vous engager » : ici, la date limite des questions à l'acheteur.
  if (questions !== undefined) {
    const { libelle, valeur, precision } = libelleDateQuestions(questions)
    const trouvee = questions?.statut === 'trouvee' && Boolean(questions.date)
    const source = questions?.document ? { document: questions.document, page: null, excerpt: questions.extrait } : null
    cartes.push({
      libelle: questions?.regle === 'reponse_acheteur' ? libelle : 'Questions à l’acheteur jusqu’au', valeur: valeur.replace(JOUR_SEMAINE, ''), etat: trouvee ? 'neutre' : 'a-verifier',
      detail: precision ?? undefined, source: vers(source, voir),
    })
  }

  const comptes = f.pieces?.comptes
  if (comptes) {
    const { pretes, aJoindre, total } = comptes
    cartes.push({
      libelle: 'Pièces à joindre', valeur: String(aJoindre), rien: 'Aucune', etat: pretes === total ? 'pret' : 'a-verifier',
      jauge: { rempli: pretes, total },
      detail: phraseComptesUtiles({ ...comptes, aJoindre: 0 }) || `sur ${total} ${total > 1 ? 'demandées' : 'demandée'} au dépôt`,
    })
  }

  if (exigences && exigences.total > 0) {
    cartes.push({
      libelle: 'Exigences relevées', valeur: String(exigences.total), etat: 'neutre',
      detail: phraseExigences(exigences.total, exigences.obligatoires),
    })
  }
  return cartes
}

// ── À vérifier avant de vous engager ─────────────────────────────────────────

export interface PointAVerifier {
  id: 'ia' | 'signature' | 'forme' | 'prestations' | 'options' | 'variantes-exigees' | 'insertion' | 'penalites' | 'delai' | 'tranches' | 'visite' | 'variantes' | 'garanties' | 'validite' | 'negociation' | 'assurances'
  libelle: string
  valeur: string
  /** Sous la valeur, en plus petit : ce qu'une autre pièce en dit. */
  precision?: string
  source: SourceFait | null
  /** Pénalités : l'écran ajoute « Voir les pénalités » (vers le bloc trésorerie) au lieu de les détailler. */
  versTresorerie?: boolean
}

interface ChampsAVerifier extends ChampsCritiquesCarte {
  penalites?: { value: { retard: string | null; plafond: string | null } | null; source: SourceFait | null }
  validite_offres?: { value: string | null; source: SourceFait | null }
  usage_ia?: ChampUsageIA
  signature_offre?: { value: 'electronique' | 'signee' | null; source: SourceFait | null }
  forme_marche?: ChampFormeMarche
  prestations_supplementaires?: ChampPrestations
  options?: ChampPrestations
  variantes_exigees?: ChampPrestations
  variantes?: ChampVariantes
  negociation?: ChampNegociation
  tranches_optionnelles?: ChampTranches
  insertion?: ChampInsertion
}

/** Ce que le règlement dit des variantes à ce lot (`services/variantes_permises.py`) ; `sur` : ce qu'elles peuvent changer, `condition` : ce que
 *  l'acheteur écrit dans la case du lot, `base` : l'offre de base reste obligatoire. Ni oui ni non (`null`) : il n'en parle que pour d'autres
 *  lots, ceux de `pour`, ou il se contredit (`contredit` : ce qui les refuse, ce qui les permet, dans ses mots). */
export interface ChampVariantes {
  value: { autorisees: boolean | null; sur: string[]; condition?: string; base?: boolean; pour?: string[]; contredit?: [string, string] } | null
  source: SourceFait | null
}

/** Ce que le règlement dit de la négociation (`services/negociation.py`) ; `sans_elle` : il peut attribuer sur les offres remises. */
export interface ChampNegociation {
  value: { regime: 'prevue' | 'reservee' | 'exclue'; avec: string | null; sans_elle: boolean } | null
  source: SourceFait | null
}

/** Ce que le contrat dit de ses tranches optionnelles (`services/tranches_optionnelles.py`) ; `quand` : jusqu'à quand l'acheteur peut les
 *  décider, dans ses mots, `sans_indemnite` : il ne doit rien s'il y renonce. */
export interface ChampTranches {
  value: { quand: string | null; sans_indemnite: boolean; plusieurs: boolean } | null
  source: SourceFait | null
}

const NEGOCIATION = {
  prevue: 'L’acheteur prévoit de négocier',
  reservee: 'L’acheteur se réserve la possibilité de négocier',
  exclue: 'Le règlement n’en prévoit pas',
}

export interface ExigenceCitee { exigence_text: string; source_document?: string | null; source_page?: number | null; source_excerpt?: string | null }

/** La première exigence du dossier qui parle de ce sujet : sa pièce et sa page servent de source. */
export function sourceParMots(exigences: readonly ExigenceCitee[], mots: RegExp): SourceFait | null {
  const e = exigences.find((x) => x.source_document && (mots.test(x.exigence_text) || (x.source_excerpt ? mots.test(x.source_excerpt) : false)))
  return e?.source_document ? { document: e.source_document, page: e.source_page ?? null, excerpt: e.source_excerpt ?? null } : null
}

/** L’exigence qui redit le plus de mots de la valeur : la « preuve d’une assurance pour les risques professionnels » du règlement précédait
 *  l’article du cahier des clauses qui nomme chaque assurance. À égalité, la première. */
function sourceDe(valeur: string, exigences: readonly ExigenceCitee[], mots: RegExp): SourceFait | null {
  const dits = motsSignificatifs(valeur)
  const communs = (e: ExigenceCitee) => [...motsSignificatifs(`${e.exigence_text} ${e.source_excerpt ?? ''}`)].filter((mot) => dits.has(mot)).length
  const parlent = exigences.filter((e) => sourceParMots([e], mots)).map((e) => ({ e, n: communs(e) }))
  const plus = parlent.reduce<typeof parlent[number] | null>((m, x) => (m && m.n >= x.n ? m : x), null)
  return plus && sourceParMots([plus.e], mots)
}

// « la durée de garantie des articles », « des garanties techniques et financières » : d'autres garanties, à d'autres pages.
const RETENUE = /retenue de garantie|garantie (?:à première demande|bancaire)|caution (?:personnelle|bancaire|solidaire)/i

export function pointsAVerifier(
  champs: ChampsAVerifier | null | undefined, infos: InfosMarche | null | undefined, exigences: readonly ExigenceCitee[],
  maintenant: Date = new Date(),
): PointAVerifier[] {
  const points: PointAVerifier[] = []
  const i = infos ?? {}
  // Un additif a changé ce fait : la première exigence qui en parle, souvent celle du règlement, dit encore l'ancienne valeur.
  const source = (fait: string, mots: RegExp) => sourceAdditif(infos, fait) ?? sourceParMots(exigences, mots)

  const ia = usageIA(champs?.usage_ia)
  if (ia) points.push({ id: 'ia', libelle: 'Intelligence artificielle', ...ia })

  const signature = champs?.signature_offre
  if (signature?.value) {
    const electronique = signature.value === 'electronique'
    points.push({
      id: 'signature', libelle: 'Signature de l’offre',
      valeur: `L’offre se remet signée${electronique ? ' électroniquement' : ''}, dès le dépôt.`,
      precision: electronique ? 'Le certificat de signature se commande souvent une à deux semaines à l’avance.' : undefined,
      source: signature.source,
    })
  }

  const forme = formeMarche(champs?.forme_marche)
  if (forme) points.push({ id: 'forme', libelle: 'Forme du marché', ...forme })

  const prestations = prestationsImposees(champs?.prestations_supplementaires)
  if (prestations) points.push({ id: 'prestations', libelle: 'Prestations supplémentaires (PSE)', ...prestations })

  const options = optionsPrevues(champs?.options)
  // « Liste des PSE : » au règlement, sans qu’aucune pièce les impose : à chiffrer à part, sous leur vrai nom
  const desPSE = champs?.options?.value?.prestations.every((p) => p.code.startsWith('PSE'))
  if (options) points.push({ id: 'options', libelle: desPSE ? 'Prestations supplémentaires (PSE)' : 'Options', ...options })

  const exigees = prestationsImposees(champs?.variantes_exigees)
  if (exigees) points.push({ id: 'variantes-exigees', libelle: 'Variantes exigées', ...exigees })

  const insertion = heuresInsertion(champs?.insertion)
  if (insertion) points.push({ id: 'insertion', libelle: 'Clause d’insertion', ...insertion })

  const pen = champs?.penalites?.value
  if (pen?.retard || pen?.plafond || i.penalites_retard) {
    points.push({ id: 'penalites', libelle: 'Pénalités de retard', valeur: 'Le marché prévoit des pénalités de retard.', source: champs?.penalites?.source ?? source('penalites_retard', /p[ée]nalit/i), versTresorerie: true })
  }
  const delai = (champs?.delai_execution?.value ?? '').trim() || (i.duree_marche ?? '').trim()
  if (delai) points.push({ id: 'delai', libelle: 'Délai d’exécution', valeur: delai, source: champs?.delai_execution?.value ? champs.delai_execution.source : source('duree_marche', /d[ée]lai d.ex[ée]cution|dur[ée]e du march/i) })
  const t = champs?.tranches_optionnelles?.value
  if (t) {
    const sansRien = t.plusieurs ? 'Aucune indemnité si l’acheteur ne les retient pas.' : 'Aucune indemnité si l’acheteur ne la retient pas.'
    points.push({
      id: 'tranches', libelle: t.plusieurs ? 'Tranches optionnelles' : 'Tranche optionnelle', source: champs?.tranches_optionnelles?.source ?? null,
      valeur: t.quand ? `${t.plusieurs ? 'Décidées' : 'Décidée'} par l’acheteur ${t.quand}.` : sansRien,
      precision: t.quand && t.sans_indemnite ? sansRien : undefined,
    })
  }

  const v = champs?.visite_site?.value
  if (v?.statut === 'obligatoire' || v?.statut === 'facultative') {
    const passee = visitePassee(v, maintenant)
    points[passee ? 'unshift' : 'push']({
      id: 'visite', libelle: 'Visite du site',
      valeur: [statutVisite(v), joursDeVisite(v, maintenant) ?? (v.statut === 'obligatoire' ? 'date à planifier' : null)].filter(Boolean).join(', '),
      precision: [passee && VISITE_PASSEE, v.reglement && VISITE_AU_REGLEMENT[v.reglement], v.exigee_pour && `Le dossier ne l’exige que pour ${/^lots/.test(v.exigee_pour) ? 'les' : 'le'} ${v.exigee_pour}.`, limitesDeVisite({ limites: v.limites?.filter((l) => !passee || l.quoi !== 'annonce') }), joursSansVisite(v)].filter(Boolean).join(' ') || undefined,
      source: champs?.visite_site?.source ?? null,
    })
  }
  const duLot = champs?.variantes?.value
  if (duLot?.contredit) {
    points.push({
      id: 'variantes', libelle: 'Variantes', source: champs?.variantes?.source ?? null,
      valeur: `Le règlement dit les deux\u00a0: «\u00a0${espacesFr(duLot.contredit[0])}\u00a0» et «\u00a0${espacesFr(duLot.contredit[1])}\u00a0»`,
      precision: 'Avant d’en proposer une, demandez à l’acheteur s’il les accepte.',
    })
  } else if (duLot?.pour?.length) {
    points.push({
      id: 'variantes', libelle: 'Variantes', source: champs?.variantes?.source ?? null,
      valeur: `Le règlement n’en parle que pour ${duLot.pour.length > 1 ? 'les lots' : 'le lot'} ${enumerer(duLot.pour)}.`,
      precision: 'Avant d’en proposer une pour ce lot, demandez à l’acheteur s’il l’accepte.',
    })
  } else if (duLot) {
    points.push({
      id: 'variantes', libelle: 'Variantes', source: champs?.variantes?.source ?? null,
      valeur: duLot.autorisees ? `Les variantes sont autorisées pour ce lot${duLot.sur.length ? `\u00a0: ${duLot.sur.join(', ')}` : ''}.` : 'Les variantes ne sont pas autorisées pour ce lot.',
      precision: [duLot.condition, duLot.base && 'L’offre de base reste obligatoire.'].filter(Boolean).join(' ') || undefined,
    })
  } else if (typeof i.variantes_autorisees === 'boolean') {
    points.push({ id: 'variantes', libelle: 'Variantes', valeur: i.variantes_autorisees ? 'Les variantes sont autorisées.' : 'Les variantes ne sont pas autorisées.', source: source('variantes_autorisees', /variante/i) })
  }
  const garanties: string[] = []
  // Sans son taux, rien ici : « Trésorerie du marché » dit si le contrat en retient une.
  if (typeof i.retenue_garantie_pct === 'number' && i.retenue_garantie_pct > 0) {
    garanties.push(`retenue de garantie de ${pourcent(i.retenue_garantie_pct)}`)
    if (i.caution_remplacante === true) garanties.push('remplaçable par une garantie bancaire')
  }
  if (garanties.length) points.push({ id: 'garanties', libelle: 'Garanties', valeur: garanties[0].charAt(0).toUpperCase() + garanties.join(', ').slice(1) + '.', source: source('retenue_garantie_pct', RETENUE) })
  // La durée telle que le règlement l'écrit (« 6 mois ») ; une analyse d'avant ce champ n'en a que le nombre de jours.
  const validite = champs?.validite_offres
  if (typeof i.validite_offres_jours === 'number') {
    points.push({ id: 'validite', libelle: 'Validité de l’offre', valeur: validite?.value ?? `${i.validite_offres_jours} jours`, source: validite?.source ?? source('validite_offres_jours', /validit[ée] des offres|d[ée]lai de validit/i) })
  }
  const n = champs?.negociation?.value
  if (n) {
    points.push({
      id: 'negociation', libelle: 'Négociation', source: champs?.negociation?.source ?? null,
      valeur: `${NEGOCIATION[n.regime]}${n.avec && n.regime !== 'exclue' ? ` avec ${n.avec}` : ''}.`,
      precision: n.sans_elle ? 'Il peut aussi attribuer le marché sur les offres remises, sans négocier.' : undefined,
    })
  }
  const assurances = (i.assurances_specifiques ?? []).filter((a) => !/sous-?\s?traitant/i.test(a)) // celles d'un sous-traitant n'engagent pas l'entreprise
  if (assurances.length) points.push({ id: 'assurances', libelle: 'Assurances demandées', valeur: assurances.join('\u00a0; '), source: sourceDe(assurances.join(' '), exigences, /assurance/i) })
  return points
}

// ── Points à éclaircir ───────────────────────────────────────────────────────

/** Le texte à poser sur le profil d'acheteur : la question, sa référence dans le dossier, une formule de politesse. */
export function texteACopier(p: Pick<PointAEclaircir, 'question' | 'source_document' | 'source_page'>): string {
  const ref = p.source_document ? `\n(Référence : ${p.source_document}${p.source_page ? `, page ${p.source_page}` : ''}.)` : ''
  return `Bonjour,\n\n${p.question.trim()}${ref}\n\nMerci par avance de votre réponse.`
}

export interface DateQuestions {
  statut: 'trouvee' | 'a_verifier'
  regle: 'absolue' | 'relative' | 'reponse_acheteur' | null
  date: string | null
  heure: string | null
  jours: number | null
  document: string | null
  page?: number | null
  extrait: string | null
  motif: string | null
  rappel?: string
}

/** « 12 mars 2027 » ou « À vérifier dans le règlement », avec la manière dont la date est obtenue. */
export function libelleDateQuestions(d: DateQuestions | null | undefined): { libelle: string; valeur: string; precision: string | null } {
  const reponse = d?.regle === 'reponse_acheteur'
  const libelle = reponse ? 'Réponses de l’acheteur jusqu’au' : 'Date limite des questions'
  if (!d || d.statut !== 'trouvee' || !d.date) return { libelle, valeur: AVERIFIER_RC, precision: d?.extrait ? 'Le règlement donne une formule que Synorix ne peut pas calculer seul.' : null }
  const jour = dateLongue(d.date)
  const nb = d.jours ? `${d.jours} ${d.jours > 1 ? 'jours' : 'jour'}` : ''
  return {
    libelle,
    valeur: d.heure ? `${jour} · ${d.heure}` : jour,
    precision: reponse
      ? `Posez vos questions avant cette date : l’acheteur répond ${nb} avant la remise des offres.`
      : d.regle === 'relative' && d.jours ? `${nb} avant la remise des offres` : null,
  }
}
