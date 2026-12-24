// `cn` (lib/utils.ts) est importé par presque tous les composants : ce qu'il tire part dans l'entrée du front. date-fns y a
// pesé 7,7 Ko ; les dates se lisent et s'écrivent maintenant sans paquet (lib/dateParis.ts, lib/remiseParis.ts).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cn, formatMontant } from '@/lib/utils'
import { lire, sansCommentaires } from './outils/sources'

test('lib/utils.ts ne tire que clsx et tailwind-merge ; date-fns n\'est plus un paquet de l\'interface', () => {
  const imports = [...sansCommentaires(lire('src/lib/utils.ts')).matchAll(/from '([^']+)'/g)].map((m) => m[1]).sort()
  assert.deepEqual(imports, ['clsx', 'tailwind-merge'])
  assert.ok(!('date-fns' in JSON.parse(lire('package.json')).dependencies))
  assert.equal(cn('px-2', 'px-4'), 'px-4')
  assert.match(formatMontant(1490), /^1\s490\s€$/)
})
