// Le mémoire écrit dans le cadre de l'acheteur : ce que « Déposer » en dit, et le geste pour changer. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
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
const CADRE: CadreAcheteur = { document: 'Cadre de réponse.docx', rempli: true, raison: null }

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

test('lecture impossible : dite, avec « Réessayer »', () => {
  const html = ecran(<LigneCadre requete={{ data: undefined, isError: true, isFetching: false, refetch: (() => undefined) as never }} onChoisir={() => undefined} enCours={false} />)
  assert.match(html, /n’a pas pu vérifier si l’acheteur donne un cadre/)
  assert.match(html, />Réessayer</)
})

test('le choix s’enregistre pour le lot affiché, puis l’écran relit ce qui part', () => {
  const code = lire('src/routes/project/StepExport.tsx')
  assert.match(code, /api\.put\(`\/projects\/\$\{project\.id\}\/memoire\/mise-en-page`, \{ cadre \}, \{ params \}\),[\s\S]{0,90}onSuccess: \(\) => queryClient\.invalidateQueries\(\{ queryKey: \['export-detail', project\.id\] \}\)/)
})
