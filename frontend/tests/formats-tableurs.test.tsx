// Tableurs au dépôt (décision 5 du 2/11) — le serveur lit .xlsm et .ods depuis 4152bc1 : les écrans de dépôt les proposent.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { FORMATS_REMPLIS, FORMATS_SIGNES } from '@/components/project/LigneARemplir'
import { FORMATS_ACCEPTES, FORMATS_DEPOT } from '@/lib/formatsDepot'
import { lire, sansCommentaires } from './outils/sources'

test('dépôt du DCE : .xlsm, .ods, .odt et .rtf dans le sélecteur et dans le texte des formats acceptés', () => {
  const proposes = Object.values(FORMATS_ACCEPTES).flat()
  assert.ok(proposes.includes('.xlsm') && proposes.includes('.ods') && proposes.includes('.odt') && proposes.includes('.rtf'))
  // le texte des formats, en mots du métier (une seule phrase pour tous les écrans de dépôt) : Word couvre .rtf, Excel .xlsm, OpenDocument .ods et .odt
  assert.equal(FORMATS_DEPOT, 'PDF, Word, Excel, OpenDocument, ZIP, 7z ou RAR, jusqu’à 2 Go par fichier')
  // FIN-B1 : dit dans la zone de dépôt (rien de déposé) et sous la liste (un dossier est là)
  const src = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(src, /formats=\{FORMATS_DEPOT\}/)
  assert.match(src, /glissez-le sur la liste\. \{FORMATS_DEPOT\}\./)
})

test('dépôt du DCE : tout ce que le serveur accepte est proposé, sauf les photos', () => {
  const serveur = lire('../backend/routers/projects.py').match(/_ALLOWED_EXTENSIONS = \{([^}]*)\}/)![1]
  const acceptes = [...serveur.matchAll(/"(\.\w+)"/g)].map((m) => m[1]).filter((e) => !['.png', '.jpg', '.jpeg'].includes(e))
  assert.deepEqual([...new Set(Object.values(FORMATS_ACCEPTES).flat())].sort(), acceptes.sort())
})

test('documents remplis : une seule liste de formats, celle que le serveur accepte', () => {
  const serveur = lire('../backend/routers/candidature.py').match(/_COMPLETED_ALLOWED_EXTENSIONS = frozenset\(\{([^}]*)\}\)/)![1]
  assert.deepEqual(FORMATS_REMPLIS.split(',').sort(), [...serveur.matchAll(/"(\.\w+)"/g)].map((m) => m[1]).sort())
  // une photo de l'attestation signée, partout sauf pour un tableau de prix
  const photos = lire('../backend/services/image_en_pdf.py').match(/^EXTENSIONS = frozenset\(\{([^}]*)\}\)/m)![1]
  assert.deepEqual(FORMATS_SIGNES.split(',').slice(FORMATS_REMPLIS.split(',').length).sort(), [...photos.matchAll(/"(\.\w+)"/g)].map((m) => m[1]).sort())
  for (const [f, accept] of [['LigneARemplir', 'prix ? FORMATS_REMPLIS : FORMATS_SIGNES'], ['TableauxDePrix', 'FORMATS_REMPLIS'], ['PiecesAjoutees', 'FORMATS_SIGNES']]) {
    assert.ok(lire(`src/components/project/${f}.tsx`).includes(`<EntreeFichier ref={entree} accept={${accept}}`), f)
  }
})
