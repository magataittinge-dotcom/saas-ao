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
const ligne = (plus: Partial<ChecklistItem> = {}, lu?: { remplis: string[]; a_renseigner: string[]; lot_a_ecrire?: string; avance_a_cocher?: boolean }) =>
  ecran(<LigneARemplir item={{ ...DC1, ...plus }} />, lu ? [[['formulaire-prerempli', 'p', 't'], lu]] : [])
const LU = { remplis: ['raison sociale', 'SIRET', 'adresse'], a_renseigner: ['téléphone', 'ville du greffe'] }

test('la ligne dit ce qui est déjà écrit, et ce que « Mon entreprise » ne dit pas encore', () => {
  const html = ligne({}, LU)
  assert.match(html, /Modèle de l’acheteur, prérempli par Synorix/)
  assert.match(html, /Télécharger la trame préremplie/)
  assert.match(html, /Déjà écrits\s: raison sociale, SIRET et adresse\. Relisez-les, complétez le reste, puis déposez le formulaire ici\./)
  assert.match(html, /À compléter dans <a[^>]*href="\/company\?rubrique=identite&amp;champ=tel"[^>]*>Mon entreprise<\/a>\s: téléphone et ville du greffe\./)
  assert.doesNotMatch(ligne({}, { ...LU, a_renseigner: [] }), /À compléter dans/)
  // chaque renseignement a sa rubrique : le chiffre d'affaires n'est pas dans l'identité
  assert.match(ligne({}, { ...LU, a_renseigner: ['chiffre d’affaires'] }), /href="\/company\?rubrique=certifications&amp;champ=chiffres"/)
  assert.match(ligne({}, { ...LU, a_renseigner: ['SIRET'] }), /href="\/company\?rubrique=identite"/)
})

test('un acte d’engagement sans place pour le lot : la ligne demande de l’écrire, tant que rien n’est déposé', () => {
  const lu = { ...LU, lot_a_ecrire: 'Lot 00 – Désamiantage' }
  assert.match(ligne({}, lu), /Ce formulaire n’a pas de ligne pour votre lot\s: écrivez «\sLot 00 – Désamiantage\s» sur sa première page/)
  assert.doesNotMatch(ligne({}, LU) + ligne({ completed_project_doc_id: 'd', status: 'present' }, lu), /pas de ligne pour votre lot/)
})

test('la case de l’avance : la ligne dit ce que l’acheteur lira d’une case vide, tant que rien n’est déposé', () => {
  const dite = /Cochez votre choix pour l’avance, la somme versée au démarrage\s: sans réponse, l’acheteur écrit qu’il y verra une renonciation\./
  const lu = { ...LU, avance_a_cocher: true }
  assert.match(ligne({}, lu), dite)
  assert.match(ligne({}, { remplis: [], a_renseigner: [], avance_a_cocher: true }), dite)      // même quand Synorix n'a rien à y écrire
  assert.doesNotMatch(ligne({}, { ...LU, avance_a_cocher: false }) + ligne({ completed_project_doc_id: 'd', status: 'present' }, lu), /avance/)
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
    assert.doesNotMatch(ligne(plus, LU), /prérempli par Synorix|Déjà écrits/, JSON.stringify(plus))
  }
})

test('l’acheteur ne donne pas de DC1 : celui du ministère, prérempli ; son propre modèle, à lui demander', () => {
  const lu = [[['formulaire-prerempli', 'p', 'dc1_template'], LU]] as const
  const sansTrame = { ...DC1, template_project_doc_id: undefined }
  const html = ecran(<LigneARemplir item={sansTrame} />, lu)
  assert.match(html, /Modèle officiel \(ministère de l’Économie\), prérempli par Synorix[\s\S]*Télécharger la trame préremplie[\s\S]*Déjà écrits/)
  assert.doesNotMatch(html, /economie\.gouv\.fr/)
  assert.match(ecran(<LigneARemplir item={sansTrame} />), /economie\.gouv\.fr/)
  assert.doesNotMatch(ecran(<LigneARemplir item={{ ...sansTrame, modele_acheteur: true }} />, lu), /prérempli/)
  assert.doesNotMatch(ecran(<LigneARemplir item={{ ...sansTrame, document_type_required: 'dc4_template' }} />, [[['formulaire-prerempli', 'p', 'dc4_template'], LU]]), /prérempli/)
})

test('le formulaire rempli est déposé : la trame préremplie reste à portée, la consigne s’efface', () => {
  const html = ligne({ completed_project_doc_id: 'd', depot_nom: 'DC1 signé.pdf', status: 'present' }, LU)
  assert.match(html, /DC1 signé\.pdf[\s\S]*Télécharger la trame préremplie/)
  assert.doesNotMatch(html, /Déjà écrits|À compléter dans/)
})

test('le bouton demande le formulaire prérempli, et « Mon entreprise » modifiée se relit à chaque ouverture', () => {
  assert.match(lire('src/components/project/LigneARemplir.tsx'), /formulaire && prerempli \? telechargerFormulaire\(item\.project_id, formulaire, nom\)/)
  assert.match(lire('src/lib/fichierPiece.ts'), /\/projects\/\$\{projet\}\/formulaires\/\$\{trame\}`/)
  assert.match(lire('src/hooks/usePrerempli.ts'), /staleTime: 0/)
})

test('un DC1 remis en PDF se complète à la main : le modèle officiel, prérempli en Word, est proposé à côté', () => {
  const VIDE = { remplis: [], a_renseigner: [] }
  const avec = (plus: Partial<ChecklistItem> = {}, trame = VIDE as typeof LU, officiel = LU) => ecran(<LigneARemplir item={{ ...DC1, ...plus }} />,
    [[['formulaire-prerempli', 'p', 't'], trame], [['formulaire-prerempli', 'p', plus.document_type_required ?? 'dc1_template'], officiel]])
  assert.match(avec(), /Modèle de l’acheteur à compléter[\s\S]*Télécharger la trame<[\s\S]*se complète à la main[\s\S]*Télécharger le modèle officiel prérempli/)
  for (const [cas, html] of Object.entries({
    'la trame se préremplit': avec({}, LU), 'elle attend un renseignement': avec({}, { remplis: [], a_renseigner: ['SIRET'] }),
    'rien à écrire dans l’officiel': avec({}, VIDE, VIDE), 'le règlement impose son modèle': avec({ modele_acheteur: true }),
    'déjà déposé': avec({ completed_project_doc_id: 'd', depot_nom: 'DC1 signé.pdf' }), 'écartée': avec({ status: 'non_applicable' }),
    'Synorix n’a pas ce modèle': avec({ document_type_required: 'dc4_template' }), 'pas encore lu': ligne(),
  })) assert.doesNotMatch(html, /modèle officiel prérempli/, cas)
})
