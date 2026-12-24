// Un « Content-Type: application/json » posé par défaut sur l'instance changeait tout fichier déposé en « {"file":{}} » : axios lit
// l'en-tête avant les données. Le serveur refusait (422) le tableau de prix et la pièce ajoutée depuis « Choisir », les deux
// appels qui ne remplaçaient pas l'en-tête à la main. Un dépôt n'a plus rien à écrire.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import type { AxiosAdapter, InternalAxiosRequestConfig } from 'axios'
import { api } from '@/services/api'

async function envoyer(donnees?: unknown): Promise<InternalAxiosRequestConfig> {
  let parti: InternalAxiosRequestConfig | undefined
  const espion: AxiosAdapter = async (config) => {
    parti = config
    return { data: {}, status: 200, statusText: '', headers: {}, config }
  }
  await api.post('/projects/p/dpgf-upload', donnees, { adapter: espion })
  return parti!
}

test('un fichier part comme fichier, sans en-tête à écrire dans l’appel', async () => {
  const formulaire = new FormData()
  formulaire.append('file', new File(['prix'], 'DPGF Lot 01.xlsx'))
  const parti = await envoyer(formulaire)
  assert.ok(parti.data instanceof FormData, `parti en ${typeof parti.data} : ${String(parti.data)}`)
  assert.equal((parti.data.get('file') as File).name, 'DPGF Lot 01.xlsx')
  assert.doesNotMatch(String(parti.headers.getContentType() ?? ''), /json/)
})

test('un objet part toujours en JSON, un appel sans corps ne porte rien', async () => {
  const objet = await envoyer({ lot_id: 'lot1' })
  assert.equal(objet.data, '{"lot_id":"lot1"}')
  assert.match(String(objet.headers.getContentType()), /^application\/json/)
  assert.equal((await envoyer()).data, undefined)
})
