// R3 — « Reconnu comme » : le vrai type de la pièce, jamais « RC » par défaut.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { libelleType, optionsType, typeConnu, valeurListe } from '@/lib/typesPieces'
import { lire, sansCommentaires } from './outils/sources'

test('chaque type que le serveur sait poser a son libellé, et il n’en existe pas d’autre', () => {
  const serveur = lire('../backend/models/project.py')
  const types = ['DCE_TEMPLATE_TYPES', 'DCE_REFERENCE_TYPES'].flatMap((liste) => {
    const debut = serveur.indexOf(`${liste} = [`)
    return [...serveur.slice(debut, serveur.indexOf('\n]', debut)).replace(/#.*/g, '').matchAll(/"([a-z0-9_]+)"/g)].map((m) => m[1])
  })
  assert.ok(types.length >= 19 && types.includes('additif') && types.includes('dpgf_template'), 'les listes du serveur sont lues')
  const table = lire('src/lib/typesPieces.ts').match(/const LIBELLES[^{]*\{([\s\S]*?)\n\}/)?.[1] ?? ''
  assert.deepEqual([...table.matchAll(/^ {2}([a-z0-9_]+): /gm)].map((m) => m[1]).sort(), [...types].sort())
  for (const t of types) assert.ok(typeConnu(t), t)
  assert.notEqual(libelleType('notice'), libelleType('rc'))
  assert.notEqual(libelleType('pgc_sps'), libelleType('rc'))
  assert.notEqual(libelleType('diagnostic'), libelleType('rc'))
  assert.notEqual(libelleType('dt'), libelleType('rc'))
  assert.notEqual(libelleType('planning'), libelleType('rc'))
})

test('un type inconnu s\'affiche « Autre », jamais RC', () => {
  assert.deepEqual([libelleType('type_invente'), valeurListe('type_invente'), typeConnu('type_invente')], ['Autre', 'autre', false])
})

test('la liste déroulante contient le type courant et envoie des valeurs acceptées par le serveur', () => {
  const valeurs = optionsType('notice').map((o) => o.value)
  assert.ok(valeurs.includes('notice') && valeurs.includes('additif'))
  // un fichier sans rapport avec la réponse doit pouvoir quitter « à classer »
  assert.ok(valeurs.includes('avis') && valeurs.includes('information'))
  // anciennes chaînes « dpgf » / « acte_engagement » : refusées par la base (contrainte de type)
  assert.ok(!(valeurs as string[]).includes('dpgf'))
  assert.ok(!(valeurs as string[]).includes('acte_engagement'))
  assert.ok(valeurs.includes('dpgf_template'))
  assert.deepEqual([valeurListe('dpgf'), valeurListe('acte_engagement')], ['dpgf_template', 'acte_engagement_template'])
  // un type hors liste (ex. formulaire DC1) reste affiché tel quel
  assert.ok(optionsType('dc1_template').map((o) => o.value).includes('dc1_template'))
})

test('l\'écran de dépôt utilise la liste commune et tronque le libellé long', () => {
  const code = sansCommentaires(lire('src/routes/project/StepUpload.tsx'))
  assert.ok(code.includes('optionsType(doc.type)'))
  assert.ok(!code.includes('const DOC_TYPES'))
  // le type se choisit dans la liste déroulante du système (plus de <select> natif) : c'est elle qui coupe un libellé long
  assert.ok(code.includes('<ListeDeroulante') && !code.includes('<select'))
  assert.ok(sansCommentaires(lire('src/components/ui/liste-deroulante.tsx')).includes('truncate'))
})
