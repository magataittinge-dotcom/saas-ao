// Audit, ligne 11 — les textes légaux disent ce que le produit fait, et le client voit ce qu'il accepte au moment où il l'accepte.
// Les durées, les destinataires des données et l'annexe des CGV se vérifient côté serveur : tests/test_pages_legales_audit_11.py.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import AccordConditions from '@/components/offres/AccordConditions'
import LegalFooter from '@/components/layout/LegalFooter'
import { PiedPublic } from '@/components/public/CoquillePublique'
import { DOCUMENTS_JURIDIQUES } from '@/lib/pagesJuridiques'
import { fichiersSource, lire, sansCommentaires } from './outils/sources'

const rendre = (noeud: ReactNode) => renderToStaticMarkup(<MemoryRouter>{noeud}</MemoryRouter>)
const adresses = (html: string) => [...html.matchAll(/href="([^"]+)"/g)].map((m) => m[1])
const texte = (slug: string) => lire(`public/legal/${slug}.md`)
const TOUTES = DOCUMENTS_JURIDIQUES.map((d) => `/legal/${d.slug}`)

test('les deux pieds de page mènent aux mêmes documents que les onglets ; un document qui en cite un autre y mène', () => {
  assert.deepEqual(adresses(rendre(<LegalFooter />)), TOUTES)
  assert.deepEqual(adresses(rendre(<PiedPublic />)), [...TOUTES, '/verifier-un-document'])
  for (const { slug } of DOCUMENTS_JURIDIQUES) {
    for (const [, vers] of texte(slug).matchAll(/\]\((\/[^)]*)\)/g)) assert.ok([...TOUTES, '/verifier-un-document'].includes(vers), `${slug} : ${vers}`)
  }
})

test('s’abonner : les trois textes acceptés sont dits et ouverts à côté, partout où un bouton ouvre le paiement', () => {
  const html = rendre(<AccordConditions />)
  assert.equal(html.replace(/<[^>]+>/g, '').replaceAll(' (nouvel onglet)', ''),
    'En vous abonnant, vous acceptez les conditions de vente, les conditions d’utilisation et l’accord de traitement des données.')
  assert.deepEqual(adresses(html), ['/legal/cgv', '/legal/cgu', '/legal/traitement-des-donnees'])
  assert.equal((html.match(/target="_blank"/g) ?? []).length, 3)
  const paiement = fichiersSource().filter((f) => sansCommentaires(lire(f)).includes('/stripe/create-checkout-session'))
  assert.ok(paiement.length >= 2, 'le mur des offres et la page Abonnement')
  for (const f of paiement) assert.match(sansCommentaires(lire(f)), /<AccordConditions \/>/, f)
})

test('créer un compte : les conditions et l’accord s’acceptent ; la politique de confidentialité informe, elle ne s’accepte pas', () => {
  const src = sansCommentaires(lire('src/routes/Register.tsx')).replace(/<[^>]+>/g, '').replace(/\s+/g, ' ')
  assert.ok(src.includes('vous acceptez les conditions d’utilisation et l’accord de traitement des données. La politique de confidentialité dit'), src)
})

test('cookies : la page nomme tout ce que le site range dans le navigateur ; le site ne pose aucun cookie lui-même', () => {
  const page = texte('cookies')
  const cles = new Set<string>()
  for (const f of fichiersSource()) {
    const code = sansCommentaires(lire(f))
    assert.doesNotMatch(code, /document\.cookie|indexedDB/, f)
    for (const [cle] of code.matchAll(/synorix\.(?!tech)[a-z-]+/g)) cles.add(cle)
    if (/\bpersist\(/.test(code)) cles.add((code.match(/name: '([^']+)'/) ?? code.match(/const CLE = '([^']+)'/))![1])
    // un rangement direct passe par une clé nommée, relevée ci-dessus
    for (const [, cle] of code.matchAll(/(?:local|session)Storage\.setItem\(([^,]+),/g)) assert.match(cle, /^CLE/, `${f} : ${cle}`)
  }
  assert.ok(cles.size >= 7, [...cles].join(', '))
  for (const cle of cles) assert.ok(page.includes(`\`${cle}`), `la page des cookies ne nomme pas « ${cle} »`)
})
