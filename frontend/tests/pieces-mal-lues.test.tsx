// Ce que Synorix n'a pas pu lire, et ce qu'il a reconnu sur un scan, se dit pièce par pièce (components/depot/PiecesMalLues.tsx).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'
import { PiecesMalLues } from '@/components/depot/PiecesMalLues'

const dit = (etat: unknown, tousOuverts = true) =>
  ecran(<PiecesMalLues projectId="ao" tousOuverts={tousOuverts} action={<a href="/x">Déposer une version lisible</a>} />, etat === null ? [] : [[['projects', 'ao', 'pieces-illisibles'], etat]])
    .replace(/<[^>]+>/g, '|').replace(/\s/g, ' ').replace(/\|+/g, '|')
const scanne = (file_name: string) => ({ file_name, warning: 'Document scanné (aucune couche texte lisible) — exigences non extraites', detail: null })

test('rien à dire : rien ne s’affiche', () => {
  assert.equal(dit(null), '')
  assert.equal(dit({ warnings: [], numerisees: [] }), '')
  assert.equal(dit({}), '')
})

test('un document illisible se nomme, avec le geste ; le motif du serveur n’est pas recopié', () => {
  assert.equal(dit({ warnings: [scanne('RC.pdf')] }),
    '|Un document n’a pas pu être lu|C’est un document scanné, sans texte à lire : ses exigences ne sont pas relevées.|RC.pdf|Déposer une version lisible|')
  assert.match(dit({ warnings: [scanne('RC.pdf'), { file_name: 'CCTP.doc', warning: 'Fichier abîmé' }] }),
    /^\|2 documents n’ont pas pu être lus\|Synorix n’a pas pu en lire le texte : leurs exigences ne sont pas relevées\.\|RC\.pdf\|CCTP\.doc\|/)
})

test('un plan qui ne s’est pas ouvert n’a pas d’exigences à perdre : il est à ouvrir, rien n’est à redéposer', () => {
  const plan = { file_name: 'Plan RDC.pdf', warning: '« Plan RDC.pdf » : lecture interrompue (fichier trop lourd ou abîmé)', detail: null, analysee: false }
  assert.equal(dit({ warnings: [plan] }),
    '|Un document à ouvrir de votre côté|L’analyse n’en a pas besoin. Synorix n’a pas réussi à le lire : vérifiez qu’il s’ouvre chez vous.|Plan RDC.pdf|')
  assert.match(dit({ warnings: [{ ...scanne('RC.pdf'), analysee: true }, plan, { ...plan, file_name: 'Coupe.pdf' }] }),
    /^\|Un document n’a pas pu être lu\|.*\|RC\.pdf\|Déposer une version lisible\|2 documents à ouvrir de votre côté\|[^|]*qu’ils s’ouvrent chez vous\.\|Plan RDC\.pdf\|Coupe\.pdf\|$/)
})

test('un cahier dont seules quelques pages sont restées en image n’est pas dit illisible', () => {
  assert.match(dit({ warnings: [{ file_name: 'CCTP.pdf', warning: 'Document numérisé en partie : pas de texte à lire pages 3 à 4', detail: 'pas de texte à lire pages 3 à 4' }] }),
    /^\|Un document n’a pas pu être lu en entier\|Ce qui n’a pas été lu ne donne aucune exigence\.\|CCTP\.pdf\| : pas de texte à lire pages 3 à 4\|/)
})

test('un scan reconnu invite à vérifier les dates et les chiffres, sans rien demander d’autre', () => {
  assert.equal(dit({ numerisees: [{ file_name: 'RC.pdf', detail: null }] }),
    '|Un document scanné, lu automatiquement|Vérifiez-y les dates et les chiffres : une impression pâle a pu fausser un caractère.|RC.pdf|')
  assert.match(dit({ numerisees: [{ file_name: 'RC.pdf', detail: 'pas de texte reconnu page 3' }, { file_name: 'CCAP.pdf', detail: null }] }),
    /^\|2 documents scannés, lus automatiquement\|.*\|RC\.pdf\| : pas de texte reconnu page 3\|CCAP\.pdf\|$/)
})

test('un fichier publié coupé : où chercher l’entier, et ce qu’on perd sans lui', () => {
  assert.equal(dit({ ecourtees: [{ file_name: 'CCTP.pdf', detail: '2 pages, son sommaire en annonce 62' }] }),
    '|Un document s’arrête avant la fin|Cherchez le fichier entier sur la plateforme de l’acheteur, ou demandez-le-lui : ce qui n’y est pas ne donne aucune exigence.|CCTP.pdf| : 2 pages, son sommaire en annonce 62|')
  assert.match(dit({ ecourtees: [{ file_name: 'CCTP.pdf', detail: 'x' }, { file_name: 'CCAP.pdf', detail: 'y' }], warnings: [scanne('RC.pdf')] }),
    /^\|2 documents s’arrêtent avant la fin\|.*\|CCAP\.pdf\| : y\|Un document n’a pas pu être lu\|/)
})

test('dit là où l’on passe : l’écran des lots, ou le dépôt quand un lot unique le fait sauter', () => {
  assert.match(lire('src/routes/project/StepLotSelection.tsx'), /<PiecesMalLues /)
  assert.match(lire('src/routes/project/StepUpload.tsx'), /\{lotUnique && <PiecesMalLues projectId=\{project\.id\} tousOuverts=\{depotFini && !aOuvrir\} \/>\}/)
})

test('un dossier scanné prend plus de dix minutes : tant qu’il avance, l’écran attend ; il ne dit jamais « terminé » à la place du serveur', () => {
  const depot = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.match(depot, /if \(phase !== 'processing'\) return\s+const t = setTimeout\([\s\S]{0,200}600_000\)\s+return \(\) => clearTimeout\(t\)\s+\}, \[sse\.progress, sse\.detail, sse\.step, phase/)
  assert.equal(depot.match(/Traitement terminé/g)?.length, 1)
})
