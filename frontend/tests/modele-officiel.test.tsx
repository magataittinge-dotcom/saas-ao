// Libellé « Cerfa » (mission V, dernière tranche du bloc 2).
// Source : service-public (fiches F32144 et F32106) classe le DC1, le DC2 et le
// DUME en « Modèle de document » : ils n'ont pas de numéro Cerfa. Le libellé
// écrit « Modèle officiel (ministère de l'Économie) ».
import { test } from 'node:test'
import assert from 'node:assert/strict'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import type { ChecklistItem } from '@/types'
import { fichiersSource, lire } from './outils/sources'
import { ecran } from './outils/ecran'

test("formulaire standard absent du DCE : « Modèle officiel », jamais « Cerfa »", () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'dc1_template', source_kind: 'dce_template',
    status: 'manquant', document_group: 'completer', signature_required: false,
  }
  const html = ecran(
    <CandidatureSectionTemplates items={[item]} />,
  )
  assert.ok(html.includes('Modèle officiel (ministère de l’Économie)'), html)
  assert.ok(!/cerfa/i.test(html), html)
})

test('le règlement impose son propre modèle : à demander à l’acheteur, jamais le formulaire national à sa place', () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'declaration_honneur', source_kind: 'dce_template',
    status: 'manquant', document_group: 'completer', signature_required: false, modele_acheteur: true,
  }
  const html = ecran(<CandidatureSectionTemplates items={[item]} />)
  assert.match(html, /Modèle de l’acheteur, à lui demander s’il n’est pas dans le dossier/)
  assert.doesNotMatch(html, /Modèle officiel|Formulaire officiel/)
  assert.match(ecran(<CandidatureSectionTemplates items={[{ ...item, template_project_doc_id: 't' }]} />), /Modèle de l’acheteur à compléter[\s\S]*Télécharger la trame/)
})

test('l’attestation d’acceptation que Synorix prépare : la ligne la donne, et se dépose', () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'autre', source_kind: 'dce_template', details: 'Attestation d’acceptation du CCAP',
    status: 'manquant', document_group: 'completer', signature_required: true, attestation_preparee: true,
  }
  const html = ecran(<CandidatureSectionTemplates items={[item]} />)
  assert.match(html, /Préparée par Synorix[\s\S]*Télécharger l’attestation[\s\S]*Déposer/)
  assert.doesNotMatch(html, /À demander au maître d’ouvrage|Télécharger la trame/)
  assert.match(lire('src/lib/fichierPiece.ts'), /checklist\/\$\{ligne\}\/attestation`/)
})

test('le formulaire est en annexe du règlement : la ligne dit où, et le donne', () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'attestation_visite_template', source_kind: 'dce_template',
    status: 'manquant', document_group: 'completer', signature_required: false,
  }
  assert.match(ecran(<CandidatureSectionTemplates items={[item]} />), /À demander au maître d’ouvrage/)
  assert.doesNotMatch(ecran(<CandidatureSectionTemplates items={[item]} />), /Télécharger la trame/)
  const html = ecran(<CandidatureSectionTemplates items={[{ ...item, modele_annexe: 'Règlement.pdf' }]} />)
  assert.match(html, /En annexe de «\sRèglement\.pdf\s», à compléter[\s\S]*Télécharger la trame/)
  assert.doesNotMatch(html, /À demander au maître d’ouvrage/)
  // elle se demande à la route de la ligne, pas à celle d'une pièce du dossier : aucune n'est ce formulaire
  assert.match(lire('src/components/project/LigneARemplir.tsx'), /trame \? telechargerPiece\(item\.project_id, trame, nom\) : telechargerModele\(item\.project_id, item\.id, nom\)/)
})

test('un acte d’engagement que seul l’attributaire signe, et que le dossier n’a pas : l’acheteur le lui remettra', () => {
  const item: ChecklistItem = {
    id: 'l', project_id: 'p', document_type_required: 'acte_engagement', source_kind: 'dce_template',
    status: 'manquant', document_group: 'completer', signature_required: true, phase: 'attribution',
  }
  const html = ecran(<CandidatureSectionTemplates items={[item]} />)
  assert.match(html, /Document de l’acheteur, remis à l’entreprise retenue/)
  assert.doesNotMatch(html, /À demander au maître d’ouvrage/)
  assert.match(ecran(<CandidatureSectionTemplates items={[{ ...item, phase: 'depot' }]} />), /À demander au maître d’ouvrage/)
})

test('aucun fichier du front ne parle plus de Cerfa', () => {
  const fautes = fichiersSource().filter((f) => /cerfa/i.test(lire(f)))
  assert.deepEqual(fautes, [])
})
