// « Vos engagements, à confirmer » : ce que le mémoire promet sans que ni le dossier ni l'entreprise ne le donnent. Textes inventés.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import EngagementsMemoire from '@/components/memoire/EngagementsMemoire'
import type { Engagement } from '@/lib/relectureMemoire'
import { lire, sansCommentaires } from './outils/sources'

const ENGAGEMENTS: Engagement[] = [
  { texte: 'Contrôle de la clôture : chaque soir.', ancre: 'sec-securite', section: 'Partie B · 5. Sécurité' },
  { texte: 'Intervention sous 4 heures.', ancre: 'preambule', section: null },
]
const rendu = (engagements?: Engagement[]) => renderToStaticMarkup(<EngagementsMemoire engagements={engagements} onAller={() => {}} />)

test('chaque promesse se lit en entier et mène à son passage', () => {
  const html = rendu(ENGAGEMENTS)
  assert.match(html, /<h3[^>]*>Vos engagements, à confirmer<\/h3>/)
  assert.match(html, /Contrôle de la clôture\u00a0: chaque soir\./)
  assert.match(html, /Aller à\s: Partie B · 5\. Sécurité/)
  assert.equal(html.split('Aller à').length - 1, 1, 'sans section connue, aucun bouton qui ne mène nulle part')
  assert.equal(html.split('<li').length - 1, 2)
})

test('rien de promis, ou une réponse d’avant cette liste : la rubrique ne s’affiche pas', () => {
  assert.equal(rendu([]), '')
  assert.equal(rendu(undefined), '')
})

test('la relecture les montre sans les compter parmi les points à reprendre', () => {
  assert.match(sansCommentaires(lire('src/components/memoire/RelectureMemoire.tsx')), /<EngagementsMemoire engagements=\{data\.engagements\}/)
  assert.doesNotMatch(lire('src/lib/relectureMemoire.ts').split('export function pointsAReprendre')[1], /engagements/)
})
