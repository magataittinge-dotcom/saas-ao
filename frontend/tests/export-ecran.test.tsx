// L'écran « Déposer » entier, dessiné avec les données que le serveur lui donne. Données inventées.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import StepExport from '@/routes/project/StepExport'
import type { Project } from '@/types'
import { ecran as dessiner } from './outils/ecran'

const ao = { id: 'ao', name: 'Groupe scolaire', status: 'en_cours', current_step: 7, completed_steps: { 3: true }, dossier_lu: true } as unknown as Project
const DC1 = {
  id: 'dc1', document_type_required: 'dc1_template', status: 'warning', details: 'DC1 — Lettre de candidature', linked_document_name: null,
  linked_document_id: null, source_kind: 'dce_template', signature_confirmed: false, signature_required: false,
  document_group: 'completer', jointe: true, piece_nom: null, valable_jusqu_au: null, a_relire: true,
  motif: 'Le texte de ce PDF ne se lit pas : relisez-le avant le dépôt.', depot_nom: 'DC1 signé.pdf',
  depose_le: '2026-12-24T08:00:00Z', depose_par: 'Fatima B.', lot: null as string | null,
}
const AE = { ...DC1, id: 'ae', document_type_required: 'acte_engagement_template', status: 'manquant', details: 'Acte d’engagement', jointe: false, a_relire: false, motif: null, depot_nom: null, depose_le: null }
const DETAIL = {
  compliance_total: 0, compliance_confirmed: 0, compliance_with_source: 0, checklist_total: 1, checklist_present: 0,
  has_memoire: false, compliance_items: [], checklist_items: [DC1] as object[], project_documents: [], pieces_zip: [], memoire_info: null, naming_convention: null,
}
const ecran = (lignes: object[] = DETAIL.checklist_items, detail: object = {}) =>
  dessiner(<StepExport project={ao} />, [[['export-detail', 'ao'], { ...DETAIL, ...detail, checklist_items: lignes }]])

test('un formulaire déposé se lit comme sur Pièces : son nom, pourquoi il est à relire, le fichier, quand et par qui', () => {
  const html = ecran()
  assert.match(html, />Lettre de candidature \(DC1\)</)
  assert.match(html, />Le texte de ce PDF ne se lit pas\u00a0: relisez-le avant le dépôt\.</)
  assert.match(html, />DC1 signé\.pdf · Déposé le 24\/12\/2026 par Fatima B\.</)
})

test('le règlement veut des noms courts : le contenu du dossier dit que ceux des pièces s’y tiennent', () => {
  const pieces_zip = [{ dossier: '01_Candidature', nom: '01_URSSAF.pdf', genre: 'coffre', document_projet_id: null }]
  assert.match(ecran(undefined, { pieces_zip, naming_longueur: 30 }), />Noms de 30 caractères au plus, comme le règlement le demande\.</)
  assert.doesNotMatch(ecran(undefined, { pieces_zip }), /caractères au plus/)
})

test('le règlement veut le numéro du lot dans les noms : le contenu du dossier le dit, avec la longueur s’il en fixe une', () => {
  const pieces_zip = [{ dossier: '01_Candidature', nom: '01_Lot3_URSSAF.pdf', genre: 'coffre', document_projet_id: null }]
  assert.match(ecran(undefined, { pieces_zip, naming_lot: true }), />Le numéro du lot est dans chaque nom, comme le règlement le demande\.</)
  assert.match(ecran(undefined, { pieces_zip, naming_lot: true, naming_longueur: 30 }), /le demande\. Noms de 30 caractères au plus/)
  assert.doesNotMatch(ecran(undefined, { pieces_zip }), /numéro du lot est dans/)
})

test('le règlement nomme les pièces et l’archive : le contenu du dossier dit les deux', () => {
  const pieces_zip = [{ dossier: '02_Offre', nom: '2.1_Acte_d_engagement_MACONS.pdf', genre: 'rempli', document_projet_id: null }]
  const html = ecran(undefined, { pieces_zip, naming_convention: '{piece}_{entreprise}', naming_archive: true }).replace(/<[^>]+>/g, '')
  assert.match(html, /Pièces nommées selon le .*RC.*: Pièce_Entreprise\. L’archive porte votre numéro SIREN, comme le règlement le demande\./)
  assert.doesNotMatch(ecran(undefined, { pieces_zip }), /SIREN|nommées selon/)
})

test('le règlement n’admet pas Word : le contenu du dossier dit que ces pièces partent en PDF, avec sa phrase', () => {
  const html = ecran(undefined, { sans_word: 'Les formats admis sont les suivants : .pdf et .xls.' })
  assert.match(html, />Word n’est pas dans les formats admis\s: vos pièces Word partent en PDF\. Règlement\s: «\sLes formats admis sont les suivants\s: \.pdf et \.xls\.\s»</)
  assert.doesNotMatch(ecran(), /formats admis/)
})

test('dossier entier : un acte d’engagement par lot, chacun dit le sien ; une pièce commune ne dit rien', () => {
  const html = ecran([DC1, { ...AE, lot: 'lot1' }, { ...AE, id: 'ae2', lot: 'lot2' }, { ...AE, id: 'dc2', document_type_required: 'dc2_template', lot: 'all' }])
  assert.match(html, />Acte d’engagement \(AE\) · Lot\u00a01</)
  assert.match(html, />Acte d’engagement \(AE\) · Lot\u00a02</)
  assert.match(html, />Lettre de candidature \(DC1\)</)
  assert.match(html, />Déclaration du candidat \(DC2\)</)
})

test('dernier écran avant le dépôt : un acte d’engagement où le total du tableau de prix ne se retrouve pas le dit encore', () => {
  const depose = { ...AE, status: 'present', jointe: true, depot_nom: 'AE.docx' }
  const montant = (ecrit: boolean) => ({ montant_offre: { total_ht: 62844, tableaux: ['DPGF.xlsx'], ecrit } })
  assert.match(ecran([{ ...depose, ...montant(false) }]), /Total du tableau de prix\s: 62\s844,00\s€ HT\. Ce montant n’a pas été retrouvé dans ce formulaire/)
  assert.match(ecran([{ ...depose, montants_en_lettres: [5490] }]), /En toutes lettres, ce formulaire dit 5\s490,00\s€/)
  // tout se répond : rien à relire, donc rien de plus à lire ; une pièce écartée n'en dit rien
  assert.doesNotMatch(ecran([{ ...depose, ...montant(true) }]), /Total du tableau de prix\s: 62/)
  assert.doesNotMatch(ecran([{ ...depose, ...montant(false), status: 'non_applicable' }]), /Total du tableau de prix\s: 62/)
})

test('mémoire que le règlement veut signé : dit sous le mémoire, avec sa source', () => {
  const ligne = { ...DC1, id: 'm', document_type_required: 'memoire_technique', status: 'non_applicable', document_group: 'synorix', source_document: 'RC.pdf', source_page: 8 }
  const memoire = { memoire_info: { version: 1, pages: 12, sections_count: 9, generated_at: '2026-12-24T08:00:00Z' }, has_memoire: true }
  const phrase = /Mémoire technique, version 1<[\s\S]*Le règlement de la consultation demande une signature\. Source\s: RC\.pdf, page 8</
  assert.match(ecran([{ ...ligne, signature_demandee: true }], memoire), phrase)
  assert.match(ecran([{ ...ligne, signature_demandee: true }], memoire), /hors Synorix\s: signez le mémoire technique, puis déposez ce dossier/)
  assert.doesNotMatch(ecran([{ ...ligne, signature_demandee: false }], memoire), /demande une signature|signez/)
})

test('règlement qui veut tout signé : le planning que Synorix écrit aussi est à signer avant le dépôt', () => {
  const demande = (phrase: string) => ({ source_document: 'RC.pdf', source_page: 8, source_in_rc: `Une pièce (« ${phrase} », signature : oui)` })
  const TOUT = 'Les propositions doivent être signées lors de la remise des offres'
  const lues = (duMemoire: string) => [
    ...['dc1', 'dc2'].map((id) => ({ ...DC1, id, ...demande(TOUT), signature_required: true })),
    { ...DC1, id: 'm', ...demande(duMemoire), document_type_required: 'memoire_technique', status: 'non_applicable', signature_demandee: true }]
  const dossier = (genre: string) => ({ memoire_info: { version: 1, pages: 12, sections_count: 9, generated_at: '2026-12-24T08:00:00Z' }, has_memoire: true,
    pieces_zip: [{ dossier: '02_Offre', nom: 'x.pdf', genre, document_projet_id: null }] })
  assert.match(ecran(lues(TOUT), dossier('planning')), /hors Synorix\s: signez le mémoire technique et le planning, puis déposez ce dossier/)
  assert.match(ecran(lues(TOUT), dossier('note')), /signez le mémoire technique et la note demandée à part, puis déposez ce dossier/)
  for (const html of [ecran(lues(TOUT), dossier('memoire')), ecran(lues('le mémoire est signé'), dossier('planning'))])
    assert.match(html, /hors Synorix\s: signez le mémoire technique, puis déposez ce dossier/)
})
