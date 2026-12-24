// L'acheteur modifie son dossier après l'analyse (règlement corrigé, cahier des charges complété) : l'écran dit quelles pièces ont
// changé, et propose d'analyser de nouveau. Avant, rien ne le disait : on répondait sur l'ancien dossier. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ClerkProvider } from '@clerk/clerk-react'
import { Route, Routes } from 'react-router-dom'
import { DossierModifie } from '@/components/project/DossierModifie'
import { phraseChangements, piecesChangees } from '@/lib/dossierModifie'
import { etatDuLot } from '@/lib/lotsSuivis'
import PageAO from '@/routes/Project'
import StepLotSelection from '@/routes/project/StepLotSelection'
import type { LotSuivi, PieceChangee, Project } from '@/types'
import { ecran } from './outils/ecran'
import { projet } from './outils/projetsFactices'
import { lire, sansCommentaires } from './outils/sources'

const DOSSIER = [{ id: 'lot1', nom: 'Lot 01 — Gros œuvre' }, { id: 'lot2', nom: 'Lot 02 — Façades' }]
const RC: PieceChangee = { nom: 'RC.pdf', quoi: 'version' }
const lot = (n: number, over: Partial<LotSuivi> = {}): LotSuivi => ({ id: `lot${n}`, nom: DOSSIER[n - 1].nom, etape: 4, activite: null, ...over })
const dansJours = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return d.toLocaleDateString('sv-SE') }

/** Deux lots analysés, le premier ouvert ; depuis, son règlement a changé. */
const ao = (over: Partial<Project> = {}): Project => projet('ao1', {
  current_step: 4, processing_status: 'ready', completed_steps: { '3': true }, lots_detectes: DOSSIER,
  selected_lot: 'lot1', selected_lot_name: DOSSIER[0].nom, lots_analyses: ['lot1', 'lot2'], mes_lots: [lot(1), lot(2)],
  echeance: { date: dansJours(30), heure: '12h00' }, depuis_l_analyse: { en_lecture: false, lots: { lot1: [RC] } }, ...over,
})
const change = (lots: Record<string, PieceChangee[]>) => ({ depuis_l_analyse: { en_lecture: false, lots } })
const texte = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()

test('la phrase nomme les pièces, par sorte de changement', () => {
  const de = (quoi: PieceChangee['quoi'], ...noms: string[]) => noms.map((nom) => ({ nom, quoi }))
  assert.equal(phraseChangements([]), '')
  assert.equal(phraseChangements([RC]), 'Nouvelle version\u00a0: RC.pdf.')
  assert.equal(phraseChangements([...de('retrait', 'Plan.pdf'), ...de('type', 'Notice.pdf'), ...de('ajout', 'CCAP.pdf', 'CCTP.pdf'), RC]),
    'Nouvelle version\u00a0: RC.pdf. Pièces ajoutées\u00a0: CCAP.pdf et CCTP.pdf. Pièce reclassée\u00a0: Notice.pdf. Pièce retirée\u00a0: Plan.pdf.')
  assert.equal(phraseChangements(de('version', 'a', 'b', 'c', 'd')), 'Nouvelles versions\u00a0: a, b, c et d.')
  assert.equal(phraseChangements(de('version', 'a', 'b', 'c', 'd', 'e', 'f')), 'Nouvelles versions\u00a0: a, b, c et 3 autres.')
})

test('ce qui a changé se lit pour le lot ouvert, ou pour tout le dossier', () => {
  assert.deepEqual(piecesChangees(ao()), [RC])
  assert.deepEqual(piecesChangees(ao(), 'lot2'), [])
  assert.deepEqual(piecesChangees(ao({ selected_lot: undefined, ...change({ all: [RC] }) })), [RC])
  for (const depuis_l_analyse of [null, undefined]) assert.deepEqual(piecesChangees(ao({ depuis_l_analyse })), [])
})

const message = (p: Project, action = true) => ecran(<DossierModifie project={p} action={action} />)

test('le message dit les pièces, ce qu’une nouvelle analyse en fait, et mène à l’écran Lots', () => {
  const html = message(ao())
  assert.match(texte(html), /^Le dossier a changé depuis l’analyse de ce lot Nouvelle version : RC\.pdf\. Une nouvelle analyse en tient compte\. .* Analyser de nouveau$/)
  assert.match(html, /<a[^>]*data-variante="secondaire"[^>]*href="\/projects\/ao1\/lots"/)
  assert.doesNotMatch(message(ao(), false), /<a |<button/)
  assert.match(message(ao({ selected_lot: undefined, selected_lot_name: undefined, ...change({ all: [RC] }) })), /Le dossier a changé depuis son analyse</)
})

test('rien quand le lot est à jour, ni pendant sa nouvelle analyse ; l’analyse d’un autre lot ne le tait pas', () => {
  assert.equal(message(ao(change({ lot2: [RC] }))), '')
  assert.equal(message(ao({ mes_lots: [lot(1, { activite: 'analyzing' }), lot(2)] })), '')
  assert.notEqual(message(ao({ mes_lots: [lot(1), lot(2, { activite: 'analyzing' })] })), '')
})

test('chaque étape le dit ; l’écran Lots et une remise passée le disent sans bouton', () => {
  const etape = (segment: string, over: Partial<Project> = {}) => {
    const html = ecran(<Routes><Route path="/projects/:id/*" element={<PageAO />} /></Routes>, [[['projects', 'ao1'], ao(over)]], `/projects/ao1/${segment}`)
    return [/data-dossier-modifie=""/.test(html), />Analyser de nouveau</.test(html)]
  }
  for (const segment of ['upload', 'analysis', 'verification', 'plan', 'memoire', 'export']) assert.deepEqual(etape(segment), [true, true], segment)
  assert.deepEqual(etape('lots'), [true, false])
  assert.deepEqual(etape('export', { echeance: { date: dansJours(-3), heure: null } }), [true, false])
  assert.deepEqual(etape('export', change({})), [false, false])
})

test('un lot au dossier modifié le dit dans sa rangée et dans le menu ; ce que Synorix en fait passe avant', () => {
  const mots = (over: Partial<LotSuivi>) => etatDuLot(lot(1, over), true).mot
  assert.deepEqual([mots({}), mots({ etape: 6 }), mots({ activite: 'analyzing' }), mots({ activite: 'generating' }), mots({ activite: 'error' })],
    ['Dossier modifié', 'Dossier modifié', 'Analyse en cours', 'Rédaction en cours', 'À relancer'])
  assert.match(sansCommentaires(lire('src/components/project/LotOuvert.tsx')), /<EtatDuLot lot=\{lot\} modifie=\{piecesChangees\(project, lot\.id\)\.length > 0\}/)
})

const CLE = `pk_test_${Buffer.from('exemple.clerk.accounts.dev$').toString('base64')}`
const lots = (p: Project, ...autres: [unknown[], unknown][]) => ecran(<ClerkProvider publishableKey={CLE}><StepLotSelection project={p} /></ClerkProvider>, [
  [['project-documents', 'ao1'], [{ file_name: 'RC.pdf', related_lots: null }]],
  [['projects', 'ao1', 'lots'], { etat: 'trouves', lots: DOSSIER, ecartes: null }], ...autres,
])
/** Les boutons d'une variante : leur texte, grisé entre parenthèses. */
const boutons = (html: string, variante: string) => [...html.matchAll(/<button([^>]*)>([^<]*)</g)]
  .filter(([, attributs]) => attributs.includes(`data-variante="${variante}"`)).map(([, attributs, t]) => (/ disabled=/.test(attributs) ? `(${t})` : t))

test('l’écran Lots propose d’abord d’analyser de nouveau un lot au dossier modifié, sans empêcher de l’ouvrir', () => {
  const html = lots(ao())
  assert.deepEqual([boutons(html, 'principal')[0], boutons(html, 'secondaire')[0]], ['Analyser de nouveau', 'Ouvrir ce lot'])
  assert.match(html, /data-lot="lot1"[\s\S]*?data-etat-lot="ambre"[^>]*>.*?Dossier modifié[\s\S]*data-lot="lot2"[\s\S]*?Analysé/)
  const aJour = lots(ao(change({ lot2: [RC] })))
  assert.deepEqual([boutons(aJour, 'principal')[0], boutons(aJour, 'secondaire')[0]], ['Ouvrir ce lot', 'Analyser de nouveau'])
  const occupe = lots(ao({ mes_lots: [lot(1), lot(2, { activite: 'analyzing' })] }))
  assert.deepEqual([boutons(occupe, 'principal')[0], boutons(occupe, 'secondaire')[0]], ['(Analyser de nouveau)', 'Ouvrir ce lot'])
  const entier = lots(ao({ selected_lot: undefined, selected_lot_name: undefined, lots_analyses: ['all'],
    mes_lots: [{ id: 'all', nom: null, etape: 4, activite: null }], ...change({ all: [RC] }) }))
  assert.deepEqual([boutons(entier, 'principal')[0], boutons(entier, 'secondaire')[0]], ['Analyser de nouveau', 'Ouvrir l’analyse'])
  assert.match(entier, /data-lot="all"[\s\S]*?Dossier modifié/)
})

test('son coût est annoncé avant, comme pour un lot jamais analysé', () => {
  const cout: [unknown[], unknown] = [['analyse-estimation', 'ao1', ['lot1']],
    { nbLots: 1, estimation: { unites: 1, solde: 4, limite: 5, offre: 'essentiel', confirmation_requise: false, suffisant: true, depasse_plafond_dur: false } }]
  assert.match(lots(ao(), cout), /data-cout-lots=""/)
  assert.doesNotMatch(lots(ao(change({})), cout), /data-cout-lots/)
})

test('tant qu’une pièce ajoutée n’est pas lue, l’appel d’offres se relit', () => {
  assert.match(sansCommentaires(lire('src/hooks/useProject.ts')),
    /refetchInterval: \(\{ state: \{ data \} \}\) => \(data && \(Object\.keys\(travaux\(data\)\)\.length > 0 \|\| data\.depuis_l_analyse\?\.en_lecture\) \? 5_000 : false\)/)
})
