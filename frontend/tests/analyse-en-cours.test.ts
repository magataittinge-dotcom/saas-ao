// L'écran ne garde pas ce qu'il a lu d'un dossier à moitié analysé (vu sur le parcours joué par GitHub, 24/12/2026).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { marquerEnAnalyse, relireApresAnalyse } from '@/lib/analyseEnCours'
import { lire, sansCommentaires } from './outils/sources'

const pause = () => new Promise((r) => setTimeout(r, 5))

/** Un client comme celui de l'interface, et un serveur dont on règle l'état ; `lectures` compte les appels. */
function banc() {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60_000, retry: false } } })
  const serveur = { statut: 'ready', pieces: ['avant'] }
  const lectures = { ao: 0, pieces: 0 }
  const ao = (id = 'ao1') => new QueryObserver(client, { queryKey: ['projects', id], queryFn: async () => { lectures.ao += 1; return { id, processing_status: serveur.statut } } })
  const pieces = (id = 'ao1') => new QueryObserver(client, { queryKey: ['checklist', id], queryFn: async () => { lectures.pieces += 1; return [...serveur.pieces] } })
  const vues = (cle: unknown[]) => client.getQueryState(cle)?.isInvalidated
  return { client, serveur, lectures, ao, pieces, vues }
}

test('lancée : l’AO est « en analyse » tout de suite, et la réponse partie avant le lancement ne l’efface pas', async () => {
  const b = banc()
  const arret = relireApresAnalyse(b.client)
  const repondre: (() => void)[] = []
  const lente = new QueryObserver(b.client, { queryKey: ['projects', 'ao1'], queryFn: () => new Promise((r) => { const statut = b.serveur.statut; repondre.push(() => r({ id: 'ao1', processing_status: statut })) }) })
  const quitter = lente.subscribe(() => {})
  repondre.shift()!()
  await pause()
  void b.client.invalidateQueries({ queryKey: ['projects', 'ao1'] })   // relecture partie AVANT le lancement : « au repos »
  await pause()
  b.serveur.statut = 'analyzing'
  marquerEnAnalyse(b.client, 'ao1')
  assert.equal(b.client.getQueryData<{ processing_status: string }>(['projects', 'ao1'])!.processing_status, 'analyzing')
  repondre.forEach((r) => r())
  await pause()
  assert.equal(b.client.getQueryData<{ processing_status: string }>(['projects', 'ao1'])!.processing_status, 'analyzing')
  quitter(); arret(); b.client.clear()
})

test('finie : les pièces affichées sont relues, le reste le sera à la prochaine ouverture, un autre AO n’est pas touché', async () => {
  const b = banc()
  const arret = relireApresAnalyse(b.client)
  const quitter = [b.ao().subscribe(() => {}), b.pieces().subscribe(() => {})]
  await pause()
  b.client.setQueryData(['compliance', 'ao1', 'lot1'], [])
  b.client.setQueryData(['checklist', 'ao2'], ['autre'])
  b.client.setQueryData(['projects'], [])
  b.serveur.statut = 'analyzing'
  marquerEnAnalyse(b.client, 'ao1')
  await pause()
  assert.equal(b.lectures.pieces, 1, 'rien n’est relu pendant l’analyse')
  Object.assign(b.serveur, { statut: 'ready', pieces: ['avant', 'après'] })
  await b.client.invalidateQueries({ queryKey: ['projects', 'ao1'] })
  await pause()
  assert.deepEqual(b.client.getQueryData(['checklist', 'ao1']), ['avant', 'après'])
  assert.equal(b.lectures.pieces, 2, 'relues une fois, pas deux')
  assert.deepEqual([['compliance', 'ao1', 'lot1'], ['projects'], ['checklist', 'ao2']].map(b.vues), [true, true, false])
  // Une relecture de plus de l'AO au repos ne relance rien.
  await b.client.invalidateQueries({ queryKey: ['projects', 'ao1'] })
  await pause()
  assert.equal(b.lectures.pieces, 2)
  quitter.forEach((q) => q()); arret(); b.client.clear()
})

test('en échec : relu aussi ; un AO jamais ouvert n’est pas inventé', async () => {
  const b = banc()
  const arret = relireApresAnalyse(b.client)
  marquerEnAnalyse(b.client, 'inconnu')
  assert.equal(b.client.getQueryData(['projects', 'inconnu']), undefined)
  b.serveur.statut = 'analyzing'
  const quitter = [b.ao().subscribe(() => {}), b.pieces().subscribe(() => {})]
  await pause()
  b.serveur.statut = 'error'
  await b.client.invalidateQueries({ queryKey: ['projects', 'ao1'] })
  await pause()
  assert.equal(b.lectures.pieces, 2)
  quitter.forEach((q) => q()); arret(); b.client.clear()
})

test('les deux règles sont posées : au démarrage, et au lancement avant d’ouvrir l’analyse', () => {
  assert.match(sansCommentaires(lire('src/main.tsx')), /^relireApresAnalyse\(queryClient\)$/m)
  assert.match(sansCommentaires(lire('src/hooks/useLancerLecture.ts')), /marquerEnAnalyse\(queryClient, project\.id\)\s+navigate\(/)
})
