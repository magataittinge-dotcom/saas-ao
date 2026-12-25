// B7 — un formulaire rempli déposé que Synorix n'a pas pu relier à l'entreprise (ni raison sociale ni SIRET dans le texte,
// scan sans texte) est « À relire » : le mot de la ligne, le motif du serveur, la version déposée et « Remplacer ».
// Le fait vient du serveur (`a_relire`, schemas/compliance.py) ; l'écran ne devine rien.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import { statutPiece } from '@/lib/statutPiece'
import { comptesDetailles } from '@/lib/resumePieces'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'

const MOTIF = 'Synorix n’a trouvé ni votre raison sociale ni votre SIRET dans le texte de ce formulaire : relisez-le avant le dépôt.'
const formulaire = (over: Partial<ChecklistItem>): ChecklistItem => ({
  id: 'f', project_id: 'p', document_type_required: 'dc1_template', source_kind: 'dce_template',
  status: 'warning', jointe: true, document_group: 'completer', completed_project_doc_id: 'doc-rempli',
  details: 'DC1 — Lettre de candidature', depot_nom: 'DC1_rempli.pdf', motif: MOTIF, ...over,
})
const rendre = (item: ChecklistItem) => ecran(
  <CandidatureSectionTemplates items={[item]} />,
)

test('« À relire » quand le serveur le dit, jamais « Date de validité à confirmer »', () => {
  const s = statutPiece({ status: 'warning', jointe: true, a_relire: true })
  assert.deepEqual({ code: s.code, texte: s.texte, action: s.action }, { code: 'a-relire', texte: 'À relire', action: true })
  // sans le fait du serveur, rien ne change (pièce du coffre sans date)
  assert.equal(statutPiece({ status: 'warning', jointe: true }).texte, 'Date de validité à confirmer')
  assert.equal(statutPiece({ status: 'warning', jointe: true, a_relire: false }).texte, 'Date de validité à confirmer')
  // son fichier n'est plus sur le serveur : il n'est pas dans le dossier, il est à redéposer
  assert.equal(statutPiece({ status: 'warning', jointe: false, a_relire: true }).texte, 'À joindre')
  // « Non concerné » l'emporte : la pièce est sortie du dossier
  assert.equal(statutPiece({ status: 'non_applicable', a_relire: true }).code, 'non-concerne')
})

test('une pièce « À relire » reste demandée au dépôt et ne compte pas « prête »', () => {
  const c = comptesDetailles([{ status: 'warning', jointe: true, a_relire: true }, { status: 'present', jointe: true }], null)
  assert.deepEqual({ pretes: c.pretes, aRelire: c.aRelire, total: c.total, autres: c.autres }, { pretes: 1, aRelire: 1, total: 2, autres: 0 })
})

test('la ligne : le mot, le fichier, le motif, la version déposée, « Remplacer »', () => {
  const html = rendre(formulaire({ a_relire: true }))
  assert.match(html, /À relire/)
  assert.doesNotMatch(html, /Date de validité à confirmer/)
  assert.match(html, />DC1_rempli\.pdf</)
  assert.match(html, /ni votre raison sociale ni votre SIRET/)
  assert.match(html, />Voir la version déposée</)
  assert.match(rendre(formulaire({ a_relire: true, depot_nom: 'DC1 signé.docx' })), />Télécharger la version déposée</, 'un Word ne se lit pas dans un onglet')
  assert.match(html, /Remplacer/)
  assert.doesNotMatch(html, /Déposer le formulaire/)
  assert.doesNotMatch(html, /manquant|incomplet|absent|!/i)
})

test('un formulaire en attente (rien de déposé) garde sa ligne d’aujourd’hui', () => {
  const html = rendre(formulaire({ status: 'manquant', jointe: false, completed_project_doc_id: undefined, details: '', depot_nom: null, motif: null }))
  assert.match(html, /Déposer le formulaire/)
  assert.doesNotMatch(html, /À relire|la version déposée/)
})

test('« Non concerné » avec un fichier déposé : son nom reste, plus son motif ; il se retire par le menu', () => {
  const html = rendre(formulaire({ status: 'non_applicable', a_relire: false }))
  assert.match(html, />DC1_rempli\.pdf</)
  assert.doesNotMatch(html, /Ni votre raison sociale/)
})
