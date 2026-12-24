// Un AO change sans que l'écran l'ait demandé : une analyse s'y termine, un collègue ouvre un autre lot. Ce que l'interface en avait
// lu ne reste pas (vu sur le parcours joué par GitHub, 24/12/2026 : la liste des pièces d'un dossier à moitié analysé). Données inventées.
import { afterEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { poserAO, relireApresLancement, suivreLesAO } from '@/lib/analyseEnCours'
import { api } from '@/services/api'
import { obtenirAncre } from '@/services/sources'
import type { LotSuivi, Project } from '@/types'
import { projet } from './outils/projetsFactices'
import { lire, sansCommentaires } from './outils/sources'

const pause = () => new Promise((r) => setTimeout(r, 5))
const lot = (id: string, nom: string | null, activite: LotSuivi['activite'] = null): LotSuivi => ({ id, nom, etape: 3, activite })
const GROS_OEUVRE = 'Lot 01 — Gros œuvre'
const FACADES = 'Lot 02 — Façades'

/** Le lot 1 est ouvert ; le lot 2 est aussi à nous, Synorix y fait `activite`. */
const deuxLots = (activite: LotSuivi['activite'], ouvert = 'lot1'): Partial<Project> => ({
  selected_lot: ouvert, selected_lot_name: ouvert === 'lot1' ? GROS_OEUVRE : FACADES,
  mes_lots: [lot('lot1', GROS_OEUVRE), lot('lot2', FACADES, activite)],
})

const finir: (() => void)[] = []
afterEach(() => { for (const f of finir.splice(0)) f() })

/** Un client comme celui de l'interface, qui affiche l'AO et ses pièces, et un serveur dont on change la réponse ; `dits` : ce qui s'annonce. */
async function banc(depart: Partial<Project>) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60_000, retry: false } } })
  const serveur = { ao: projet('ao1', depart), pieces: ['avant'] }
  const lectures = { pieces: 0 }
  const dits: string[] = []
  const arret = suivreLesAO(client, (message, ton = 'info') => { dits.push(`${ton} | ${message}`) })
  const lireAO = async () => ({ ...serveur.ao })
  const quitterAO = new QueryObserver(client, { queryKey: ['projects', 'ao1'], queryFn: lireAO }).subscribe(() => {})
  const quitterPieces = new QueryObserver(client, { queryKey: ['checklist', 'ao1'], queryFn: async () => { lectures.pieces += 1; return [...serveur.pieces] } }).subscribe(() => {})
  await pause()
  finir.push(() => { quitterAO(); quitterPieces(); arret(); client.clear() })
  /** Le serveur a changé, et l'écran relit l'AO (retour sur l'onglet, ou toutes les 5 s pendant une analyse). */
  const relire = async (ao: Partial<Project>, pieces = serveur.pieces) => {
    Object.assign(serveur, { ao: projet('ao1', ao), pieces })
    await client.refetchQueries({ queryKey: ['projects', 'ao1'], exact: true })
    await pause()
  }
  return { client, serveur, lectures, dits, lireAO, relire, quitterAO, perime: (cle: unknown[]) => client.getQueryState(cle)?.isInvalidated }
}

test('analyse finie : les pièces affichées se relisent une fois, le reste à sa prochaine ouverture, un autre AO n’est pas touché', async () => {
  const b = await banc({ processing_status: 'analyzing' })
  b.client.setQueryData(['compliance', 'ao1', 'lot1'], [])
  b.client.setQueryData(['checklist', 'ao2'], ['autre'])
  b.client.setQueryData(['projects'], [])
  b.client.setQueryData(['dashboard-stats'], {})
  b.client.setQueryData(['billing-quota'], {})
  await b.relire({ processing_status: 'analyzing' })
  assert.equal(b.lectures.pieces, 1, 'rien ne se relit pendant l’analyse')
  await b.relire({ processing_status: 'ready' }, ['avant', 'après'])
  assert.deepEqual(b.client.getQueryData(['checklist', 'ao1']), ['avant', 'après'])
  assert.deepEqual([['compliance', 'ao1', 'lot1'], ['projects'], ['dashboard-stats'], ['billing-quota'], ['checklist', 'ao2']].map(b.perime), [true, true, true, true, false])
  await b.relire({ processing_status: 'ready' })
  assert.equal(b.lectures.pieces, 2, 'une lecture de plus de l’AO au repos ne relance rien')
  assert.deepEqual(b.dits, [], 'l’écran du lot ouvert montre déjà la fin')
})

test('en échec : relu aussi ; un AO lu pour la première fois n’annonce rien', async () => {
  const b = await banc({ ...deuxLots('analyzing'), processing_status: 'error' })
  assert.deepEqual([b.lectures.pieces, b.dits], [1, []])
  await b.relire({ ...deuxLots('error'), processing_status: 'ready' })
  assert.equal(b.lectures.pieces, 2)
  assert.deepEqual(b.dits, [`attention | L’analyse s’est arrêtée avant la fin\u00a0: «\u00a0${FACADES}\u00a0».`])
})

test('un autre lot est analysé ou rédigé pendant qu’on travaille : sa fin se dit, où qu’on soit dans l’AO', async () => {
  const b = await banc(deuxLots('generating'))
  await b.relire(deuxLots(null))
  assert.deepEqual(b.dits, [`succes | Le mémoire est rédigé\u00a0: «\u00a0${FACADES}\u00a0».`])
})

test('un collègue ouvre un autre lot : ce qui a été lu du précédent s’oublie, et on le dit ; l’AO et la liste des lots restent', async () => {
  const b = await banc(deuxLots(null))
  for (const cle of [['memoire', 'ao1', 'lot1'], ['projects', 'ao1', 'lots'], ['project-documents', 'ao1'], ['memoire', 'ao2', 'lot1']]) b.client.setQueryData(cle, 'lu')
  await b.relire(deuxLots(null, 'lot2'), ['pièce du lot 2'])
  assert.deepEqual(b.client.getQueryData(['checklist', 'ao1']), ['pièce du lot 2'])
  assert.deepEqual([['memoire', 'ao1', 'lot1'], ['projects', 'ao1', 'lots'], ['project-documents', 'ao1'], ['memoire', 'ao2', 'lot1']].map((c) => b.client.getQueryData(c)),
    [undefined, 'lu', 'lu', 'lu'])
  assert.deepEqual(b.dits, [`info | Un autre lot est maintenant ouvert\u00a0: «\u00a0${FACADES}\u00a0».`])
  await b.relire({ mes_lots: deuxLots(null).mes_lots })
  assert.equal(b.dits[1], 'info | Un autre lot est maintenant ouvert\u00a0: «\u00a0Tout le dossier\u00a0».')
})

test('ouvert d’ici, ou sur un AO qu’on ne regarde pas : rien ne s’annonce, et le lot précédent s’oublie quand même', async () => {
  const b = await banc(deuxLots(null))
  poserAO(b.client, projet('ao1', deuxLots(null, 'lot2')))
  await pause()
  assert.deepEqual([b.lectures.pieces, b.dits], [2, []])
  b.quitterAO()
  b.serveur.ao = projet('ao1', deuxLots(null, 'lot1'))
  await b.client.fetchQuery({ queryKey: ['projects', 'ao1'], queryFn: b.lireAO, staleTime: 0 })     // préchargé au survol d'un lien
  await pause()
  assert.deepEqual([b.lectures.pieces, b.dits], [3, []])
})

test('analyse lancée : l’AO est relu avant l’écran suivant, une lecture partie avant le lancement ne l’efface pas', async () => {
  const b = await banc(deuxLots(null))
  const adaptateur = api.defaults.adapter
  finir.push(() => { api.defaults.adapter = adaptateur })
  let sources = 0
  api.defaults.adapter = async (config) => {
    if (config.url === '/sources/e1') sources += 1
    else if (config.url !== '/projects/ao1') throw new Error('panne')
    return { data: b.serveur.ao, status: 200, statusText: '', headers: {}, config }
  }
  let repondre = () => {}
  const lente = b.client.fetchQuery({ queryKey: ['projects', 'ao1'], staleTime: 0, queryFn: () => new Promise((r) => { const avant = b.serveur.ao; repondre = () => r(avant) }) }).catch(() => {})
  b.serveur.ao = projet('ao1', { ...deuxLots('analyzing', 'lot2'), processing_status: 'analyzing' })
  await relireApresLancement(b.client, 'ao1')
  const ouvert = () => { const { selected_lot, processing_status } = b.client.getQueryData<Project>(['projects', 'ao1'])!; return [selected_lot, processing_status] }
  assert.deepEqual(ouvert(), ['lot2', 'analyzing'])
  repondre()
  await lente
  await pause()
  assert.deepEqual([ouvert(), b.dits], [['lot2', 'analyzing'], []])
  // Courte, l'analyse est déjà finie à cette relecture : personne ne l'a vue en cours, et l'écran suivant ne montre rien d'avant elle.
  b.serveur.ao = projet('ao1', { ...deuxLots(null, 'lot2'), processing_status: 'ready' })
  b.client.setQueryData(['projects', 'ao1'], b.serveur.ao)
  const lus = [['compliance', 'ao1', 'lot2'], ['projects'], ['billing-quota'], ['compliance', 'ao2', 'lot1']]
  for (const cle of lus) b.client.setQueryData(cle, [])
  await obtenirAncre('e1')
  await obtenirAncre('e1')
  b.serveur.pieces = ['après']
  await relireApresLancement(b.client, 'ao1')
  assert.deepEqual(lus.map(b.perime), [true, true, true, false])
  await pause()
  assert.deepEqual(b.client.getQueryData(['checklist', 'ao1']), ['après'], 'relancée depuis l’écran qui la montre, la liste s’y relit')
  const lues = b.lectures.pieces
  b.serveur.ao = projet('ao1', { ...deuxLots('analyzing', 'lot2'), processing_status: 'analyzing' })
  await relireApresLancement(b.client, 'ao1')
  await pause()
  assert.equal(b.lectures.pieces, lues, 'encore en cours : rien ne se relit pendant qu’elle écrit, tout à sa fin')
  await obtenirAncre('e1')
  assert.equal(sources, 2, 'une exigence garde son identifiant ; sa pièce et sa page ont pu changer')
  // L'AO ne se relit pas (réseau) : l'analyse est lancée quand même, l'écran suivant s'ouvre et le relira.
  b.client.setQueryData(['projects', 'ao2'], projet('ao2'))
  await relireApresLancement(b.client, 'ao2')
  assert.equal(b.perime(['projects', 'ao2']), true)
})

test('les deux règles sont posées : au démarrage, et au lancement avant d’ouvrir l’analyse', () => {
  assert.match(sansCommentaires(lire('src/main.tsx')), /^suivreLesAO\(queryClient, annoncer\)$/m)
  assert.match(sansCommentaires(lire('src/hooks/useLancerLecture.ts')), /await relireApresLancement\(queryClient, project\.id\)\s+navigate\(/)
})
