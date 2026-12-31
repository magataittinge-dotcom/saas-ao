// R16 — l'analyse parle en phrases de patron : ce que sont les exigences, et pourquoi tous les documents ne sont pas analysés.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { piecesDuDossierEntier, repartirDocuments, phraseDocumentsAnalyses, phraseExigences } from '@/lib/analyseLibelles'
import { lire, sansCommentaires } from './outils/sources'

const doc = (id: string, related_lots: string[] | null) => ({ id, related_lots })

test('la répartition suit la règle du serveur : communs (all, 0, sans étiquette) et lot choisi analysés, le reste non', () => {
  const docs = [doc('a', ['all']), doc('b', null), doc('c', ['0']), doc('d', ['5']), doc('e', ['info']), doc('f', ['9']), doc('g', ['13', '5'])]
  const r = repartirDocuments(docs, 'lot5')
  assert.deepEqual(r.analyses.map((d) => d.id), ['a', 'b', 'c', 'd', 'g'])
  assert.deepEqual(r.informations.map((d) => d.id), ['e'])
  assert.deepEqual(r.autresLots.map((d) => d.id), ['f'])
})

test('« Lot 00 – Désamiantage » : ses pièces ne sont lues que pour lui', () => {
  const docs = [doc('rc', ['all']), doc('cctp0', ['lot0']), doc('cctp3', ['3'])]
  assert.deepEqual(repartirDocuments(docs, 'lot0').analyses.map((d) => d.id), ['rc', 'cctp0'])
  assert.deepEqual(repartirDocuments(docs, 'lot3').analyses.map((d) => d.id), ['rc', 'cctp3'])
})

test('une pièce rangée pour information ou restée à classer n’est lue pour aucun lot', () => {
  const docs = ['rc', 'cctp', 'dpgf_template', 'planning', 'information', 'autre', 'plan'].map((type) => ({ type, related_lots: ['all'] }))
  assert.deepEqual(repartirDocuments(docs, 'lot1').analyses.map((d) => d.type), ['rc', 'cctp', 'dpgf_template', 'planning'])
  assert.deepEqual(piecesDuDossierEntier(docs).map((d) => d.type), ['rc', 'cctp', 'dpgf_template', 'planning'])
})

test('tout le dossier : les pièces de chaque lot sont lues, jamais les plans, et l’écran des lots compte ainsi', () => {
  const docs = [doc('rc', ['all']), doc('ae', null), doc('cctp1', ['1']), doc('plan', ['info']), doc('cctp2', ['2'])]
  assert.deepEqual(piecesDuDossierEntier(docs).map((d) => d.id), ['rc', 'ae', 'cctp1', 'cctp2'])
  const ecran = sansCommentaires(lire('src/routes/project/StepLotSelection.tsx'))
  assert.match(ecran, /pieces=\{piecesDuDossierEntier\(documents\)\}/)
  assert.doesNotMatch(ecran, /pieces=\{documents\}/)
})

test('sous-lots : une pièce « 01a » est lue pour le lot 01, une pièce « 01 » pour les lots 01a et 01b, si le règlement ne connaît pas son numéro', () => {
  const lus = (lot: string, lots: string[] | null) => repartirDocuments([doc('01a', ['1a']), doc('01', ['1']), doc('1b', ['1b']), doc('11', ['11'])], lot, lots).analyses.map((d) => d.id)
  assert.deepEqual(lus('lot1', ['lot1', 'lot2']), ['01a', '01', '1b'])
  assert.deepEqual(lus('lot1a', ['lot1a', 'lot1b']), ['01a', '01'])
  assert.deepEqual(lus('lot1a', ['lot1', 'lot1a']), ['01a'])
  assert.deepEqual(lus('lot1a', null), ['01a'])
})

test('la phrase des documents explique les 58 autres : pièces d’information et autres lots, sans abréviation', () => {
  const p = phraseDocumentsAnalyses({ analyses: 35, informations: 42, autresLots: 16 })
  assert.equal(p.principale, '35 documents analysés sur\u00a093')
  assert.equal(p.detail, 'Les 58 autres documents n’ont pas été analysés pour ce lot : 42 sont des pièces d’information (plans, diagnostics…) et 16 concernent d’autres lots.')
  assert.ok(!/\bdocs?\b/.test(p.principale + p.detail))
})

test('accords et cas simples', () => {
  assert.equal(phraseDocumentsAnalyses({ analyses: 1, informations: 1, autresLots: 0 }).detail, 'L’autre document n’a pas été analysé pour ce lot : c’est une pièce d’information (plan, diagnostic…).')
  assert.equal(phraseDocumentsAnalyses({ analyses: 4, informations: 0, autresLots: 2 }).detail, 'Les 2 autres documents n’ont pas été analysés pour ce lot : 2 concernent d’autres lots.')
  assert.equal(phraseDocumentsAnalyses({ analyses: 1, informations: 0, autresLots: 1 }).principale, '1 document analysé sur\u00a02')
  assert.equal(phraseDocumentsAnalyses({ analyses: 5, informations: 0, autresLots: 0 }).detail, '')
})

test('exigences : ce que veut dire « obligatoire » pour un patron', () => {
  assert.equal(phraseExigences(605, 597), '597 à respecter impérativement · 8 souhaitées par l’acheteur')
  assert.equal(phraseExigences(10, 10), 'Toutes à respecter impérativement')
  assert.equal(phraseExigences(1, 1), 'À respecter impérativement')
  assert.equal(phraseExigences(3, 0), 'Toutes souhaitées par l’acheteur')
})

test('l’écran d’analyse utilise ces phrases (plus de « docs » ni de « obligatoires » sec)', () => {
  const code = sansCommentaires(lire('src/routes/project/StepAnalysis.tsx'))
  assert.match(code, /phraseDocumentsAnalyses\(/)
  assert.match(code, /phraseExigences\(/)
  assert.doesNotMatch(code, /documents (analysés|lus)/)
  assert.match(code, /phraseDocuments\?\.detail/)
})
