// P2-4 (REVUE-FRONT) : une pièce ouverte depuis une adresse rendue par le serveur s'ouvrait par
// window.open(url, '_blank') : l'onglet ouvert gardait window.opener (il pouvait renvoyer Synorix vers une fausse page)
// et recevait l'adresse d'origine.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { voirLeFait } from '@/components/project/source/voirLeFait'
import type { ProjectDocument } from '@/types'
import { lire, sansCommentaires } from './outils/sources'

test('un seul chemin ouvre la pièce d’un fait, et les trois écrans qui en montrent passent par lui', () => {
  for (const f of ['src/routes/project/StepAnalysis.tsx', 'src/components/memoire/RelectureMemoire.tsx', 'src/hooks/useSourceChamp.tsx']) {
    const src = sansCommentaires(lire(f))
    assert.doesNotMatch(src, /window\.open\(/, f)
    assert.match(src, /voirLeFait\(/, f)
  }
})

test('ouvrirOngletExterne : refuse javascript:, data: et les chemins ; ouvre http(s) sans opener ni referrer', async () => {
  const appels: unknown[][] = []
  ;(globalThis as { window?: unknown }).window = { open: (...a: unknown[]) => { appels.push(a); return null } }
  const { ouvrirOngletExterne } = await import('@/lib/adresseSure')
  for (const a of ['javascript:alert(1)', 'data:text/html,x', 'httpx://a', '/api/files/view/x', '//tiers.example']) assert.equal(ouvrirOngletExterne(a), false, a)
  assert.equal(ouvrirOngletExterne('https://stockage.example/piece.pdf'), true)
  // La pièce d'un fait rangée ailleurs que chez nous passe par la même porte, et le panneau ne s'ouvre pas.
  const montres: unknown[] = []
  const piece = { file_name: 'rc.pdf', file_url: 'https://stockage.example/rc.pdf' } as ProjectDocument
  assert.equal(voirLeFait('ao1', { document: 'rc.pdf', page: 1, excerpt: null }, [piece], (s) => montres.push(s)), true)
  assert.deepEqual(montres, [])
  assert.deepEqual(appels, ['piece', 'rc'].map((nom) => [`https://stockage.example/${nom}.pdf`, '_blank', 'noopener,noreferrer']))
})
