// Le planning que le mémoire dessine : ses phases se chevauchent, se reprennent du planning de l'acheteur, et se changent après la rédaction.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import PlanningTravaux, { SaisiePhases } from '@/components/memoire/PlanningTravaux'
import DocumentView from '@/components/memoire/DocumentMemoire'
import { corpsGeneration, variablesDuMemoire, VARIABLES_VIDES } from '@/lib/memoireGeneration'
import { aCompleterDansLePlanning, dureeTotale, partieDuPlanning, phasesDatees, phasesRangees, resumePlanning, type PhaseTravaux } from '@/lib/planningTravaux'
import type { MemoireContent, Project } from '@/types'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const PHASES: PhaseTravaux[] = [
  { nom: 'Terrassements', duree_semaines: 4, debut_semaine: 1 },
  { nom: 'Réseaux', duree_semaines: 3, debut_semaine: 3 },
  { nom: 'Revêtements', duree_semaines: 2 },
]
const texte = (html: string) => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
const ligne = (phases: PhaseTravaux[], acheteur: PhaseTravaux[] = []) => texte(ecran(<PlanningTravaux phases={phases} acheteur={acheteur} ou="dans le mémoire" onEnregistrer={() => {}} />))

test('sans début, une phase suit la précédente ; la durée est celle du chantier, pas la somme', () => {
  assert.deepEqual(phasesDatees(PHASES).map((p) => [p.debut_semaine, p.fin]), [[1, 4], [3, 5], [6, 7]])
  assert.equal(dureeTotale([...PHASES, { nom: 'Contrôles', duree_semaines: 1, debut_semaine: 2 }]), 7)
  assert.equal(dureeTotale([]), 0)
  assert.equal(resumePlanning(PHASES), '3 phases sur 7 semaines')
  assert.equal(resumePlanning([{ nom: 'Pose', duree_semaines: 1 }]), '1 phase sur 1 semaine')
})

test('ce qu’il reste à donner se dit avant d’enregistrer', () => {
  assert.equal(aCompleterDansLePlanning(PHASES), null)
  for (const p of [{ nom: 'Pose', duree_semaines: 0 }, { nom: '  ', duree_semaines: 2 }]) assert.match(aCompleterDansLePlanning([...PHASES, p]) ?? '', /un nom et une durée/)
  assert.match(aCompleterDansLePlanning([{ nom: 'Pose', duree_semaines: 2, debut_semaine: 520 }]) ?? '', /520 semaines au plus/)
  assert.equal(aCompleterDansLePlanning([{ nom: 'Pose', duree_semaines: 1, debut_semaine: 520 }]), null)
})

test('la ligne : les phases de l’acheteur à reprendre tant qu’il n’y a pas de planning, puis ce qui est dessiné', () => {
  assert.equal(ligne([], PHASES), 'Planning des travaux : dessiné dans le mémoire dès que vous donnez vos phases. Reprendre les 3 phases de l’acheteur Saisir mes phases')
  assert.match(ligne([], PHASES.slice(0, 1)), /Reprendre la phase de l’acheteur/)
  assert.doesNotMatch(ligne([]), /acheteur/)
  assert.equal(ligne(PHASES, PHASES), 'Planning des travaux : 3 phases sur 7 semaines, dessiné dans le mémoire. Modifier le planning')
})

test('la saisie : nom, début et durée de chaque phase, et sa place dans le chantier', () => {
  const html = renderToStaticMarkup(<SaisiePhases phases={PHASES} onPhases={() => {}} />)
  for (const champ of ['Nom de la phase 2', 'Semaine de début de la phase 2', 'Durée de la phase 2, en semaines', 'Retirer la phase 2']) assert.ok(html.includes(`aria-label="${champ}"`), champ)
  assert.match(html, /value="6"[^>]*aria-label="Semaine de début de la phase 3"|aria-label="Semaine de début de la phase 3"[^>]*value="6"/)
  assert.match(html, /left:28\.57\d*%;width:42\.85\d*%/)
  assert.match(html, /Ajouter une phase/)
  assert.doesNotMatch(renderToStaticMarkup(<SaisiePhases phases={Array.from({ length: 50 }, () => PHASES[0])} onPhases={() => {}} />), /Ajouter une phase/)
  assert.match(renderToStaticMarkup(<SaisiePhases phases={[{ ...PHASES[0], debut_semaine: 0 }]} onPhases={() => {}} />), /value=""[^>]*aria-label="Semaine de début|aria-label="Semaine de début[^>]*value=""/, 'un début effacé reste vide le temps de le retaper')
})

test('il part avec la rédaction et se relit du mémoire', () => {
  const preflight = { profile_overrides: null, reference_ids: null, update_profile: false, include_organigramme: false, annexe_document_ids: null }
  assert.deepEqual(corpsGeneration({ ...VARIABLES_VIDES, gantt_phases: PHASES }, preflight).gantt_phases, PHASES)
  assert.equal(corpsGeneration(VARIABLES_VIDES, preflight).gantt_phases, undefined)
  assert.deepEqual(variablesDuMemoire({ gantt_phases: [...PHASES, null, { nom: 'Sans durée' }] }).gantt_phases, PHASES)
  assert.deepEqual([phasesRangees('x'), phasesRangees(undefined), variablesDuMemoire({}).gantt_phases], [[], [], []])
})

const partie = (partie: string, sous_cle: string) => ({ partie, sous_cle, titre: sous_cle })
const memoire = (...parties: string[][]) => ({ preambule: '', partie_a: {}, partie_b: { respect_planning: 'Texte B.' }, partie_c: { delai: 'Texte C.' }, _plan: { parties: parties.map(([p, c]) => partie(p, c)) } }) as unknown as MemoireContent

test('rédigé, il se tient sous la partie où le Word le dessine', () => {
  assert.equal(partieDuPlanning(null), 'partie_c.delai')
  assert.equal(partieDuPlanning(memoire(['partie_c', 'methodologie'], ['partie_b', 'respect_planning'])), 'partie_b.respect_planning')
  assert.equal(partieDuPlanning(memoire(['partie_a', 'historique'])), null)
  const html = renderToStaticMarkup(<DocumentView content={memoire(['partie_b', 'respect_planning'], ['partie_c', 'delai'])} project={{ name: 'AO' } as Project}
    docRef={{ current: null }} apres={{ 'partie_c.delai': <p>Le planning</p> }} />)
  assert.match(html, /Texte C\.[\s\S]*Le planning/)
  assert.equal(html.split('Le planning').length, 2)
  const etape = sansCommentaires(lire('src/routes/project/StepMemoire.tsx'))
  assert.match(etape, /apres=\{hotePlanning \? \{ \[hotePlanning\]: <PlanningDuMemoire /)
  assert.match(sansCommentaires(lire('src/components/memoire/PlanningDuMemoire.tsx')), /api\.put\(`\/projects\/\$\{projectId\}\/memoire\/planning`, \{ phases: nouvelles \}, \{ params \}\)/)
})
