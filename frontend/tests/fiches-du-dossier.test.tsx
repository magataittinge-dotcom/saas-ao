// La fiche de « Mon entreprise » jointe depuis la liste des pièces : proposée là où le profil a de quoi répondre, nulle part ailleurs.
import test from 'node:test'
import assert from 'node:assert/strict'
import FicheAJoindre from '@/components/project/FicheAJoindre'
import { ficheDuDossier } from '@/lib/fichesDuDossier'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const effectifs = ficheDuDossier('effectifs')!

test('les effectifs, le matériel, le chiffre d’affaires et les chantiers ont leur fiche ; un Kbis, non', () => {
  assert.equal(ficheDuDossier('moyens_materiels'), effectifs)
  assert.deepEqual([effectifs.rubrique, ficheDuDossier('chiffre_affaires')?.rubrique, ficheDuDossier('attestation_travaux')?.rubrique], ['moyens', 'identite', 'certifications'])
  assert.deepEqual(['kbis', 'autre', undefined].map(ficheDuDossier), [undefined, undefined, undefined])
})

test('la fiche se regarde avant de se joindre, et elle n’est le geste principal que si le coffre-fort n’a rien du type', () => {
  const rendu = (principal: boolean, enCours = false) => ecran(<FicheAJoindre fiche={effectifs} principal={principal} disabled={enCours} enCours={enCours} onJoindre={() => undefined} />, [])
  assert.match(rendu(true), /href="\/entreprise\/fiche\/moyens"/)
  assert.match(rendu(true), /Joindre la fiche/)
  assert.notEqual(rendu(true), rendu(false))
  assert.match(rendu(false, true), /Fabrication du PDF…/)
})

test('le dialogue montre la phrase du dossier, et le geste appelle le serveur puis relit la liste', () => {
  const dialogue = sansCommentaires(lire('src/components/project/VaultPickerModal.tsx'))
  assert.match(dialogue, /item\.source_in_rc && <p[^>]*>Lu dans le dossier/)
  assert.match(dialogue, /rienDuType && !fiche \? 'principal' : 'secondaire'/, 'un seul geste principal dans le dialogue')
  const etape = sansCommentaires(lire('src/routes/project/StepVerification.tsx'))
  assert.match(etape, /\/checklist\/\$\{pickerItem\.id\}\/fiche`\)\s*void relireCoffre\(queryClient\)\s*await refresh\(\)/)
})
