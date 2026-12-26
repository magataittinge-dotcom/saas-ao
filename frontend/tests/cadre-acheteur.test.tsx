// Le mémoire écrit dans le cadre de l'acheteur : ce que « Déposer » en dit, et le geste pour changer. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
import StepVerification from '@/routes/project/StepVerification'
import { LigneCadre } from '@/components/memoire/LigneCadre'
import type { CadreAcheteur } from '@/lib/cadreAcheteur'
import type { Project } from '@/types'
import { ecran } from './outils/ecran'
import { lire } from './outils/sources'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 7, completed_steps: { 3: true }, dossier_lu: true } as unknown as Project
const DETAIL = {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 0, checklist_present: 0, has_memoire: true,
  compliance_items: [], checklist_items: [], project_documents: [], pieces_zip: [], naming_convention: null,
  memoire_info: { version: 1, pages: 12, sections_count: 9, generated_at: '2026-12-24T08:00:00Z', passages_a_completer: 0, depassement: null },
}
const deposer = (cadre?: CadreAcheteur | null) => ecran(<StepExport project={ao} />, [
  [['export-detail', 'ao'], DETAIL], ...(cadre === undefined ? [] : [[['export-detail', 'ao', 'cadre', ''], cadre] as [unknown[], unknown]])])
const CADRE: CadreAcheteur = { documents: ['Cadre de réponse.docx'], rempli: true, raison: null, a_completer: [] }
const DEUX = { ...CADRE, documents: ['Annexe critère 2.docx', 'Annexe critère 3.docx'] }

test('sans cadre dans le dossier, l’écran ne change pas', () => {
  for (const html of [deposer(null), deposer()]) {
    assert.match(html, />12 pages, 9 sections/)
    assert.doesNotMatch(html, /cadre/i)
    assert.match(html, /data-etat="pret"/)
  }
})

test('mémoire écrit dans le cadre : le fichier est nommé, les pages sont une estimation, et la mise en page habituelle reste à un clic', () => {
  const html = deposer(CADRE)
  assert.match(html, />Écrit dans le cadre de l’acheteur, «\u00a0Cadre de réponse\.docx\u00a0»\.</)
  assert.match(html, />Environ 12 pages, 9 sections/)
  assert.match(html, />Reprendre la mise en page habituelle</)
  assert.doesNotMatch(html, /Cadre de l’acheteur à vérifier/)
})

test('un cadre par critère : les deux fichiers sont nommés, le geste vaut pour les deux', () => {
  assert.match(deposer(DEUX), />Écrit dans les 2 cadres de l’acheteur, chacun avec ses chapitres\u00a0: «\u00a0Annexe critère 2\.docx\u00a0» et «\u00a0Annexe critère 3\.docx\u00a0»\.</)
  const html = deposer({ ...DEUX, rempli: false, raison: 'choix' })
  assert.match(html, /L’acheteur donne 2 cadres à remplir, «\u00a0Annexe critère 2\.docx\u00a0» et/)
  assert.match(html, />L’écrire dans ces cadres</)
})

test('ce que Synorix laisse à remplir dans le cadre est dit, et le mémoire n’est pas « Prêt »', () => {
  const html = deposer({ ...CADRE, a_completer: ['Effectif moyen annuel', 'Assurance'] })
  assert.match(html, />À compléter dans Word\u00a0: «\u00a0Effectif moyen annuel\u00a0», «\u00a0Assurance\u00a0»</)
  assert.match(html, />Reprendre la mise en page habituelle</)
  assert.doesNotMatch(html, /Cadre de l’acheteur à vérifier/)
  assert.doesNotMatch(html.match(/Mémoire technique, version 1<[\s\S]*?Mémoire en Word/)![0], /data-etat="pret"/)
  assert.match(deposer({ ...CADRE, a_completer: ['a', 'b', 'c', 'd', 'e'] }), /«\u00a0c\u00a0» et 2 autres</)
})

test('mise en page habituelle choisie : dite comme un choix, avec le geste inverse', () => {
  const html = deposer({ ...CADRE, rempli: false, raison: 'choix' })
  assert.match(html, /comme vous l’avez choisi/)
  assert.match(html, />L’écrire dans ce cadre</)
  assert.match(html, />12 pages, 9 sections/)
  assert.doesNotMatch(html, /Cadre de l’acheteur à vérifier/)
})

for (const [raison, dit] of [['format', /qui n’est pas un fichier Word\. Le mémoire en suit le plan/], ['titres', /pas retrouvé la place de chaque partie/],
  ['ouverture', /ne s’ouvre pas/]] as const) {
  test(`cadre non rempli (${raison}) : un point à vérifier, jamais « Prêt », et aucun bouton qui ne ferait rien`, () => {
    const html = deposer({ ...CADRE, rempli: false, raison })
    assert.match(html, /Cadre de l’acheteur à vérifier/)
    assert.match(html, dit)
    assert.match(html, /«\u00a0Cadre de réponse\.docx\u00a0»/)
    assert.doesNotMatch(html.match(/Mémoire technique, version 1<[\s\S]*?Mémoire en Word/)![0], /data-etat="pret"/)
    assert.doesNotMatch(html, /L’écrire dans ce cadre|Reprendre la mise en page habituelle/)
  })
}

test('dès « Pièces », la ligne du mémoire nomme les cadres où il s’écrit', () => {
  const pieces = (cadres?: string[]) => ecran(<StepVerification project={ao} />, [[['checklist', 'ao'], [
    { id: 'm', project_id: 'ao', document_type_required: 'memoire_technique', status: 'non_applicable', document_group: 'synorix', details: 'Mémoire technique', cadres }]]])
  assert.match(pieces(DEUX.documents), /Synorix l’écrit dans les 2 cadres de l’acheteur\s: «\sAnnexe critère 2\.docx\s» et «\sAnnexe critère 3\.docx\s»\./)
  assert.match(pieces(CADRE.documents), /Synorix l’écrit dans le cadre de l’acheteur, «\sCadre de réponse\.docx\s»\./)
  for (const html of [pieces([]), pieces()]) { assert.match(html, /Mémoire technique/); assert.doesNotMatch(html, /cadre/i) }
})

test('lecture impossible : dite, avec « Réessayer »', () => {
  const html = ecran(<LigneCadre requete={{ data: undefined, isError: true, isFetching: false, refetch: (() => undefined) as never }} onChoisir={() => undefined} enCours={false} />)
  assert.match(html, /n’a pas pu vérifier si l’acheteur donne un cadre/)
  assert.match(html, />Réessayer</)
})

test('le choix s’enregistre pour le lot affiché, puis l’écran relit ce qui part', () => {
  const code = lire('src/routes/project/StepExport.tsx')
  assert.match(code, /api\.put\(`\/projects\/\$\{project\.id\}\/memoire\/mise-en-page`, \{ cadre \}, \{ params \}\),[\s\S]{0,90}onSuccess: \(\) => queryClient\.invalidateQueries\(\{ queryKey: \['export-detail', project\.id\] \}\)/)
})
