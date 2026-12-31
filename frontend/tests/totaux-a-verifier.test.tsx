// Le total du tableau de prix de l'acheteur oublie une ligne : la ligne des Pièces le dit avant qu'on le chiffre, une fois, sans avis sur un prix.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import LigneARemplir from '@/components/project/LigneARemplir'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'
import { lire } from './outils/sources'

const DPGF: ChecklistItem = {
  id: 'l', project_id: 'p', document_type_required: 'dpgf_template', source_kind: 'dce_template', template_project_doc_id: 't',
  status: 'manquant', document_group: 'workflow', signature_required: false,
}
const OUBLI = "Le total de la ligne 9 n'additionne pas « Installation de chantier » (ligne 3)"
const ligne = (plus: Partial<ChecklistItem> = {}, phrases: string[] = [OUBLI]) =>
  ecran(<LigneARemplir item={{ ...DPGF, ...plus }} />, [[['totaux-a-verifier', 'p', 't'], phrases]])

test('la ligne oubliée se nomme, et dit à qui la demander', () => {
  assert.match(ligne(), /À voir avec l’acheteur avant de chiffrer\s: une formule de son tableau est à vérifier\.[\s\S]*Le total de la ligne 9 n[’'&#x27;]+additionne pas «\sInstallation de chantier\s» \(ligne 3\)\./)
  const deux = ligne({}, [OUBLI, 'Le total de la ligne 9 compte plusieurs fois la ligne 6'])
  assert.equal(deux.match(/Le total de la ligne 9/g)?.length, 2)
  assert.match(deux, /chiffrer\s: des formules de son tableau sont à vérifier\./)
})

test('rien à dire, tableau déjà déposé, pièce écartée, autre formulaire : la ligne n’en parle pas', () => {
  for (const [cas, html] of Object.entries({
    'rien à dire': ligne({}, []), 'pas encore lu': ecran(<LigneARemplir item={DPGF} />),
    'déjà déposé': ligne({ completed_project_doc_id: 'd', depot_nom: 'DPGF.xlsx', status: 'present' }), 'écartée': ligne({ status: 'non_applicable' }),
    'sans trame': ligne({ template_project_doc_id: undefined }), 'un acte d’engagement': ligne({ document_group: 'completer', document_type_required: 'acte_engagement_template' }),
  })) assert.doesNotMatch(html, /formules? de son tableau/, cas)
})

test('la ligne demande au serveur le tableau de l’acheteur', () => {
  assert.match(lire('src/hooks/useTotauxAVerifier.ts'), /\/projects\/\$\{projet\}\/tableaux-de-prix\/\$\{trame\}\/totaux`/)
})
