// Le format que l'acheteur demande pour un tableau de prix, sur sa ligne ; la seconde version s'y dépose. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nomDeLaVersion, phraseFormat } from '@/components/project/FormatDuTableau'
import TableauxDePrix from '@/components/project/TableauxDePrix'
import type { ChecklistItem, FormatDemande } from '@/types'
import { ecran } from './outils/ecran'
import { lire } from './outils/sources'

const format = (over: Partial<FormatDemande>): FormatDemande => ({ formats: ['tableur', 'pdf'], souhaite: null, exclu: null, document: 'RC.pdf', page: 7, reste: null, ...over })
const dpgf = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'l1', project_id: 'ao', document_type_required: 'dpgf_template', source_kind: 'dce_template', status: 'present', document_group: 'workflow',
  details: 'DPGF', depot_nom: 'DPGF.xlsx', completed_project_doc_id: 'd1', jointe: true, source_in_rc: 'La DPGF - sous format xls et pdf', ...over,
})
const html = (item: ChecklistItem) => ecran(<TableauxDePrix projectId="ao" lignes={[item]} />)
const zone = (item: ChecklistItem) => html(item).match(/<div data-format-demande[\s\S]*?<\/div>/)?.[0] ?? ''

test('le format se dit en une phrase', () => {
  const dit = (over: Partial<FormatDemande>) => phraseFormat(format(over)).replace(/\u00a0/g, ' ')
  assert.equal(dit({}), 'Format demandé : Excel et PDF')
  assert.equal(dit({ formats: ['tableur'] }), 'Format demandé : Excel')
  assert.equal(dit({ formats: ['tableur'], exclu: 'pdf' }), 'Format demandé : Excel, et non PDF')
  assert.equal(dit({ formats: ['pdf'], souhaite: 'tableur' }), 'Format demandé : PDF, avec une version Excel si possible')
  assert.equal(dit({ formats: [], souhaite: 'tableur' }), 'Format souhaité : Excel')
})

test('la ligne le dit avec sa source, une seule fois', () => {
  const lue = html(dpgf({ format_demande: format({}) }))
  assert.match(lue, /Format demandé\s: Excel et PDF \(RC\.pdf · page 7\)/)
  assert.doesNotMatch(lue, /Lu dans le dossier/)                        // la phrase du règlement dirait la même chose
  assert.doesNotMatch(lue, /Déposer la version/)
  const memeSource = html(dpgf({ format_demande: format({}), source_document: 'RC.pdf', source_page: 7 }))
  assert.equal(memeSource.match(/RC\.pdf · page 7/g)?.length, 1)
  assert.match(html(dpgf({ source_in_rc: 'La DPGF, xls ou pdf' })), /Lu dans le dossier\s: «\sLa DPGF, xls ou pdf\s»/)
})

test('l’autre version demandée attend son fichier, au bon format', () => {
  const attend = zone(dpgf({ format_demande: format({ reste: 'pdf' }) }))
  assert.match(attend, /text-ambre-ink">Version PDF à joindre</)
  assert.match(attend, /aria-label="Déposer la version PDF\s: Tableau des prix \(DPGF\)"/)
  assert.match(attend, /accept="\.pdf"/)
  const souhaitee = zone(dpgf({ format_demande: format({ formats: ['pdf'], souhaite: 'tableur', reste: 'tableur' }) }))
  assert.doesNotMatch(souhaitee, /ambre/)                                // appréciée, pas due
  assert.match(souhaitee, /Déposer la version Excel/)
  assert.match(souhaitee, /accept="\.xlsx,\.xlsm,\.xls,\.ods"/)
})

test('écartée, la ligne ne demande plus de format', () => {
  assert.equal(zone(dpgf({ status: 'non_applicable', format_demande: format({ reste: 'pdf' }) })), '')
})

test('la seconde version porte le nom du tableau, dans la longueur du serveur, et ne crée qu’une ligne', () => {
  assert.equal(nomDeLaVersion(dpgf({}), 'pdf'), 'Tableau des prix (DPGF), version PDF')
  const long = nomDeLaVersion(dpgf({ details: `DPGF ${'a'.repeat(300)}` }), 'tableur')
  assert.equal(long.length, 200)
  assert.match(long, /, version Excel$/)
  const code = lire('src/components/project/FormatDuTableau.tsx')
  assert.match(code, /creee\.current \?\?= \(await api\.post/)
  assert.match(code, /dossier: 'offre', origine: 'fichier'/)
})

test('des prix unitaires demandés, un forfait fourni : la ligne le dit, au lieu de laisser croire à un modèle égaré', () => {
  const ligne = (type: string, plus: Partial<ChecklistItem> = {}): ChecklistItem => ({ id: type, project_id: 'ao', document_type_required: type, source_kind: 'dce_template',
    status: 'manquant', document_group: 'workflow', signature_required: false, modele_acheteur: true, lot: 'lot4', ...plus })
  const bpu = ligne('bpu_template'), dqe = ligne('dqe_template'), dpgf = ligne('dpgf_template', { modele_acheteur: false, template_project_doc_id: 'x' })
  const section = (...lignes: ChecklistItem[]) => ecran(<TableauxDePrix projectId="ao" lignes={lignes} />)
  const dit = /Ce tableau n’est pas dans le dossier, qui contient «\sTableau des prix \(DPGF\)\s»\s: demandez à l’acheteur lequel remettre\./g
  assert.equal(section(bpu, dqe, dpgf).match(dit)?.length, 2)
  assert.doesNotMatch(section(bpu, { ...dpgf, lot: 'lot1' }), dit, 'la trame d’un autre lot')
  assert.match(section({ ...bpu, template_project_doc_id: 'y' }, dqe), /Modèle de l’acheteur, à lui demander/, 'un BPU fourni peut porter les quantités')
  assert.doesNotMatch(section({ ...bpu, template_project_doc_id: 'y' }, dpgf), dit, 'les deux tableaux sont fournis')
})
