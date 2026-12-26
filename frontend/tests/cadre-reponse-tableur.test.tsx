// Le cadre de réponse que l'acheteur donne en Excel : Synorix y écrit les renvois au mémoire. Avant la rédaction, il attend l'étape
// Rédiger ; ensuite il est prêt, ou l'écran dit les questions auxquelles l'entreprise répond elle-même.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import { nomARemplir } from '@/lib/nomsPieces'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'

const ligne = (over: Partial<ChecklistItem> = {}): ChecklistItem => ({
  id: 'crt', project_id: 'p', document_type_required: 'cadre_reponse', source_kind: 'dce_template', document_group: 'completer',
  status: 'present', jointe: true, template_project_doc_id: 't', details: 'Cadre de réponse', cadre: { remplies: 6, restantes: [] }, ...over,
})
const rendu = (...items: ChecklistItem[]) => ecran(<CandidatureSectionTemplates items={items} />)

test('rempli par Synorix : prêt, à relire en un clic, et le sien peut le remplacer', () => {
  const html = rendu(ligne())
  assert.ok(html.includes('Rempli avec les renvois à votre mémoire') && html.includes('Prêt'), html)
  assert.match(html, /aria-label="Télécharger le cadre rempli\s: Cadre de réponse"/)
  assert.match(html, /aria-label="Remplacer\s: Cadre de réponse"/)
  assert.doesNotMatch(html, /Télécharger la trame|Téléchargez-le/)
})

test('des questions restent : elles sont citées, et le cadre prérempli se télécharge', () => {
  const html = rendu(ligne({ status: 'manquant', jointe: false, cadre: { remplies: 4, restantes: ['3.1 Certifications', '3.2 Délai de garantie'] } }))
  assert.match(html, /Prérempli avec les renvois à votre mémoire/)
  assert.match(html, /aria-label="Télécharger le cadre prérempli\s:/)
  assert.match(html, /Téléchargez-le, complétez «\s3\.1 Certifications\s», «\s3\.2 Délai de garantie\s», puis déposez-le ici\./)
  assert.match(html, /À joindre/)
  assert.match(html, /aria-label="Déposer le formulaire\s:/)
})

test('beaucoup de questions : cinq sont citées, les autres comptées', () => {
  const restantes = (n: number) => rendu(ligne({ status: 'manquant', jointe: false, cadre: { remplies: 1, restantes: Array.from({ length: n }, (_, i) => `Q${i + 1}`) } }))
  assert.match(restantes(5), /«\sQ5\s», puis déposez-le ici/)
  assert.match(restantes(6), /«\sQ5\s» et 1 autre, puis/)
  assert.match(restantes(8), /«\sQ5\s» et 3 autres, puis/)
})

test('un cadre que Synorix ne remplit pas reste une trame à compléter', () => {
  const html = rendu(ligne({ status: 'manquant', jointe: false, cadre: null }))
  assert.match(html, /Modèle de l’acheteur à compléter/)
  assert.match(html, /Télécharger la trame/)
})

test('déposé par l’entreprise : son fichier, et la trame de l’acheteur', () => {
  const html = rendu(ligne({ cadre: null, completed_project_doc_id: 'd', depot_nom: 'CRT signé.xlsx' }))
  assert.ok(html.includes('CRT signé.xlsx') && html.includes('Télécharger la version déposée') && html.includes('Télécharger la trame'))
  assert.doesNotMatch(html, /renvois à votre mémoire/)
})

test('prêt, il vient après ce qui reste à faire ; à compléter, il garde sa place', () => {
  const visite = ligne({ id: 'v', document_type_required: 'attestation_visite_template', details: undefined, status: 'manquant', jointe: false, cadre: null })
  const position = (html: string, texte: string) => html.indexOf(texte)
  const pret = rendu(ligne(), visite)
  assert.ok(position(pret, 'Attestation de visite') < position(pret, 'Cadre de réponse'))
  const reste = rendu(ligne({ status: 'manquant', jointe: false, cadre: { remplies: 1, restantes: ['Q'] } }), visite)
  assert.ok(position(reste, 'Attestation de visite') > position(reste, 'Cadre de réponse'))
})

test('deux cadres se distinguent par leur nom', () => {
  assert.equal(nomARemplir(ligne({ details: 'Cadre de réponse : CRT environnement' })), 'Cadre de réponse : CRT environnement')
  assert.equal(nomARemplir(ligne({ details: undefined })), 'Cadre de réponse')
})
