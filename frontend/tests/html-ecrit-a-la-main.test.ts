// Du HTML ou du code écrit à la main n'entre pas dans l'interface : ce qu'elle affiche vient de dossiers déposés et de l'IA.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import path from 'node:path'
import { poserFragments } from '@/lib/memoireBlocs'
import { RACINE } from './outils/sources'

const { ESLint } = createRequire(path.join(RACINE, 'package.json'))('eslint')
const eslint = new ESLint({ cwd: RACINE, useEslintrc: false, overrideConfigFile: path.join(RACINE, '.eslintrc.cjs') })

async function refuse(code: string, fichier = 'src/routes/Essai.tsx'): Promise<string[]> {
  const [{ messages }] = await eslint.lintText(code, { filePath: path.join(RACINE, fichier) })
  return messages.map((m: { ruleId: string }) => m.ruleId)
}

test('chaque façon d’écrire du HTML ou du code est refusée', async () => {
  const html = ['document.body.innerHTML = `${location.hash}`', 'document.body.outerHTML = "a"', 'document.body.insertAdjacentHTML("beforeend", "a")',
    'document.write("a")', 'export const E = () => <p dangerouslySetInnerHTML={{ __html: "a" }} />']
  for (const code of html) assert.deepEqual(await refuse(code), ['no-restricted-syntax'], code)
  assert.deepEqual(await refuse('eval("1")'), ['no-eval'])
  assert.deepEqual(await refuse('setTimeout("alert(1)", 5)'), ['no-implied-eval'])
  assert.deepEqual(await refuse('export const f = new Function("return 1")'), ['no-new-func'])
  assert.deepEqual(await refuse('export const E = () => <a href="javascript:alert(1)">a</a>'), ['no-script-url'])
  assert.deepEqual(await refuse('export const E = () => <a href="/projects">a</a>'), [])
})

test('la seule exception échappe tout ce qu’elle écrit', async () => {
  assert.deepEqual(await refuse('document.body.innerHTML = "a"', 'src/lib/memoireBlocs.ts'), [])
  const zone = { innerHTML: '' }
  poserFragments(zone, '<img src=x onerror=alert(1)> **<b>gras</b>** [À COMPLÉTER : "><script>1</script>]')
  assert.doesNotMatch(zone.innerHTML, /<(img|script|b)\b/)
  assert.match(zone.innerHTML, /^&lt;img src=x onerror=alert\(1\)&gt; <strong>&lt;b&gt;gras&lt;\/b&gt;<\/strong>/)
})
