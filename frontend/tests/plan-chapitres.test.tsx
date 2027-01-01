// Le plan du mémoire quand le dossier de l'acheteur en donne les chapitres : numéros, gestes, demandes laissées de côté, écran.
// Le plan habituel (parties A, B et C) : plan-memoire-lib, plan-redaction-ecrans.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import AjouterPartie from '@/components/plan/AjouterPartie'
import { AutrePlan, ConfirmerPlan } from '@/components/plan/ChangerDePlan'
import PartiesHabituelles from '@/components/plan/PartiesHabituelles'
import { demandePar } from '@/components/plan/demandePar'
import { ChampTitre } from '@/components/ui/champ'
import { numerosDeLAcheteur, numerosDuPlan } from '@/lib/numerosPlan'
import {
  MAX_CHAPITRES, MAX_PARTIES, MAX_TITRE, NOUVEAU_CHAPITRE, ajouter, basculerRetrait, carteParties, corpsPlan, demandesEcartees, groupesOuAjouter, partiesDemandees, deplacer,
  parGroupe, partieQuiOuvre, peutDeplacer, renommer, renommerChapitre, supprimerAjout, type PartiePlan, type SourcePlan, type VuePlan,
} from '@/lib/planMemoire'
import { cartesPreparation } from '@/routes/project/StepMemoire'
import StepPlan from '@/routes/project/StepPlan'
import type { Project } from '@/types'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const MOYENS = { id: 'att_0000000001', titre: 'Moyens humains et matériels' }
const METHODE = { id: 'att_0000000002', titre: 'Méthodologie d’exécution' }
const DELAIS = { id: 'att_0000000003', titre: 'Délais et qualité' }
const DU_CADRE: SourcePlan = { type: 'cadre', id: 'doc-cadre', document: 'Cadre de mémoire.pdf', page: 1, extrait: '1. Moyens humains et matériels' }
const demande = (id: string, libelle: string, numero = '', source = DU_CADRE) => ({ id, libelle, numero, source })

const p = (cle: string, titre: string, chapitre: PartiePlan['chapitre'], plus: Partial<PartiePlan> = {}): PartiePlan => ({
  cle, partie: cle.split('.')[0] as PartiePlan['partie'], titre, titre_modele: titre, retiree: false, attendue: null, chapitre,
  fiche: { references: null, personnes: null, materiel: null, voulu: '' },
  sous_criteres: [], attendues: [], source: null, exigences: [], propose: { references: [], personnes: [], materiel: [] }, ...plus,
})
const ORGANIGRAMME = p('partie_a.organigramme', 'Équipe dédiée', MOYENS)
const MATERIELS = p('partie_c.materiels', 'Matériel mis à disposition', MOYENS)
const METHODOLOGIE = p('partie_c.methodologie', METHODE.titre, METHODE)
const SECURITE = p('partie_b.securite', 'Sécurité du chantier', METHODE)
const DELAI = p('partie_c.delai', 'Délais', DELAIS)
/** 1 Moyens (1.1, 1.2) · 2 Méthodologie (ouverte par une partie du même titre, puis 2.1) · 3 Délais (3.1). */
const PLAN = [ORGANIGRAMME, MATERIELS, METHODOLOGIE, SECURITE, DELAI]
const ranges = (plan: readonly PartiePlan[]) => parGroupe(plan).map((g) => [g.id.slice(-1), ...g.parties.map((q) => q.cle.split('.')[1])].join(' '))
const RANGES = ranges(PLAN)

// ── Les numéros ──────────────────────────────────────────────────────────────

const EXEMPLES = JSON.parse(lire('../backend/tests/fixtures/numeros_du_plan.json')) as { cas: {
  nom: string; numeros: Record<string, string>; chapitres: Record<string, string>
  parties: { cle: string; titre: string; chapitre: { id: string; titre: string }; attendue: string | null; retiree: boolean; numero: string | null }[]
}[] }

for (const cas of EXEMPLES.cas) {
  test(`les numéros de l'écran sont ceux du Word : ${cas.nom}`, () => {
    const parties = cas.parties.map(({ numero: _, ...q }) => p(q.cle, q.titre, q.chapitre, q))
    const lus = numerosDuPlan(parties, new Map(Object.entries(cas.numeros)))
    assert.deepEqual(Object.fromEntries(lus.parties), Object.fromEntries(cas.parties.flatMap((q) => (q.numero === null ? [] : [[q.cle, q.numero]]))))
    assert.deepEqual(Object.fromEntries(lus.chapitres), cas.chapitres)
  })
}

test('les numéros de l’acheteur se lisent dans ce que le serveur dit de ses demandes', () => {
  const chapitres = [{ ...MOYENS, demande: demande(MOYENS.id, MOYENS.titre, '1') }, { ...METHODE, demande: null }]
  const parties = [p('partie_a.organigramme', 'Équipe', MOYENS, { attendues: [demande('att_00000000a1', 'Équipe', '1.1')] }), SECURITE]
  assert.deepEqual([...numerosDeLAcheteur(parties, chapitres)], [[MOYENS.id, '1'], ['att_00000000a1', '1.1']])
})

// ── Les gestes ───────────────────────────────────────────────────────────────

test('la partie qui ouvre un chapitre est la première gardée, sous le même titre que lui', () => {
  assert.equal(partieQuiOuvre(PLAN, METHODE.id), METHODOLOGIE.cle)
  assert.equal(partieQuiOuvre(PLAN, MOYENS.id), null)
  assert.equal(partieQuiOuvre(renommer(PLAN, METHODOLOGIE.cle, ' Méthodologie  d’exécution '), METHODE.id), METHODOLOGIE.cle)
  assert.equal(partieQuiOuvre(basculerRetrait(PLAN, METHODOLOGIE.cle), METHODE.id), null)
  assert.equal(partieQuiOuvre([SECURITE, METHODOLOGIE], METHODE.id), null)                   // elle n'est pas la première
  assert.equal(partieQuiOuvre([p('partie_a.x', 'Même titre', null)], 'partie_a'), null)      // le plan habituel n'a pas de chapitre
})

test('monter et descendre : d’un cran, et d’un chapitre au suivant', () => {
  assert.deepEqual(RANGES, ['1 organigramme materiels', '2 methodologie securite', '3 delai'])
  assert.deepEqual(ranges(deplacer(PLAN, ORGANIGRAMME.cle, 1)), ['1 materiels organigramme', '2 methodologie securite', '3 delai'])
  // vers le chapitre suivant : juste après la partie qui l'ouvre, ou en tête quand aucune ne l'ouvre
  assert.deepEqual(ranges(deplacer(PLAN, MATERIELS.cle, 1)), ['1 organigramme', '2 methodologie materiels securite', '3 delai'])
  assert.deepEqual(ranges(deplacer(PLAN, SECURITE.cle, 1)), ['1 organigramme materiels', '2 methodologie', '3 securite delai'])
  // vers le chapitre précédent : à la fin. Juste après la partie qui ouvre, la partie passe par-dessus elle
  assert.deepEqual(ranges(deplacer(PLAN, SECURITE.cle, -1)), ['1 organigramme materiels securite', '2 methodologie', '3 delai'])
  assert.deepEqual(deplacer(PLAN, SECURITE.cle, -1).find((q) => q.cle === SECURITE.cle)?.chapitre, MOYENS)
  // la partie qui ouvre se déplace comme une autre : dans son chapitre, celle d'après l'ouvre alors sous son propre titre
  assert.deepEqual(ranges(deplacer(PLAN, METHODOLOGIE.cle, 1)), ['1 organigramme materiels', '2 securite methodologie', '3 delai'])
  assert.deepEqual(PLAN.map((q) => q.chapitre?.id.slice(-1)).join(''), '11223', 'le plan reçu n’est jamais modifié')
})

test('un chapitre de l’acheteur garde au moins une partie ; un chapitre ajouté peut se vider', () => {
  for (const sens of [-1, 1] as const) {
    assert.deepEqual(ranges(deplacer(PLAN, DELAI.cle, sens)), RANGES)
    assert.equal(peutDeplacer(PLAN, DELAI.cle, sens), false)
  }
  // une partie retirée ne compte pas : la dernière gardée reste
  assert.equal(peutDeplacer(basculerRetrait(PLAN, METHODOLOGIE.cle), SECURITE.cle, -1), false)
  const avec = ajouter(PLAN, NOUVEAU_CHAPITRE, 'Nos engagements')
  assert.deepEqual(ranges(deplacer(avec, 'partie_c.ajout_1', -1)), ['1 organigramme materiels', '2 methodologie securite', '3 delai ajout_1'])
  // aux deux bouts du plan, rien
  assert.equal(peutDeplacer(PLAN, ORGANIGRAMME.cle, -1), false)
  assert.equal(peutDeplacer(avec, 'partie_c.ajout_1', 1), false)
  assert.equal(peutDeplacer(PLAN, MATERIELS.cle, 1), true)
  assert.equal(peutDeplacer(PLAN, SECURITE.cle, 1), true, 'à la même place, dans le chapitre d’après')
  assert.equal(peutDeplacer(PLAN, 'inconnue', 1), false)
})

test('un déplacement saute les parties retirées', () => {
  const plan = basculerRetrait([...PLAN.slice(0, 2), p('partie_a.vehicules', 'Véhicules', MOYENS), ...PLAN.slice(2)], MATERIELS.cle)
  assert.deepEqual(ranges(deplacer(plan, ORGANIGRAMME.cle, 1))[0], '1 vehicules materiels organigramme')
})

test('ajouter une partie : à la fin d’un chapitre, ou dans un chapitre nouveau qu’elle ouvre', () => {
  const dedans = ajouter(PLAN, MOYENS.id, '  Véhicules  ')
  assert.deepEqual(ranges(dedans), ['1 organigramme materiels ajout_1', ...RANGES.slice(1)])
  const partie = dedans.find((q) => q.cle.includes('ajout_1'))
  assert.deepEqual([partie?.titre, partie?.chapitre, partie?.attendue], ['Véhicules', MOYENS, null])

  const nouveau = ajouter(dedans, NOUVEAU_CHAPITRE, 'Nos engagements')
  assert.deepEqual(nouveau[nouveau.length - 1].chapitre, { id: 'chap_1', titre: 'Nos engagements' })
  assert.equal(partieQuiOuvre(nouveau, 'chap_1'), 'partie_c.ajout_2')
  assert.equal(ajouter(nouveau, NOUVEAU_CHAPITRE, 'Variante').pop()?.chapitre?.id, 'chap_2')
  assert.deepEqual(ranges(ajouter(PLAN, 'chapitre inconnu', 'Autre'))[2], '3 delai ajout_1')      // à défaut, le dernier chapitre
  assert.deepEqual(ranges(ajouter(basculerRetrait(PLAN, DELAI.cle), DELAIS.id, 'Planning'))[2], '3 delai ajout_1')
})

test('ajouter une partie : jamais au-delà de ce que le serveur accepte', () => {
  const plein = Array.from({ length: MAX_PARTIES }, (_, i) => p(`partie_c.ajout_${i + 1}`, `Partie ${i}`, MOYENS))
  assert.equal(ajouter(plein, MOYENS.id, 'Une de plus').length, MAX_PARTIES)
  const tous = Array.from({ length: MAX_CHAPITRES }, (_, i) => p(`partie_c.ajout_${i + 1}`, `Partie ${i}`, { id: `chap_${i + 1}`, titre: `Chapitre ${i}` }))
  assert.equal(ajouter(tous, NOUVEAU_CHAPITRE, 'Un de plus').length, MAX_CHAPITRES)
  assert.equal(ajouter(tous, 'chap_3', 'Une partie').length, MAX_CHAPITRES + 1)
  // le plan habituel n'a pas de chapitres : rien ne s'y mélange, le serveur le refuserait
  assert.equal(ajouter([p('partie_a.x', 'X', null)], NOUVEAU_CHAPITRE, 'Un chapitre').length, 1)
  assert.equal(ajouter([p('partie_a.x', 'X', null)], 'partie_a', 'Une partie')[1].chapitre, null)
})

test('le titre d’un chapitre vaut pour toutes ses parties, et pour celle qui l’ouvre', () => {
  const plan = renommerChapitre(PLAN, METHODE.id, 'Notre méthode', METHODOLOGIE.cle)
  assert.deepEqual(plan.map((q) => [q.chapitre?.titre, q.titre]).slice(2, 4), [['Notre méthode', 'Notre méthode'], ['Notre méthode', SECURITE.titre]])
  assert.deepEqual(plan.filter((q) => q.chapitre?.id !== METHODE.id), [ORGANIGRAMME, MATERIELS, DELAI])
  // sans partie qui l'ouvre, aucune n'est renommée, même si la saisie passe par son titre
  assert.deepEqual(renommerChapitre(PLAN, DELAIS.id, 'Délais', null).pop()?.titre, 'Délais')
  assert.deepEqual(renommerChapitre(renommerChapitre(PLAN, DELAIS.id, 'Délais', null), DELAIS.id, 'Délais tenus', null).pop()?.titre, 'Délais')
  assert.equal(renommerChapitre(PLAN, DELAIS.id, 'x'.repeat(200), null).pop()?.chapitre?.titre.length, MAX_TITRE)
})

test('une partie que le dossier demande se retire, elle ne se supprime pas, même hors du modèle', () => {
  const plan = [...PLAN, p('partie_c.ajout_1', 'Mémoire environnemental', DELAIS, { attendue: 'att_00000000c1' }), p('partie_c.ajout_2', 'Les nôtres', DELAIS)]
  assert.equal(supprimerAjout(plan, 'partie_c.ajout_1').length, plan.length)
  assert.deepEqual(supprimerAjout(plan, 'partie_c.ajout_2').map((q) => q.cle), plan.slice(0, -1).map((q) => q.cle))
})

test('le serveur reçoit le chapitre de chaque partie, et rien de ce qu’il recalcule', () => {
  const corps = corpsPlan([p('partie_b.securite', 'Sécurité', METHODE, { attendues: [demande('att_00000000b1', 'Sécurité', '2.1')] })])
  assert.deepEqual(corps.parties[0].chapitre, METHODE)
  assert.deepEqual(Object.keys(corps.parties[0]).sort(), ['attendue', 'chapitre', 'cle', 'fiche', 'retiree', 'titre'])
})

// ── Ce que le dossier demande et que le plan ne retient pas ──────────────────

const CHAPITRES = [MOYENS, METHODE, DELAIS].map((c, i) => ({ ...c, demande: demande(c.id, c.titre, String(i + 1)) }))

test('une demande laissée de côté : la partie retirée qui y répond, avec sa source', () => {
  const source: SourcePlan = { ...DU_CADRE, page: 2 }
  const plan = basculerRetrait([{ ...ORGANIGRAMME, attendues: [demande('att_00000000a1', 'Équipe dédiée', '1.1', source)] }, ...PLAN.slice(1)], ORGANIGRAMME.cle)
  assert.deepEqual(demandesEcartees(plan, CHAPITRES), [{ cle: ORGANIGRAMME.cle, titre: 'Équipe dédiée', source }])
  assert.deepEqual(demandesEcartees(PLAN, CHAPITRES), [])
  for (const { cle } of [SECURITE, METHODOLOGIE]) {
    assert.deepEqual(demandesEcartees(basculerRetrait(PLAN, cle), CHAPITRES), [], 'une partie que personne ne demande se retire sans remarque')
  }
})

test('combien de parties le dossier demande : en retirer une écarterait une demande', () => {
  assert.equal(partiesDemandees(PLAN, CHAPITRES), 1)                                                   // la seule de son chapitre
  assert.equal(partiesDemandees(basculerRetrait(PLAN, SECURITE.cle), CHAPITRES), 2)                    // Méthodologie devient seule
  assert.equal(partiesDemandees(PLAN.map((q) => ({ ...q, attendues: [demande(`att_${q.cle}`, q.titre)] })), CHAPITRES), 5)
  assert.equal(partiesDemandees(PLAN, CHAPITRES.map((c) => ({ ...c, demande: null }))), 0)
})

test('un chapitre de l’acheteur vidé est dit une fois, sous son titre ; un chapitre ajouté ne l’est pas', () => {
  const vide = basculerRetrait(basculerRetrait(PLAN, METHODOLOGIE.cle), SECURITE.cle)
  assert.deepEqual(demandesEcartees(vide, CHAPITRES), [{ cle: METHODOLOGIE.cle, titre: METHODE.titre, source: DU_CADRE }])
  // sa propre demande suffit : le chapitre ne la répète pas
  const demandee = vide.map((q) => (q.cle === SECURITE.cle ? { ...q, attendues: [demande('att_00000000b1', 'Sécurité', '2.1')] } : q))
  assert.deepEqual(demandesEcartees(demandee, CHAPITRES).map((d) => d.cle), [SECURITE.cle])
  const ajoute = ajouter(PLAN, NOUVEAU_CHAPITRE, 'Nos engagements').map((q) => (q.chapitre?.id === 'chap_1' ? { ...q, retiree: true } : q))
  assert.deepEqual(demandesEcartees(ajoute, [...CHAPITRES, { id: 'chap_1', titre: 'Nos engagements', demande: null }]), [])
})

// ── La bande de résumé ───────────────────────────────────────────────────────

const ACHETEUR = { origine: 'dossier' as const, source: DU_CADRE, chapitres: 3, suivi: true }

test('la case « Parties » dit d’où vient l’ordre, avec sa source', () => {
  const vus: unknown[] = []
  const carte = carteParties(PLAN, ACHETEUR, 0, (s) => vus.push(s))
  assert.equal(carte.valeur, '5')
  assert.equal(carte.detail, '3 chapitres, ceux de l’acheteur')
  assert.equal(carte.etat, undefined)
  assert.equal(carte.source?.libelle, 'Cadre de mémoire.pdf · page 1')
  carte.source?.onVoir?.()
  assert.deepEqual(vus, [DU_CADRE])

  assert.equal(carteParties(ajouter(PLAN, NOUVEAU_CHAPITRE, 'Nos engagements'), ACHETEUR, 0).detail, '4 chapitres, dont 3 de l’acheteur')
  assert.equal(carteParties(PLAN, ACHETEUR, 1).etat, 'a-verifier')
  const reste = carteParties(PLAN.map((q) => ({ ...q, retiree: q.chapitre?.id !== MOYENS.id })), ACHETEUR, 2)
  assert.deepEqual([reste.valeur, reste.detail], ['2', '1 chapitre, celui de l’acheteur'])
  for (const acheteur of [{ ...ACHETEUR, suivi: false }, null]) {
    const seule = carteParties(PLAN, acheteur, 0)
    assert.equal(seule.detail, '3 chapitres')
    assert.equal(seule.source, undefined)
  }
})

test('avant la rédaction, la case « Plan » dit ce que le mémoire suivra', () => {
  const vue = { resume: { parties: 1 }, valide: false, chapitres: CHAPITRES, plan_acheteur: ACHETEUR } as unknown as VuePlan
  const case_ = (plus: Partial<VuePlan>) => cartesPreparation({ ...vue, ...plus }, 60)[0]
  assert.equal(case_({}).valeur, '1 partie')
  assert.equal(case_({}).etat, 'a-verifier')
  assert.match(case_({}).detail ?? '', /la rédaction suivra quand même ses chapitres/)
  assert.equal(case_({ valide: true }).etat, 'pret')
  const horsPlan = case_({ valide: true, chapitres: [], plan_acheteur: { ...ACHETEUR, suivi: false } })
  assert.equal(horsPlan.etat, 'a-verifier')
  assert.match(horsPlan.detail ?? '', /ne suit pas celui que l’acheteur demande/)
})

// ── L'écran ──────────────────────────────────────────────────────────────────

const PROJET = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 5, completed_steps: {}, selected_lot: 'lot2' } as unknown as Project
const vuePlan = (plus: Partial<VuePlan> = {}): VuePlan => ({
  parties: PLAN, chapitres: CHAPITRES, plan_acheteur: ACHETEUR, a_couvrir: [],
  resume: { parties: 5, retirees: 0, sous_criteres_total: 0, sous_criteres_servis: 0, limite_pages: null, fiches_remplies: 0 },
  limite_pages: null, limite_dossier: null, longueur: null, enregistre: false, valide: false, valide_le: null, version: 0, ...plus,
})
const texte = (html: string) => html.replace(/<span aria-hidden="true" class="[^"]*invisible[^"]*">.*?<\/span>/g, '').replace(/<[^>]+>/g, ' ').replace(/&nbsp;|\u00a0/g, ' ').replace(/\s+/g, ' ')
const ouvrir = (plus: Partial<VuePlan> = {}) => ecran(<StepPlan project={PROJET} />, [[['plan-memoire', 'ao', 'lot2'], vuePlan(plus)]], '/projects/ao/plan')

test('l’écran du plan de l’acheteur : ses chapitres, ses numéros, ses demandes et leur source', () => {
  const html = ouvrir()
  const lu = texte(html)
  // un titre de niveau 2 par chapitre, dans l'ordre, avec le numéro que le mémoire portera
  assert.deepEqual([...html.matchAll(/<h2[^>]*class="sr-only"[^>]*>(.*?)<\/h2>/g)].map((m) => texte(m[1]).trim()).slice(0, 3),
    ['Chapitre 1 : Moyens humains et matériels', 'Chapitre 2 : Méthodologie d’exécution', 'Chapitre 3 : Délais et qualité'])
  assert.deepEqual([...html.matchAll(/<textarea[^>]*aria-label="([^"]+)"[^>]*>([^<]*)/g)].map((m) => `${m[1]} = ${m[2]}`), [
    'Titre du chapitre 1 = Moyens humains et matériels', 'Titre de la partie 1.1 = Équipe dédiée', 'Titre de la partie 1.2 = Matériel mis à disposition',
    'Titre du chapitre 2 = Méthodologie d’exécution', 'Titre de la partie qui ouvre le chapitre 2 = ', 'Titre de la partie 2.1 = Sécurité du chantier',
    'Titre du chapitre 3 = Délais et qualité', 'Titre de la partie 3.1 = Délais'])
  assert.equal(lu.match(/Ces chapitres sont ceux que l’acheteur demande, dans son ordre\./g)?.length, 1)
  assert.deepEqual(lu.match(/\d+ parties?\b/g), ['2 parties', '2 parties'], 'une partie seule ne se compte pas')
  // la partie qui ouvre un chapitre ne redit pas son titre
  assert.equal(html.match(/placeholder="Texte du chapitre"/g)?.length, 1)
  assert.match(lu, /Il vient juste sous son titre\./)
  // la pièce qui donne le plan est nommée une fois, en tête ; chaque chapitre mène à son passage
  assert.equal(lu.match(/Source : Cadre de mémoire\.pdf · page 1/g)?.length, 1)
  assert.equal(lu.match(/Demandé par l’acheteur Voir dans le dossier/g)?.length, 3)
  assert.match(lu, /Prendre le plan habituel/)
  assert.doesNotMatch(lu, /Partie A|Partie habituelle|Suivre le plan de l’acheteur|Ce que l’acheteur demande/)
  assert.doesNotMatch(lu, /manquant|incomplet|absent|!/i)
})

test('un plan qui ne suit pas celui de l’acheteur : l’écran le dit, et offre de le suivre', () => {
  const habituel = [p('partie_a.organigramme', 'Organigramme', null), p('partie_c.methodologie', 'Méthodologie', null)]
  const lu = texte(ouvrir({ parties: habituel, chapitres: [], plan_acheteur: { ...ACHETEUR, suivi: false }, valide: true }))
  assert.match(lu, /L’acheteur donne le plan du mémoire, en 3 chapitres \(Cadre de mémoire\.pdf · page 1\)\. Le vôtre ne le suit pas : l’offre peut perdre des points, ou être écartée\./)
  assert.match(lu, /Suivre le plan de l’acheteur/)
  assert.doesNotMatch(lu, /Le plan est validé|Prendre le plan habituel|Un autre plan/)
  assert.match(lu, /Partie A — Présentation générale · 1 partie/)
  // sans plan de l'acheteur, rien n'en parle
  const seul = texte(ouvrir({ parties: habituel, chapitres: [], plan_acheteur: null }))
  assert.doesNotMatch(seul, /acheteur|Un autre plan/)
})

// ── Sans plan demandé : un chapitre par critère que le règlement note ────────

const DU_REGLEMENT: SourcePlan = { type: 'critere', document: 'RC.pdf', page: null, extrait: 'Moyens humains et matériels (20 points)' }
const DES_CRITERES = { origine: 'criteres' as const, source: DU_REGLEMENT, chapitres: 3, suivi: true }
const NOTES = CHAPITRES.map((c, i) => ({ ...c, demande: { ...demande(c.id, c.titre, '', DU_REGLEMENT), poids: [20, 12.5, null][i] } }))

test('l’écran des critères notés : ce que chacun pèse, où le règlement le dit, sans parler d’un plan demandé', () => {
  const servi = (id: string, nom: string) => ({ id, critere: 'Valeur technique', nom, poids: 20 })
  const parties = PLAN.map((q) => (q.chapitre?.id === MOYENS.id ? { ...q, sous_criteres: [servi(MOYENS.id, MOYENS.titre), servi(DELAIS.id, 'Respect des délais')] } : q))
  const lu = texte(ouvrir({ parties, chapitres: NOTES, plan_acheteur: DES_CRITERES }))
  assert.match(lu, /Ces chapitres sont les critères que note le règlement de la consultation \( RC \), hors prix, dans son ordre\. Le plan y range les parties qui y répondent/)
  assert.match(lu, /3 chapitres, un par critère noté Source : RC\.pdf/)
  assert.deepEqual(lu.match(/(Pèse [\d,]+ % de la note|Noté par le règlement) Voir dans le dossier/g),
    ['Pèse 20 % de la note Voir dans le dossier', 'Pèse 12,5 % de la note Voir dans le dossier', 'Noté par le règlement Voir dans le dossier'])
  // le critère du chapitre se lit sous son titre ; la partie ne dit que les autres qu'elle sert
  assert.equal(lu.match(/Moyens humains et matériels · 20 %/g), null)
  assert.equal(lu.match(/Respect des délais · 20 %/g)?.length, 2)
  assert.match(lu, /Un autre plan Aucun plan imposé n’a été relevé dans le dossier\. .* Prendre le plan habituel/)
  assert.doesNotMatch(lu, /acheteur|écartée/)
})

test('un plan habituel devant des critères détaillés : rien n’alarme, l’autre plan est proposé en bas', () => {
  const habituel = [p('partie_a.organigramme', 'Organigramme', null), p('partie_c.methodologie', 'Méthodologie', null)]
  const plus = { parties: habituel, chapitres: [], plan_acheteur: { ...DES_CRITERES, suivi: false }, valide: true }
  const lu = texte(ouvrir(plus))
  assert.match(lu, /Un autre plan Le règlement note 3 critères en détail\. Avec un chapitre pour chacun, celui qui note trouve chaque réponse à sa place\. Prendre un chapitre par critère/)
  assert.match(lu, /Le plan est validé/)
  assert.doesNotMatch(lu, /acheteur|perdre des points|Prendre le plan habituel/)
  const case_ = cartesPreparation(vuePlan(plus), 60)[0]
  assert.equal(case_.etat, 'pret')
  assert.match(case_.detail ?? '', /Plan validé/)
})

test('un critère dont toutes les parties sont retirées se lit dans « À couvrir », pas deux fois', () => {
  const vide = basculerRetrait(PLAN, DELAI.cle)
  assert.deepEqual(demandesEcartees(vide, NOTES), [])
  assert.deepEqual(demandesEcartees(vide, CHAPITRES).map((d) => d.cle), [DELAI.cle])
  const avec = carteParties([...PLAN, p('partie_c.ajout_1', 'Nos engagements', { id: 'chap_1', titre: 'Nos engagements' })], DES_CRITERES, 0)
  assert.equal(avec.detail, '4 chapitres, dont 3 critères notés')
})

test('la question avant de changer de plan dit d’où vient l’autre', () => {
  const propositions = (vers: 'acheteur' | 'habituel', plan: Omit<typeof DES_CRITERES, 'origine'> & { origine: 'dossier' | 'criteres' }) => {
    const props = { vers, plan, enCours: false, erreur: false, onFermer: () => {}, onConfirmer: () => {} }
    const { titre, description, libelleConfirmer } = ConfirmerPlan(props).props as Record<string, string>
    return [titre, description, libelleConfirmer].map((t) => t.replace(/\u00a0/g, ' '))
  }
  const demande_ = { ...DES_CRITERES, origine: 'dossier' as const }
  assert.deepEqual(propositions('habituel', DES_CRITERES), ['Prendre le plan habituel ?',
    'Le mémoire sera rangé en parties A, B et C, et non en 3 chapitres, un par critère que le règlement note.', 'Prendre le plan habituel'])
  assert.deepEqual(propositions('acheteur', DES_CRITERES), ['Prendre un chapitre par critère ?',
    'Votre mémoire sera rangé en 3 chapitres, un par critère que le règlement note, dans son ordre.', 'Prendre un chapitre par critère'])
  assert.match(propositions('habituel', demande_)[1], /dans les 3 chapitres que le dossier donne : l’offre peut perdre des points, ou être écartée\.$/)
  assert.deepEqual(propositions('acheteur', demande_), ['Suivre le plan de l’acheteur ?',
    'Votre mémoire sera rangé dans ses 3 chapitres, sous ses titres et dans son ordre.', 'Suivre le plan de l’acheteur'])
  for (const [suivi, vers] of [[true, 'habituel'], [false, 'acheteur']] as const) {
    const pris: string[] = []
    const bouton = (AutrePlan({ plan: { ...DES_CRITERES, suivi }, onPrendre: (m) => pris.push(m) }).props.children as JSX.Element).props.children as JSX.Element
    bouton.props.onClick()
    assert.deepEqual(pris, [vers])
  }
})

test('la longueur du mémoire : ce que le dossier dit, sa source, et le nombre que l’entreprise lui préfère', () => {
  const dossier = { pages: 20, conseil: false, precision: 'hors page de garde', source: { type: 'champ' as const, document: 'RC.pdf', page: 7 } }
  const section = (plus: Partial<VuePlan>) => {
    const html = ouvrir(plus)
    const bloc = html.slice(html.indexOf('data-longueur')).split('</section>')[0]
    const champ = /<input[^>]*>/.exec(bloc)?.[0] ?? ''
    assert.match(champ, /placeholder="Libre"/)
    return [texte(`<${bloc}`).trim(), /value="([^"]*)"/.exec(champ)?.[1], (texte(html).match(/20 pages/g) ?? []).length]
  }
  assert.deepEqual(section({}), ['Aucune limite de pages relevée dans le dossier. Vous pouvez en fixer une : la rédaction la suivra. Pages au plus', '', 0])
  // dite une fois sur l'écran, avec sa source
  assert.deepEqual(section({ limite_dossier: dossier }),
    ['Le dossier limite le mémoire à 20 pages, hors page de garde. Source : RC.pdf · page 7 Voir dans le dossier Ne pas en tenir compte Pages au plus', '20', 1])
  const SOURCE = 'Source : RC.pdf · page 7 Voir dans le dossier Reprendre celle du dossier Pages au plus'
  const RISQUE = 'Un mémoire trop long peut perdre des points, ou faire écarter l’offre.'
  const choisie = (pages: number) => section({ limite_dossier: dossier, longueur: { pages, dossier: 20 } }).slice(0, 2)
  assert.deepEqual(choisie(12), [`Vous demandez 12 pages au plus ; le dossier en admet 20, hors page de garde. ${SOURCE}`, '12'])
  assert.deepEqual(choisie(30), [`Vous demandez 30 pages au plus ; le dossier en admet 20, hors page de garde. ${RISQUE} ${SOURCE}`, '30'])
  assert.deepEqual(choisie(0), [`Vous ne retenez pas la limite du dossier : 20 pages, hors page de garde. ${RISQUE} ${SOURCE}`, ''])
  // cinq parties gardées n'y tiendraient pas
  const TROP = '5 parties pour 1 page : moins de 100 mots chacune. Retirez celles qui comptent le moins.'
  assert.deepEqual(choisie(1), [`Vous demandez 1 page au plus ; le dossier en admet 20, hors page de garde. ${TROP} ${SOURCE}`, '1'])
  assert.match(section({ limite_dossier: { ...dossier, pages: 1 } })[0] ?? '', /^Le dossier limite le mémoire à 1 page, hors page de garde\. 5 parties pour 1 page/)
  // l'acheteur en demande déjà trop pour ces pages : rien à retirer, donc rien d'ambre
  const attendu = PLAN.map((q) => (q.cle === SECURITE.cle ? q : { ...q, attendues: [demande(`att_${q.cle}`, q.titre)] }))
  const exigeant = { limite_dossier: { ...dossier, pages: 1 }, parties: attendu }
  assert.match(section(exigeant)[0] ?? '', /5 parties pour 1 page : moins de 100 mots chacune\. L’acheteur en demande 4 : Synorix ira à l’essentiel/)
  assert.doesNotMatch(ouvrir(exigeant), /data-etat="a-verifier"/)
  // celles que l'entreprise a retirées ne comptent pas
  const retirees = [...PLAN.map((q) => ({ ...q, retiree: q.cle === DELAI.cle })), p('partie_a.historique', 'Historique', MOYENS, { retiree: true })]
  assert.match(section({ limite_dossier: { ...dossier, pages: 1 }, parties: retirees })[0] ?? '', / 4 parties pour 1 page/)
})

test('ce que le plan laisse de côté se remet d’un geste, hors des parties habituelles', () => {
  const parties = [...PLAN.map((q) => (q.cle === DELAI.cle ? { ...q, retiree: true } : q)), p('partie_a.historique', 'Historique', MOYENS, { retiree: true })]
  const html = ouvrir({ parties, plan_acheteur: { ...ACHETEUR, suivi: false } })
  assert.deepEqual([...html.matchAll(/data-ecartee="([^"]+)"/g)].map((m) => m[1]), [DELAI.cle])
  assert.match(texte(html), /Ce que l’acheteur demande Le dossier demande ces parties et votre plan ne les retient pas\. Délais et qualité À couvrir/)
  assert.match(html, /aria-label="Remettre dans le plan\u00a0: Délais et qualité"/)
  assert.deepEqual([...html.matchAll(/data-partie="([^"]+)" data-habituelle/g)].map((m) => m[1]), ['partie_a.historique'])
  assert.match(texte(html), /Historique · dans «\s*Moyens humains et matériels\s*»/)
})

test('un chapitre ajouté le dit ; une rubrique que le dossier n’a plus se tait', () => {
  const parties = ajouter(PLAN, NOUVEAU_CHAPITRE, 'Nos engagements')
  const chapitres = [CHAPITRES[0], { ...CHAPITRES[1], demande: null }, CHAPITRES[2], { id: 'chap_1', titre: 'Nos engagements', demande: null }]
  const lu = texte(ouvrir({ parties, chapitres }))
  assert.equal(lu.match(/Chapitre ajouté par vous\./g)?.length, 1)
  assert.match(lu, /Chapitre 4 : Nos engagements/)
  assert.equal(lu.match(/Demandé par l’acheteur/g)?.length, 2)
})

test('un règlement qui pénalise un mémoire écrit autrement : sa phrase se lit avec le plan, même quand le plan montré n’est plus le sien', () => {
  const sanction = 'Le non-respect de cette trame coûte 2 points.'
  const lu = (plus: object) => texte(ouvrir({ parties: PLAN, chapitres: NOTES, plan_acheteur: { ...DES_CRITERES, ...plus } }))
  assert.match(lu({ sanction }), /celles que le dossier demande\. Le règlement y tient\s: «\sLe non-respect de cette trame coûte 2 points\.\s»/)
  assert.match(lu({ sanction, suivi: false }), /Le règlement y tient/)
  assert.doesNotMatch(lu({ sanction: null }), /y tient/)
})

test('une sous-partie demandée le dit ; la demande de son chapitre ne s’y répète pas, une autre pièce y est nommée', () => {
  const lu = (id: string, source = DU_CADRE) => texte(ouvrir({
    parties: PLAN.map((q) => (q.cle === ORGANIGRAMME.cle ? { ...q, attendues: [demande(id, 'Équipe', '1.1', source)] } : q)) }))
  assert.equal(lu('att_00000000a1').match(/Demandé par l’acheteur/g)?.length, 4)
  assert.equal(lu(MOYENS.id).match(/Demandé par l’acheteur/g)?.length, 3)
  const duCctp = lu('att_00000000a1', { type: 'champ', document: 'CCTP lot 2.pdf', page: 4 })
  assert.match(duCctp, /Demandé par le cahier des clauses techniques \(CCTP\) Source : CCTP lot 2\.pdf · page 4 Voir dans le dossier/)
  // un plan qui ne suit pas celui de l'acheteur ne le nomme pas en tête : chaque demande dit sa source
  const horsPlan = texte(ouvrir({ plan_acheteur: { ...ACHETEUR, suivi: false } }))
  assert.equal(horsPlan.match(/Demandé par le cadre de mémoire de l’acheteur Source : Cadre de mémoire\.pdf · page 1/g)?.length, 3)
  assert.doesNotMatch(horsPlan, /Ces chapitres sont ceux que l’acheteur demande/)
})

test('qui demande : le cadre de l’acheteur, quel que soit le nom de la pièce', () => {
  assert.equal(demandePar({ type: 'cadre', document: 'RC annexe 2.docx' }), 'Demandé par le cadre de mémoire de l’acheteur')
  assert.equal(demandePar({ type: 'exigence', document: 'RC.pdf' }), 'Demandé par le règlement de la consultation')
})

test('une partie nouvelle va dans un chapitre du plan, pas dans celui que des parties habituelles ouvriraient', () => {
  const conduite = { id: 'chap_1', titre: 'Conduite du chantier' }
  const avec = [...PLAN, p('partie_b.organigramme', 'Organigramme', conduite, { retiree: true })]
  assert.deepEqual(groupesOuAjouter(avec).map((g) => g.id), parGroupe(PLAN).map((g) => g.id))
  assert.deepEqual(groupesOuAjouter(basculerRetrait(avec, 'partie_b.organigramme')).map((g) => g.id).pop(), 'chap_1')
  assert.deepEqual(groupesOuAjouter(avec.slice(-1)).map((g) => g.id), ['chap_1'], 'jamais une liste vide')
  assert.equal(ajouter(avec, 'chapitre inconnu', 'Autre').find((q) => q.titre === 'Autre')?.chapitre?.id, DELAIS.id)
})

test('ajouter une partie : le formulaire dit où elle peut aller, et quand le plan est complet', () => {
  const ou = [{ valeur: 'att_1', libelle: '1. Moyens' }, { valeur: 'att_2', libelle: '2. Méthode' }, { valeur: NOUVEAU_CHAPITRE, libelle: 'Un nouveau chapitre, à la fin' }]
  const rendre = (chapitres: boolean, complet = false) => texte(renderToStaticMarkup(<AjouterPartie ou={ou} chapitres={chapitres} complet={complet} onAjouter={() => {}} />))
  assert.match(rendre(true), /dans un chapitre du plan ou dans un nouveau\. .*Dans le chapitre/)
  assert.match(rendre(false), /rattachée à la partie A, B ou C\. .*Rattachée à la/)
  assert.match(rendre(true, true), /Le plan compte 60 parties, le plus qu’il peut porter : retirez-en une/)
})

test('avant de changer de plan : ce que l’offre risque, et ce qui est gardé', () => {
  const code = sansCommentaires(lire('src/components/plan/ChangerDePlan.tsx'))
  assert.match(code, /Vos fiches et les parties que vous avez ajoutées sont gardées\./)
  assert.match(code, /l’offre peut perdre des points, ou être écartée/)
  assert.ok(ConfirmerPlan)
  // le plan en attente part d'abord, puis le serveur propose l'autre et l'enregistre, pour le lot de l'écran
  const ecranPlan = sansCommentaires(lire('src/routes/project/StepPlan.tsx'))
  assert.match(ecranPlan, /if \(enAttente\) await api\.put\([^\n]*\n[^\n]*api\.get<VuePlan>\([^\n]*\{ params: \{ \.\.\.params, modele \} \}[^\n]*\n[^\n]*api\.put<VuePlan>\([^\n]*corpsPlan\(propose\.parties\), \{ params \}/)
})

test('les parties habituelles disent où elles iront : leur chapitre, sinon leur lettre', () => {
  const rendre = (partie: PartiePlan) => texte(renderToStaticMarkup(<PartiesHabituelles parties={[partie]} chapitres={[]} onAjouter={() => {}} />))
  assert.match(rendre(p('partie_a.historique', 'Historique', MOYENS)), /Historique · dans «\s*Moyens humains et matériels\s*»/)
  assert.match(rendre(p('partie_a.historique', 'Historique', null)), /Historique · Partie A/)
})

test('une rubrique que l’acheteur ne veut que d’une variante : hors du plan, sans remarque, avec ses mots', () => {
  const condition = 'À remplir uniquement si une offre variante est proposée'
  const demande = { id: 'att_9', libelle: 'Présentation d’une offre variante', numero: 'F', source: DU_CADRE, condition }
  const chapitres = [...CHAPITRES, { id: 'att_9', titre: 'Présentation d’une offre variante', demande }]
  const variante = { ...p('partie_a.ajout_4', 'Présentation d’une offre variante', { id: 'att_9', titre: 'Présentation d’une offre variante' }), retiree: true, attendue: 'att_9', attendues: [demande] }
  assert.deepEqual(demandesEcartees([...PLAN, variante], chapitres), [])
  assert.deepEqual(demandesEcartees([...PLAN, { ...variante, attendues: [] }], chapitres), [], 'le chapitre seul porte la demande')
  const rendu = texte(renderToStaticMarkup(<PartiesHabituelles parties={[variante]} chapitres={chapitres} onAjouter={() => {}} />))
  assert.match(rendu, /Présentation d’une offre variante · l’acheteur écrit «\s*À remplir uniquement si une offre variante est proposée\s*»/)
})

test('un titre long passe à la ligne, il n’est jamais coupé ni défilé', () => {
  const html = renderToStaticMarkup(<ChampTitre valeur={'Moyens '.repeat(16)} onChange={() => {}} aria-label="Titre" />)
  assert.match(html, /<span aria-hidden="true" class="[^"]*whitespace-pre-wrap[^"]*invisible[^"]*">Moyens /)
  assert.match(html, /<textarea[^>]*rows="1"/)
})
