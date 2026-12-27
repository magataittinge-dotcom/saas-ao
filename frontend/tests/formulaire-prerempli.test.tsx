// Un formulaire Word de l'acheteur (acte d'engagement, DC1, DC2, attestation…) se télécharge avec l'identité de l'entreprise déjà
// écrite. La ligne dit ce qui y est, demande de le relire, et dit ce que « Mon entreprise » ne porte pas encore.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import LigneARemplir from '@/components/project/LigneARemplir'
import type { ChecklistItem } from '@/types'
import { ecran } from './outils/ecran'
import { lire } from './outils/sources'

const DC1: ChecklistItem = {
  id: 'l', project_id: 'p', document_type_required: 'dc1_template', source_kind: 'dce_template', template_project_doc_id: 't',
  status: 'manquant', document_group: 'completer', signature_required: false,
}
const ligne = (plus: Partial<ChecklistItem> = {}, lu?: { remplis: string[]; a_renseigner: string[] }) =>
  ecran(<LigneARemplir item={{ ...DC1, ...plus }} />, lu ? [[['formulaire-prerempli', 'p', 't'], lu]] : [])
const LU = { remplis: ['raison sociale', 'SIRET', 'adresse'], a_renseigner: ['téléphone', 'ville du greffe'] }

test('la ligne dit ce qui est déjà écrit, et ce que « Mon entreprise » ne dit pas encore', () => {
  const html = ligne({}, LU)
  assert.match(html, /Modèle de l’acheteur, prérempli avec votre entreprise/)
  assert.match(html, /Télécharger la trame préremplie/)
  assert.match(html, /Déjà écrits\s: raison sociale, SIRET et adresse\. Relisez-les, complétez le reste, puis déposez le formulaire ici\./)
  assert.match(html, /À compléter dans <a[^>]*href="\/company\?rubrique=identite"[^>]*>Mon entreprise<\/a>\s: téléphone et ville du greffe\./)
  assert.doesNotMatch(ligne({}, { ...LU, a_renseigner: [] }), /À compléter dans/)
})

test('rien à y écrire, ou pas encore lu : la trame de l’acheteur, telle quelle', () => {
  for (const html of [ligne(), ligne({}, { remplis: [], a_renseigner: [] })]) {
    assert.match(html, /Modèle de l’acheteur à compléter[\s\S]*Télécharger la trame/)
    assert.doesNotMatch(html, /prérempli|Déjà écrits|À compléter dans/)
  }
})

test('rien ne s’écrit tant que « Mon entreprise » n’en dit pas assez : la ligne dit quoi y compléter', () => {
  const html = ligne({}, { remplis: [], a_renseigner: ['forme juridique'] })
  assert.match(html, /Synorix peut écrire l’identité de votre entreprise dans ce formulaire\. À compléter dans <a[^>]*>Mon entreprise<\/a>\s: forme juridique\./)
  assert.match(html, /Modèle de l’acheteur à compléter[\s\S]*Télécharger la trame</)
  assert.doesNotMatch(html, /prérempli|Déjà écrits/)
})

test('un tableau de prix, un cahier, un cadre de réponse, une pièce écartée ne se demandent pas', () => {
  const cadre = { restantes: [] } as unknown as ChecklistItem['cadre']
  for (const plus of [{ document_group: 'workflow' }, { document_type_required: 'cahier' }, { cadre }, { status: 'non_applicable' }] as Partial<ChecklistItem>[]) {
    assert.doesNotMatch(ligne(plus, LU), /prérempli avec votre entreprise|Déjà écrits/, JSON.stringify(plus))
  }
})

test('le formulaire rempli est déposé : la trame préremplie reste à portée, la consigne s’efface', () => {
  const html = ligne({ completed_project_doc_id: 'd', depot_nom: 'DC1 signé.pdf', status: 'present' }, LU)
  assert.match(html, /DC1 signé\.pdf[\s\S]*Télécharger la trame préremplie/)
  assert.doesNotMatch(html, /Déjà écrits|À compléter dans/)
})

test('le bouton demande le formulaire prérempli, et « Mon entreprise » modifiée se relit à chaque ouverture', () => {
  assert.match(lire('src/components/project/LigneARemplir.tsx'), /trame && prerempli \? telechargerFormulaire\(item\.project_id, trame, nom\)/)
  assert.match(lire('src/lib/fichierPiece.ts'), /\/projects\/\$\{projet\}\/formulaires\/\$\{trame\}`/)
  assert.match(lire('src/hooks/usePrerempli.ts'), /staleTime: 0/)
})
