// Un dossier redéposé : ce qui y était déjà à l'identique se dit une fois ; une pièce de même nom au contenu différent est ajoutée, et
// l'écran demande si elle remplace l'ancienne. Avant, la nouvelle version d'une archive était ignorée sans un mot. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import PiecesDeMemeNom from '@/components/depot/PiecesDeMemeNom'
import { pairesAPoser, phraseDejaPresentes, reunirConstats } from '@/lib/depotDossier'
import type { ReponseDepot } from '@/services/upload'
import type { ProjectDocument } from '@/types'
import { lire, sansCommentaires } from './outils/sources'

const piece = (id: string, file_name: string, uploaded_at = '2026-12-03T08:12:00'): ProjectDocument => ({
  id, project_id: 'ao', type: 'cctp', file_url: '', file_name, file_size: 1_153_434, uploaded_at,
})
const seule = (id: string, constat: Partial<ReponseDepot> = {}): ReponseDepot => ({ ...piece(id, `${id}.pdf`), ...constat })
const archive = (ids: string[], constat: Partial<ReponseDepot> = {}): ReponseDepot => ({
  documents: ids.map((id) => piece(id, `${id}.pdf`)), extracted_count: ids.length, ...constat,
})
const rendu = (...paires: [string, string][]) => renderToStaticMarkup(
  <PiecesDeMemeNom
    paires={paires.map(([ancienne, nouvelle]) => ({ ancienne: piece(ancienne, `${ancienne}.pdf`), nouvelle: piece(nouvelle, `${nouvelle}.pdf`, '2026-12-24T13:05:00') }))}
    onRemplacer={async () => {}}
    onGarder={() => {}}
  />)

test('un dépôt de plusieurs fichiers rend un seul constat, et une pièce reçue avec les autres n’est pas « l’ancienne »', () => {
  assert.deepEqual(reunirConstats([]), { dejaPresentes: [], remplacements: [] })
  const constat = reunirConstats([
    archive(['a', 'b'], { deja_presentes: ['RC.pdf'], remplacements: [{ ancienne: 'vieille', nouvelle: 'a' }] }),
    // la seconde archive (un lot par archive) porte le même « CCTP.pdf » que la première ; la pièce seule « k » y était déjà
    archive(['c'], { remplacements: [{ ancienne: 'a', nouvelle: 'c' }, { ancienne: 'k', nouvelle: 'c' }] }),
    seule('k', { deja_presentes: ['k.pdf'] }),
  ])
  assert.deepEqual(constat, { dejaPresentes: ['RC.pdf', 'k.pdf'], remplacements: [{ ancienne: 'vieille', nouvelle: 'a' }] })
})

test('« RC modifié.pdf » arrivé avec « RC.pdf » pose la question ; de trois versions, la dernière remplace les deux autres', () => {
  const nom = (ancienne: string, nouvelle: string) => ({ ancienne, nouvelle, dit_par_le_nom: true })
  const { remplacements } = reunirConstats([
    seule('rc'), seule('modifie', { remplacements: [nom('rc', 'modifie')] }), archive(['v1', 'plan']),
    seule('v2', { remplacements: [nom('v1', 'v2')] }), seule('v3', { remplacements: [nom('v1', 'v3'), nom('v2', 'v3')] }),
    seule('plan2', { remplacements: [{ ancienne: 'plan', nouvelle: 'plan2', dit_par_le_nom: false }] }),
  ])
  assert.deepEqual(remplacements, [['rc', 'modifie'], ['v1', 'v3'], ['v2', 'v3']].map(([ancienne, nouvelle]) => ({ ancienne, nouvelle })))
})

test('ce qui était déjà là se dit en une phrase : le nom d’un seul fichier, le nombre de plusieurs', () => {
  assert.equal(phraseDejaPresentes(['RC.pdf']), '«\u00a0RC.pdf\u00a0» n’a pas été ajouté\u00a0: il est déjà au dossier, à l’identique.')
  assert.equal(phraseDejaPresentes(['RC.pdf', 'CCTP.pdf']), '2 fichiers n’ont pas été ajoutés\u00a0: ils sont déjà au dossier, à l’identique.')
})

test('une pièce supprimée ou remplacée depuis ne pose plus de question ; une pièce renommée se dit sous son nom du moment', () => {
  const questions = [{ ancienne: 'v1', nouvelle: 'v2' }, { ancienne: 'v2', nouvelle: 'v3' }]
  const paires = pairesAPoser(questions, [piece('v2', 'CCTP.pdf'), piece('v3', 'CCTP (3).pdf')])
  assert.deepEqual(paires.map((p) => [p.ancienne.file_name, p.nouvelle.file_name]), [['CCTP.pdf', 'CCTP (3).pdf']])
})

test('une pièce : la question en titre, les deux versions datées, « Remplacer l’ancienne » ou « Garder les deux », rien de plus', () => {
  const html = rendu(['CCTP', 'CCTP (2)'])
  assert.match(html, /<h2[^>]*>Remplacer l’ancienne pièce\u00a0\?<\/h2>/)
  assert.match(html, /remplacez l’ancienne\u00a0: elle sera supprimée/)
  assert.match(html, />CCTP \(2\)\.pdf<\/p><p>Ajoutée le 24 décembre à 14:05 · 1,1 Mo<\/p>/)
  assert.match(html, /L’ancienne\u00a0: CCTP\.pdf, déposée le 3 décembre à 09:12 · 1,1 Mo/)
  assert.deepEqual([...html.matchAll(/<button[^>]*aria-label="([^"]*)"[^>]*>([^<]*)</g)].map((m) => [m[1], m[2]]), [
    ['Remplacer l’ancienne\u00a0: CCTP.pdf', 'Remplacer l’ancienne'], ['Garder les deux\u00a0: CCTP (2).pdf', 'Garder les deux']])
  assert.equal((html.match(/<button/g) ?? []).length, 2)
  assert.doesNotMatch(html, /data-variante="principal"|manquant|incomplet|absent|!/i)
})

test('plusieurs pièces : tout remplacer en une fois, sauf si une pièce pourrait en remplacer deux', () => {
  const html = rendu(['CCTP', 'CCTP (2)'], ['DPGF', 'DPGF (2)'])
  assert.match(html, /Remplacer les anciennes pièces\u00a0\?/)
  assert.match(html, />Remplacer les 2 anciennes</)
  assert.match(html, />Tout garder</)
  const ambigu = rendu(['CCTP', 'CCTP (3)'], ['CCTP (2)', 'CCTP (3)'])
  assert.doesNotMatch(ambigu, /Remplacer les 2 anciennes/)
  assert.match(ambigu, />Tout garder</)
})

test('l’écran de dépôt : le constat vient de tous les envois, le remplacement part en une demande, puis le dossier est relu', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(code, /reponses\.push\(result\)[\s\S]*const constat = reunirConstats\(reponses\)/)
  assert.match(code, /setRemplacements\(\(prev\) => \[\.\.\.prev, \.\.\.constat\.remplacements\]\)/)
  assert.match(code, /\/documents\/remplacer`, \{\s+remplacements: choisies\.map\([\s\S]*?repondre\(choisies\)\s+\} finally \{\s+dossierModifie\(\)/)
  assert.match(code, /pairesAPoser\(remplacements, documents\)/)
})
