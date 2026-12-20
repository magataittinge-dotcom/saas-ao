// TÉMOIN, NE PAS FUSIONNER : un test rouge exprès, pour voir le contrôle « Interface » s'arrêter.
import assert from 'node:assert/strict'
import { test } from 'node:test'

test('témoin de la CI : ce test échoue exprès', () => {
  assert.equal(1 + 1, 3)
})
