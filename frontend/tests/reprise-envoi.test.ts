// Treize pièces déposées une par une : la onzième était refusée (limite d'envois par minute) et le règlement, en dernier, n'entrait
// jamais. L'envoi attend maintenant le temps que le serveur demande, puis reprend seul. Données inventées.
import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import { AxiosError, AxiosHeaders, type AxiosAdapter } from 'axios'
import { attenteDemandee, envoyerEnPatientant } from '@/lib/repriseEnvoi'
import { api } from '@/services/api'
import { uploadService } from '@/services/upload'
import { lire, sansCommentaires } from './outils/sources'

const refus = (status: number, retryAfter?: string) => new AxiosError('refus', undefined, undefined, undefined, {
  status, statusText: '', data: { detail: 'Trop de demandes à la suite. Réessayez dans une minute.' },
  headers: retryAfter === undefined ? {} : { 'retry-after': retryAfter }, config: { headers: new AxiosHeaders() },
})
const tour = () => new Promise<void>((r) => { setImmediate(r) })

test('seul un refus qui dit quand revenir se reprend, et jamais au-delà de deux minutes', () => {
  assert.equal(attenteDemandee(refus(429, '24')), 24)
  assert.equal(attenteDemandee(refus(429, '0.4')), 1)
  assert.equal(attenteDemandee(refus(503, '5')), 5)
  assert.equal(attenteDemandee(refus(429, '120')), 120)
  for (const autre of [refus(429, '121'), refus(429), refus(429, '0'), refus(429, 'Thu, 24 Dec 2026 04:00:00 GMT'), refus(413, '5'), refus(507, '5'),
    new AxiosError('coupure', 'ERR_NETWORK'), new Error('autre'), undefined]) assert.equal(attenteDemandee(autre), null)
})

test('treize pièces : le serveur en refuse une, l’attente s’affiche seconde par seconde, et les treize arrivent dans l’ordre', async () => {
  const recues: string[] = []
  const dites: number[] = []
  let envois = 0
  const adaptateur: AxiosAdapter = async (config) => {
    envois++
    if (envois === 7 || envois === 8) throw refus(429, '3')
    const envoi = config.data as FormData
    assert.deepEqual([...envoi.keys()], ['file'], 'le serveur dit ce qu’est la pièce : l’écran ne lui souffle aucun type')
    recues.push((envoi.get('file') as File).name)
    return { data: { id: String(envois) }, status: 200, statusText: '', headers: {}, config }
  }
  const avant = api.defaults.adapter
  api.defaults.adapter = adaptateur
  mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  try {
    const noms = Array.from({ length: 13 }, (_, i) => `Piece ${i + 1}.pdf`)
    let fini = false
    const depot = (async () => {
      for (const nom of noms) await envoyerEnPatientant(() => uploadService.uploadProjectDocument('ao-1', new File(['x'], nom)), (s) => dites.push(s))
      fini = true
    })()
    for (let i = 0; i < 400 && !fini; i++) { for (let k = 0; k < 5; k++) await tour(); mock.timers.tick(1000) }
    await depot
    assert.deepEqual(recues, noms)
    assert.deepEqual(dites, [3, 2, 1, 0, 3, 2, 1, 0])
  } finally {
    mock.timers.reset()
    api.defaults.adapter = avant
  }
})

test('onglet caché : le navigateur ne réveille l’attente qu’après une minute, et l’envoi reprend aussitôt', async () => {
  mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  try {
    const dites: number[] = []
    let essais = 0
    const envoi = envoyerEnPatientant(async () => { if (++essais === 1) throw refus(429, '50'); return 'recu' }, (s) => dites.push(s))
    await tour()
    mock.timers.tick(60_000)
    assert.equal(await envoi, 'recu')
    assert.deepEqual(dites, [50, 0])
  } finally { mock.timers.reset() }
})

test('le serveur refuse encore après quatre envois, ou pour une autre raison : son explication est rendue à l’écran', async () => {
  mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  try {
    for (const [erreur, attendus] of [[refus(429, '1'), 4], [refus(413), 1]] as const) {
      let essais = 0
      let recu: unknown = null
      const envoi = envoyerEnPatientant(async () => { essais++; throw erreur }, () => undefined).catch((e: unknown) => { recu = e })
      for (let i = 0; i < 10; i++) { await tour(); mock.timers.tick(1000) }
      await envoi
      assert.deepEqual([essais, recu], [attendus, erreur])
    }
  } finally { mock.timers.reset() }
})

test('les deux dépôts fichier par fichier, le dossier d’un AO et le coffre-fort, passent par cette reprise et la montrent', () => {
  const depot = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(depot, /await envoyerEnPatientant\(\(\) => uploadService\.uploadProjectDocument\(/)
  assert.match(depot, /\(secondes\) => setSublabel\(secondes > 0 \? `L’envoi reprend dans \$\{secondes\}\\u00a0s` : ''\)\)/)
  const coffre = sansCommentaires(lire('src/routes/Vault.tsx'))
  assert.match(coffre, /await envoyerEnPatientant\(\(\) => uploadService\.uploadVaultDocument\(file, 'autre'\), setReprise\)/)
  assert.match(coffre, /reprise > 0 \? `L’envoi reprend dans \$\{reprise\}\\u00a0s` : 'Dépôt en cours…'/)
})
