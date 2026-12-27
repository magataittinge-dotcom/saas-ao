// Le nom d'une pièce téléchargée (la trame à remplir, la version déposée) : celui de l'acheteur, et toujours l'extension du
// fichier réel (la trame s'appelait toujours « DPGF.xlsx », même pour un PDF, et deux tableaux d'un dossier le même nom).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nomTrame } from '@/lib/nomTrame'
import { lire, sansCommentaires } from './outils/sources'

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const DPGF = 'Tableau des prix (DPGF)'

test('le nom envoyé par le serveur est gardé tel quel (même origine, en production)', () => {
  assert.equal(nomTrame(DPGF, { entete: 'attachment; filename="DPGF lot 3.pdf"', mime: 'application/pdf' }), 'DPGF lot 3.pdf')
  assert.equal(nomTrame(DPGF, { entete: "attachment; filename*=utf-8''bordereau%20%C3%A9tabli.XLS", mime: '' }), 'bordereau établi.XLS')
  assert.equal(nomTrame(DPGF, { entete: 'attachment; filename="DQE.ods"', mime: XLSX }), 'DQE.ods')
})

test('sans en-tête lisible (autre origine) : le nom de la pièce, et l’extension du type reçu', () => {
  assert.equal(nomTrame(DPGF, { mime: 'application/pdf' }), 'Tableau des prix (DPGF).pdf')
  assert.equal(nomTrame(DPGF, { mime: XLSX }), 'Tableau des prix (DPGF).xlsx')
  assert.equal(nomTrame('Lettre de candidature (DC1)', { mime: 'application/msword' }), 'Lettre de candidature (DC1).doc')
  assert.equal(nomTrame('Lettre de candidature (DC1)', { mime: 'application/pdf; charset=binary' }), 'Lettre de candidature (DC1).pdf')
})

test('type inconnu : pas d’extension inventée', () => {
  assert.equal(nomTrame(DPGF, { mime: 'application/octet-stream' }), DPGF)
  assert.equal(nomTrame(DPGF, {}), DPGF)
  assert.equal(nomTrame(DPGF, { entete: 'attachment; filename="sans-extension"', mime: '' }), DPGF)
})

test('la trame et la version déposée se téléchargent par le fichier d’origine : l’aperçu d’un Word est un PDF, qui ne se remplit pas', () => {
  const lib = sansCommentaires(lire('src/lib/fichierPiece.ts'))
  assert.match(lib, /lien\.download = nomTrame\(secours,/)
  assert.match(lib, /export async function telechargerPiece[^{]*\{\s*enregistrerFichier\(await api\.get<Blob>\(`[^`]*\/download`/)
  const ligne = sansCommentaires(lire('src/components/project/LigneARemplir.tsx'))
  assert.match(ligne, /telechargerCadre\(item\.project_id, item\.id, nom\)\s*: formulaire && prerempli \? telechargerFormulaire\(item\.project_id, formulaire, nom\)\s*: trame \? telechargerPiece\(item\.project_id, trame, nom\)/)
  for (const f of ['src/components/project/LigneARemplir.tsx', 'src/components/project/TableauxDePrix.tsx', 'src/routes/project/StepVerification.tsx', 'src/routes/project/StepExport.tsx']) {
    assert.doesNotMatch(sansCommentaires(lire(f)), /\/preview`|'DPGF\.xlsx'|'bordereau\.xlsx'/, f)
  }
})
