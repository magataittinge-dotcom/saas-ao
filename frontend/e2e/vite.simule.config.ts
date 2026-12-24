// Le paquet du produit, tel que `npm run build` le fabrique, à une différence près : la connexion Clerk est remplacée par
// e2e/clerk-simule.tsx. Servi par `vite preview` (mêmes morceaux, même minification qu'en production), /api vers l'API du test.
import { defineConfig, mergeConfig } from 'vite'
import { fileURLToPath } from 'node:url'
import produit from '../vite.config'

export default defineConfig((env) => mergeConfig(produit(env), {
  resolve: { alias: { '@clerk/clerk-react': fileURLToPath(new URL('./clerk-simule.tsx', import.meta.url)) } },
}))
