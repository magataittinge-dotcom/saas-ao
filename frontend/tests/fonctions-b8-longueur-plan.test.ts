// B8 — la longueur du mémoire, avant la rédaction : ce que Synorix a relevé dans le dossier, avec sa source (services/limite_pages.py), ou
// ce que l'entreprise lui préfère, gardé avec le plan du lot.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  PAGES_MAX, PRESENTATION_COURTE, carteLimite, choisirLongueur, depasseLeDossier, direLongueur, pagesDuChapitre, tropDeParties, type ChoixLongueur, type LimitePages, type Limites,
} from '@/lib/longueurMemoire'
import { corpsPlan } from '@/lib/planMemoire'
import { lire, sansCommentaires } from './outils/sources'

const RC = { type: 'exigence' as const, id: 'e1', document: 'RC', page: 7 }
const limite = (plus: Partial<LimitePages> = {}): LimitePages => ({ pages: 20, conseil: false, precision: '', source: RC, ...plus })
/** Ce que rend le serveur : la limite du dossier, suivie telle quelle. */
const suivie = (plus: Partial<LimitePages> = {}): Limites => ({ limite_pages: limite(plus), limite_dossier: limite(plus) })
/** L'entreprise en a fixé une autre : sans source, avec ce que l'acheteur compte ou non. */
const fixee = (pages: number, dossier: LimitePages | null = limite()): Limites =>
  ({ limite_pages: { pages, conseil: false, precision: dossier?.precision ?? '', source: null }, limite_dossier: dossier })
const lu = (s: string | undefined) => s?.replace(/\u00a0/g, ' ')

test('une limite relevée : « Limite de pages : 20 pages », sa source et « Voir dans le dossier »', () => {
  const vus: unknown[] = []
  const carte = carteLimite(suivie(), (s) => vus.push(s))
  assert.deepEqual([carte.libelle, carte.valeur, carte.detail, carte.source?.libelle], ['Limite de pages', '20 pages', undefined, 'RC · page 7'])
  carte.source?.onVoir?.()
  assert.deepEqual(vus, [RC])
})

test('ce qui ne compte pas se lit sous la limite ; une longueur conseillée ne se dit pas une limite', () => {
  assert.equal(carteLimite(suivie({ precision: 'hors page de garde et sommaire' })).detail, 'Hors page de garde et sommaire')
  const conseillee = carteLimite(suivie({ conseil: true, precision: 'annexes comprises' }))
  assert.deepEqual([conseillee.libelle, conseillee.valeur, conseillee.detail], ['Longueur conseillée', '20 pages', 'Annexes comprises'])
})

test('une limite sans pièce nommée : la limite, sans lien', () => {
  const carte = carteLimite(suivie({ pages: 1, source: { document: null, page: null } }), () => {})
  assert.deepEqual([carte.valeur, carte.source], ['1 page', undefined])
})

test('une limite fixée dans le plan se dit telle ; celle du dossier se rappelle quand elle est plus basse', () => {
  const carte = (l: Limites) => { const c = carteLimite(l, () => {}); return [c.libelle, c.valeur, lu(c.detail), c.source] }
  assert.deepEqual(carte(fixee(15)), ['Limite de pages', '15 pages', 'Fixée dans votre plan', undefined])
  assert.deepEqual(carte(fixee(15, null)), ['Limite de pages', '15 pages', 'Fixée dans votre plan', undefined])
  assert.deepEqual(carte(fixee(30, limite({ precision: 'hors page de garde' })))[2], 'Fixée dans votre plan, hors page de garde ; le dossier en admet 20')
  assert.equal(carte(fixee(30, limite({ conseil: true })))[2], 'Fixée dans votre plan ; le dossier en conseille 20')
})

test('aucune limite : l’écran dit ce que Synorix a lu, jamais ce que le règlement « ne fixe pas » ; une limite non retenue reste dite', () => {
  assert.deepEqual(carteLimite({ limite_pages: null, limite_dossier: null }),
    { libelle: 'Longueur', valeur: 'Libre', detail: 'Aucune limite de pages relevée dans le dossier.' })
  assert.equal(lu(carteLimite({ limite_pages: null, limite_dossier: limite() }).detail), 'Vous ne retenez pas la limite du dossier : 20 pages.')
  assert.equal(lu(carteLimite({ limite_pages: null, limite_dossier: limite({ conseil: true, precision: 'hors sommaire' }) }).detail),
    'Vous ne retenez pas la longueur conseillée par le dossier : 20 pages, hors sommaire.')
})

// ── La limite de certains chapitres ──

const deux = [{ id: 'a', nom: 'Moyens humains', pages: 2 }, { id: 'b', nom: 'Sécurité', pages: 1 }]

test('l’acheteur ne limite que des chapitres : combien, et de quelle longueur, jamais un total qui vaudrait pour le mémoire', () => {
  const carte = (plus: Partial<LimitePages>) => { const c = carteLimite(suivie(plus), () => {}); return [c.libelle, c.valeur, c.detail, c.source?.libelle] }
  assert.deepEqual(carte({ pages: 3, chapitres: deux }), ['Limite de pages', '2 chapitres', 'De 1 à 2 pages chacun', 'RC · page 7'])
  assert.deepEqual(carte({ pages: 2, chapitres: deux.map((c) => ({ ...c, pages: 1 })) })[2], '1 page chacun')
  assert.deepEqual(carte({ pages: 2, conseil: true, chapitres: deux.slice(0, 1) }), ['Longueur conseillée', '1 chapitre', '2 pages', 'RC · page 7'])
  const dossier = limite({ pages: 3, chapitres: deux })
  assert.equal(direLongueur(dossier, null), 'Le dossier limite 2 chapitres, de 1 à 2 pages chacun.')
  assert.equal(direLongueur({ ...dossier, conseil: true }, null), 'Le dossier conseille la longueur de 2 chapitres, de 1 à 2 pages chacun.')
  assert.equal(lu(direLongueur(dossier, { pages: 0, dossier: 3 })), 'Vous ne retenez pas la limite du dossier : 2 chapitres, de 1 à 2 pages chacun.')
})

test('chaque chapitre limité dit sa longueur sous son titre, tant que l’entreprise la suit', () => {
  const dossier = limite({ pages: 3, chapitres: deux })
  assert.deepEqual(['a', 'b', 'c'].map((id) => pagesDuChapitre(id, dossier, null)), ['2 pages au plus', '1 page au plus', null])
  assert.deepEqual(['a', 'b'].map((id) => pagesDuChapitre(id, { ...dossier, conseil: true }, null)), ['2 pages conseillées', '1 page conseillée'])
  assert.equal(pagesDuChapitre('a', dossier, { pages: 0, dossier: 3 }), null)
  assert.equal(pagesDuChapitre('a', limite(), null) ?? pagesDuChapitre('a', null, null), null)
})

// ── L'écran du plan ──────────────────────────────────────────────────────────

const choix = (pages: number, dossier: number | null = 20): ChoixLongueur => ({ pages, dossier })

test('l’écran du plan : ce que le dossier dit, ce que l’entreprise demande', () => {
  const dit = (dossier: LimitePages | null, c: ChoixLongueur | null) => lu(direLongueur(dossier, c))
  const HORS = { precision: 'hors page de garde' }
  assert.equal(dit(null, null), 'Aucune limite de pages relevée dans le dossier. Vous pouvez en fixer une : la rédaction la suivra.')
  assert.equal(dit(null, choix(15, null)), 'Vous demandez 15 pages au plus. Aucune limite de pages relevée dans le dossier.')
  assert.equal(dit(limite(HORS), null), 'Le dossier limite le mémoire à 20 pages, hors page de garde.')
  assert.equal(dit(limite({ conseil: true }), null), 'Le dossier conseille 20 pages.')
  assert.equal(dit(limite(HORS), choix(12)), 'Vous demandez 12 pages au plus ; le dossier en admet 20, hors page de garde.')
  assert.equal(dit(limite({ conseil: true }), choix(1)), 'Vous demandez 1 page au plus ; le dossier en conseille 20.')
  assert.equal(dit(limite(HORS), choix(0)), 'Vous ne retenez pas la limite du dossier : 20 pages, hors page de garde.')
})

test('des annexes que l’acheteur compte : Synorix dit qu’il ne les compte pas', () => {
  const avec = limite({ precision: 'annexes comprises' })
  const HINT = /Synorix ne compte que celles du mémoire\u00a0: gardez de la place pour vos annexes\.$/
  assert.match(direLongueur(avec, null), HINT)
  assert.match(direLongueur(avec, choix(12)), HINT)
  assert.doesNotMatch(direLongueur(avec, choix(0)), HINT)
  assert.doesNotMatch(direLongueur(limite({ precision: 'hors page de garde et annexes' }), null), HINT)
})

test('passer outre une limite du dossier se signale ; viser moins, ou dépasser un conseil, non', () => {
  assert.deepEqual([choix(21), choix(0), choix(12), choix(19), null].map((c) => depasseLeDossier(limite(), c)), [true, true, false, false, false])
  assert.deepEqual([choix(30), choix(0)].map((c) => depasseLeDossier(limite({ conseil: true }), c)), [false, false])
  assert.equal(depasseLeDossier(null, choix(200, null)), false)
})

test('trop de parties pour si peu de pages : l’écran le dit avant la rédaction, avec le remède', () => {
  assert.equal(lu(tropDeParties(25, 8)?.texte ?? ''), '25 parties pour 8 pages : moins de 100 mots chacune. Retirez celles qui comptent le moins.')
  assert.equal(tropDeParties(25, 10)?.texte.slice(0, 26), '25 parties pour 10 pages\u00a0:')
  assert.equal(tropDeParties(7, 2)?.texte.slice(0, 24), '7 parties pour 2 pages\u00a0:')
  // assez de place, pas de limite, ou une limite que l'entreprise ne retient pas
  assert.deepEqual([tropDeParties(25, 11), tropDeParties(10, 8), tropDeParties(6, 2), tropDeParties(25, undefined), tropDeParties(25, 0)],
    [null, null, null, null, null])
  // six pages au plus : ni page de garde ni sommaire, tout est au texte
  assert.deepEqual([tropDeParties(18, 6), tropDeParties(18, 7)?.aFaire], [null, true])
  assert.match(lire('../backend/services/limite_pages.py'), new RegExp(`^PRESENTATION_COURTE = ${PRESENTATION_COURTE}$`, 'm'))
})

test('l’acheteur en demande déjà trop pour ces pages : rien à retirer', () => {
  const dit = (parties: number, demandees: number) => { const t = tropDeParties(parties, 4, demandees); return t && [lu(t.texte).split('chacune. ')[1], t.aFaire] }
  assert.deepEqual(dit(13, 13), ['L’acheteur les demande toutes : Synorix ira à l’essentiel dans chacune.', false])
  assert.deepEqual(dit(14, 13), ['L’acheteur en demande 13 : Synorix ira à l’essentiel dans chacune.', false])
  // sans les autres, celles qu'il demande tiendraient
  assert.deepEqual(dit(13, 6), ['Retirez celles qui comptent le moins.', true])
  assert.equal(dit(6, 6), null)
})

test('le nombre tapé : celui du dossier, ou rien, le suit ; un autre est gardé avec ce que le dossier disait', () => {
  assert.deepEqual(choisirLongueur(15, limite()), { pages: 15, dossier: 20 })
  assert.deepEqual(choisirLongueur(15.7, null), { pages: 15, dossier: null })
  assert.deepEqual([choisirLongueur(20, limite()), choisirLongueur(null, limite()), choisirLongueur(null, null)], [null, null, null])
  assert.match(lire('../backend/services/limite_pages.py'), new RegExp(`^PAGES_MAX = ${PAGES_MAX}$`, 'm'))
})

test('le plan part avec la longueur choisie ; sans elle, le serveur garde la sienne', () => {
  assert.deepEqual(JSON.parse(JSON.stringify(corpsPlan([], choix(15)))), { parties: [], longueur: { pages: 15, dossier: 20 } })
  assert.deepEqual(JSON.parse(JSON.stringify(corpsPlan([], null))), { parties: [], longueur: null })
  assert.deepEqual(JSON.parse(JSON.stringify(corpsPlan([]))), { parties: [] })
  const ecran = sansCommentaires(lire('src/routes/project/StepPlan.tsx'))
  // l'enregistrement automatique, celui du départ, la validation, le « Réessayer » et le changement de plan
  assert.equal(ecran.match(/corpsPlan\(parties, longueur\)/g)?.length, 3)
  assert.match(ecran, /\}, \[parties, longueur, modifie\]\)/)
  // une réponse à un envoi dépassé ne reprend pas ce qui vient d'être tapé
  assert.match(ecran, /if \(envoyeesVersion === versionEnvoi\.current\) \{ setLongueur\(reponse\.longueur\); setModifie\(false\) \}/)
  // l'autre forme de plan garde la longueur du serveur
  assert.match(ecran, /setParties\(reponse\.parties\)\s*setLongueur\(reponse\.longueur\)/)
})
