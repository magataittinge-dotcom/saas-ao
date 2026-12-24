// Tableurs au dépôt (décision 5 du 2/11) — le serveur lit .xlsm et .ods depuis 4152bc1 : les écrans de dépôt les proposent.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { FORMATS_REMPLIS } from '@/components/project/LigneARemplir'
import { lire, sansCommentaires } from './outils/sources'

test('dépôt du DCE : .xlsm et .ods dans le sélecteur et dans le texte des formats acceptés', () => {
  const src = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(src, /'application\/vnd\.ms-excel\.sheet\.macroEnabled\.12':\s*\['\.xlsm'\]/)
  assert.match(src, /'application\/vnd\.oasis\.opendocument\.spreadsheet':\s*\['\.ods'\]/)
  assert.match(src, /'application\/octet-stream':\s*\[[^\]]*'\.xlsm'[^\]]*'\.ods'|'application\/octet-stream':\s*\[[^\]]*'\.ods'[^\]]*'\.xlsm'/)
  // le texte des formats, en mots du métier (une seule phrase pour la grande zone et la zone compacte) : Excel couvre .xlsm, OpenDocument .ods
  assert.match(src, /const FORMATS_ACCEPTES = 'PDF, Word, Excel, OpenDocument ou ZIP, jusqu’à 2 Go par fichier'/)
  // FIN-B1 : dit dans la zone de dépôt (rien de déposé) et sous la liste (un dossier est là)
  assert.match(src, /formats=\{FORMATS_ACCEPTES\}/)
  assert.match(src, /glissez-le sur la liste\. \{FORMATS_ACCEPTES\}\./)
})

test('documents remplis : une seule liste de formats, celle que le serveur accepte', () => {
  const serveur = lire('../backend/routers/candidature.py').match(/_COMPLETED_ALLOWED_EXTENSIONS = frozenset\(\{([^}]*)\}\)/)![1]
  assert.deepEqual(FORMATS_REMPLIS.split(',').sort(), [...serveur.matchAll(/"(\.\w+)"/g)].map((m) => m[1]).sort())
  for (const f of ['LigneARemplir', 'TableauxDePrix']) assert.match(lire(`src/components/project/${f}.tsx`), /<EntreeFichier ref=\{entree\} accept=\{FORMATS_REMPLIS\}/, f)
})
