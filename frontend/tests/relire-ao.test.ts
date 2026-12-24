// Un dossier d'AO a changé (pièce déposée, retirée, autre lot ouvert) : quels écrans relisent quoi. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { oublierLeLot, relireAO, relireCoffre } from '@/lib/relireAO'
import { api } from '@/services/api'
import { obtenirAncre, obtenirApercu } from '@/services/sources'
import { fichiersSource, lire, sansCommentaires } from './outils/sources'

/** Un client réglé comme celui de l'interface. `afficher` monte une lecture ; `lectures` compte les appels au serveur. */
function banc() {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60_000, retry: false } } })
  const lectures: Record<string, number> = {}
  const quitter: (() => void)[] = []
  const afficher = async (cle: unknown[], repondre: () => Promise<unknown> = async () => 'lu') => {
    const nom = cle.join('/')
    lectures[nom] = 0
    const vue = new QueryObserver(client, { queryKey: cle, queryFn: () => { lectures[nom] += 1; return repondre() } })
    await new Promise<void>((ok) => { quitter.push(vue.subscribe((r) => { if (r.isSuccess) ok() })) })
  }
  return { client, lectures, afficher, finir: () => { quitter.forEach((q) => q()); client.clear() } }
}

test('ce qui est affiché se relit et s’attend ; le contrôle des fichiers finit de son côté ; le reste à sa prochaine ouverture', async () => {
  const b = banc()
  let finir = () => {}
  let lent = false
  await b.afficher(['checklist', 'ao'])
  await b.afficher(['projects'])
  await b.afficher(['export-detail', 'ao', 'controle-fichiers'], () => (lent ? new Promise((r) => { finir = () => r('fini') }) : Promise.resolve('lu')))
  b.client.setQueryData(['synorix-score', 'ao'], 'avant')
  b.client.setQueryData(['checklist', 'autre'], 'autre AO')
  lent = true
  await relireAO(b.client, 'ao')     // n'attend pas le contrôle des fichiers, qui ouvre chaque fichier du dossier
  assert.deepEqual(b.lectures, { 'checklist/ao': 2, projects: 1, 'export-detail/ao/controle-fichiers': 2 })
  const perimee = (cle: unknown[]) => b.client.getQueryState(cle)?.isInvalidated
  assert.deepEqual([['checklist', 'ao'], ['projects'], ['synorix-score', 'ao'], ['checklist', 'autre']].map(perimee), [false, true, true, false])
  finir()
  b.finir()
})

test('« Voir dans le dossier » : une pièce a pu être remplacée, le passage d’une exigence se redemande', async () => {
  const b = banc()
  const { get } = api
  let demandes = 0
  api.get = (async () => { demandes += 1; return { data: {} } }) as typeof api.get
  const ouvrir = () => Promise.all([obtenirAncre('e1'), obtenirApercu('e1', 'passage', 960)])
  try {
    await ouvrir()
    await ouvrir()
    assert.equal(demandes, 2, 'relu sans rien redemander')
    await relireAO(b.client, 'ao')
    await ouvrir()
    assert.equal(demandes, 4)
  } finally { api.get = get; b.finir() }
})

test('un autre lot : rien du lot précédent ne reparaît, même le temps de relire ; l’AO, ses lots et ses fichiers restent', async () => {
  const b = banc()
  await b.afficher(['projects', 'ao'])
  await b.afficher(['projects'])
  await b.afficher(['synorix-score', 'ao'])
  for (const cle of [['checklist', 'ao'], ['compliance', 'ao', 'lot1'], ['checklist', 'autre'], ['projects', 'ao', 'lots'], ['project-documents', 'ao']]) b.client.setQueryData(cle, 'lot 1')
  oublierLeLot(b.client, 'ao')
  const vue = (cle: unknown[]) => b.client.getQueryData(cle)
  assert.deepEqual([['checklist', 'ao'], ['compliance', 'ao', 'lot1'], ['synorix-score', 'ao']].map(vue), [undefined, undefined, undefined])
  assert.deepEqual([['checklist', 'autre'], ['projects', 'ao', 'lots'], ['project-documents', 'ao'], ['projects', 'ao']].map(vue), ['lot 1', 'lot 1', 'lot 1', 'lu'])
  assert.deepEqual(b.lectures, { 'projects/ao': 1, projects: 1, 'synorix-score/ao': 2 }, 'ce qui est affiché se relit, sauf l’AO qui vient de l’être')
  assert.equal(b.client.getQueryState(['projects'])?.isInvalidated, true, '« Mes AO » dit le lot ouvert')
  b.finir()
})

test('le coffre-fort a changé : sa liste se relit, l’accueil et les pièces de chaque AO aussi à leur ouverture', async () => {
  const b = banc()
  await b.afficher(['documents'])
  await b.afficher(['projects'])
  for (const cle of [['checklist', 'ao'], ['export-detail', 'autre'], ['dashboard-stats'], ['compliance', 'ao'], ['team']]) b.client.setQueryData(cle, 'avant')
  await relireCoffre(b.client)
  assert.deepEqual(b.lectures, { documents: 2, projects: 1 })
  const perimee = (cle: unknown[]) => b.client.getQueryState(cle)?.isInvalidated
  assert.deepEqual([['checklist', 'ao'], ['export-detail', 'autre'], ['dashboard-stats'], ['projects'], ['compliance', 'ao'], ['team']].map(perimee), [true, true, true, true, false, false])
  b.finir()
  // Partout où une pièce y entre, y change ou en sort ; personne ne relit la liste du coffre-fort dans son coin.
  const sources = fichiersSource().filter((f) => f !== 'src/lib/relireAO.ts').map((f) => [f, sansCommentaires(lire(f))] as const)
  assert.deepEqual(sources.filter(([, s]) => /\brelireCoffre\(/.test(s)).map(([f]) => f), [
    'src/components/entreprise/CasesDepot.tsx', 'src/components/vault/VaultSavePrompt.tsx', 'src/hooks/useDocuments.ts',
    'src/routes/Vault.tsx', 'src/routes/project/StepVerification.tsx',
  ])
  assert.deepEqual(sources.filter(([, s]) => /invalidateQueries\(\{ queryKey: \['documents'\]/.test(s)).map(([f]) => f), [])
})

test('le dépôt, les gestes d’une pièce et l’ouverture d’un lot passent tous par cette règle', () => {
  const appels = fichiersSource().filter((f) => /\b(relireAO|oublierLeLot)\(/.test(sansCommentaires(lire(f))) && f !== 'src/lib/relireAO.ts')
  assert.deepEqual(appels, [
    'src/hooks/useGestesPiece.tsx', 'src/lib/analyseEnCours.ts',
    'src/routes/project/StepUpload.tsx', 'src/routes/project/StepVerification.tsx',
  ])
})
