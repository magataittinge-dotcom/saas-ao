// Tableurs au dépôt (décision 5 du 2/11) — le serveur lit .xlsm et .ods depuis 4152bc1 : les écrans de dépôt les proposent.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { FORMATS_REMPLIS } from '@/components/project/LigneARemplir'
import { FORMATS_ACCEPTES, FORMATS_DEPOT } from '@/lib/formatsDepot'
import { lire, sansCommentaires } from './outils/sources'

test('dépôt du DCE : .xlsm, .ods et .odt dans le sélecteur et dans le texte des formats acceptés', () => {
  const proposes = Object.values(FORMATS_ACCEPTES).flat()
  assert.ok(proposes.includes('.xlsm') && proposes.includes('.ods') && proposes.includes('.odt'))
  // le texte des formats, en mots du métier (une seule phrase pour tous les écrans de dépôt) : Excel couvre .xlsm, OpenDocument .ods et .odt
  assert.equal(FORMATS_DEPOT, 'PDF, Word, Excel, OpenDocument ou ZIP, jusqu’à 2 Go par fichier')
  // FIN-B1 : dit dans la zone de dépôt (rien de déposé) et sous la liste (un dossier est là)
  const src = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(src, /formats=\{FORMATS_DEPOT\}/)
  assert.match(src, /glissez-le sur la liste\. \{FORMATS_DEPOT\}\./)
})

test('documents remplis : une seule liste de formats, celle que le serveur accepte', () => {
  const serveur = lire('../backend/routers/candidature.py').match(/_COMPLETED_ALLOWED_EXTENSIONS = frozenset\(\{([^}]*)\}\)/)![1]
  assert.deepEqual(FORMATS_REMPLIS.split(',').sort(), [...serveur.matchAll(/"(\.\w+)"/g)].map((m) => m[1]).sort())
  for (const f of ['LigneARemplir', 'TableauxDePrix']) assert.match(lire(`src/components/project/${f}.tsx`), /<EntreeFichier ref=\{entree\} accept=\{FORMATS_REMPLIS\}/, f)
})
