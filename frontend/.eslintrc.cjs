// Configuration ESLint du front (Q-02, audit QUALITE-FRONT § 3). `npm run lint` : 0 erreur, 0 avertissement.
// Écarts justifiés, un par un :
// - `react-refresh/only-export-components` coupé : il ne sert qu'au rechargement à chaud et signale les
//   fichiers qui exportent un composant et une constante, ce qui est voulu ici (62 avertissements à l'audit).
// - `no-irregular-whitespace` ignore chaînes, gabarits, expressions régulières, commentaires et texte JSX :
//   les espaces insécables y sont la typographie française voulue (« 12 jours », « : »).
// - `no-unused-vars` : un nom qui commence par `_` est écarté exprès (argument gardé pour la signature).
// - `no-constant-condition` : `while (true)` est la boucle de lecture d'un flux, qui sort par `break`.
// - HTML et code écrits à la main : refusés. Le texte affiché vient de dossiers déposés et de l'IA ; React l'échappe, `innerHTML`
//   non. Une seule exception, relue : `poserFragments` (src/lib/memoireBlocs.ts).
// - tests : `any` permis pour lire un arbre libre (traduction de Clerk) ; `tsc` ne vérifie pas `tests/`.
const MSG_HTML = 'Du HTML écrit à la main laisserait passer un script venu d’un dossier déposé : un élément React, ou `poserFragments` (src/lib/memoireBlocs.ts).'

module.exports = {
  root: true,
  env: { browser: true, es2020: true },
  extends: [
    'eslint:recommended',
    'plugin:@typescript-eslint/recommended',
    'plugin:react-hooks/recommended',
  ],
  ignorePatterns: ['dist', 'node_modules'],
  parser: '@typescript-eslint/parser',
  plugins: ['react-refresh'],
  rules: {
    'react-refresh/only-export-components': 'off',
    'no-irregular-whitespace': [
      'error',
      { skipStrings: true, skipTemplates: true, skipRegExps: true, skipComments: true, skipJSXText: true },
    ],
    '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
    'no-constant-condition': ['error', { checkLoops: false }],
    'no-eval': 'error',
    'no-implied-eval': 'error',
    'no-new-func': 'error',
    'no-script-url': 'error',
    'no-restricted-syntax': [
      'error',
      { selector: 'AssignmentExpression[left.property.name=/^(inner|outer)HTML$/]', message: MSG_HTML },
      { selector: 'JSXAttribute[name.name="dangerouslySetInnerHTML"]', message: MSG_HTML },
      { selector: 'CallExpression[callee.property.name="insertAdjacentHTML"]', message: MSG_HTML },
      { selector: 'CallExpression[callee.object.name="document"][callee.property.name=/^write(ln)?$/]', message: MSG_HTML },
    ],
  },
  overrides: [
    { files: ['tests/**'], rules: { '@typescript-eslint/no-explicit-any': 'off', 'no-script-url': 'off' } },
    { files: ['src/lib/memoireBlocs.ts'], rules: { 'no-restricted-syntax': 'off' } },
  ],
}
