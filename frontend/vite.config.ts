import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

// Cible du proxy /api du serveur de développement : VITE_PROXY_API (variable d'environnement ou frontend/.env), sinon
// l'API locale habituelle, http://localhost:8000. N'a aucun effet sur le build de production (le proxy ne sert qu'au serveur
// de développement ; la production passe par nginx).
export const CIBLE_PROXY_PAR_DEFAUT = 'http://localhost:8000'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const cibleProxy = (process.env.VITE_PROXY_API || env.VITE_PROXY_API || '').trim() || CIBLE_PROXY_PAR_DEFAUT
  return {
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  build: {
    // Navigateurs servis, écrits ici pour qu'une montée de Vite ne les change pas en silence : son défaut (Chrome 111,
    // Safari 16.4) laisse de côté Chrome 109, dernière version sous Windows 7 et 8.
    target: ['es2020', 'chrome87', 'edge88', 'firefox78', 'safari14'],
    rolldownOptions: {
      output: {
        // Les icônes (lucide-react) sont partagées par presque tous les écrans : sans regroupement,
        // chaque icône devient un petit morceau à part (35 requêtes de 300 à 700 octets).
        codeSplitting: { groups: [{ name: 'icones', test: /node_modules[\\/]lucide-react/ }] },
      },
    },
  },
  server: {
    port: 3000,
    watch: {
      usePolling: true,
      interval: 300,
    },
    proxy: {
      '/api': {
        target: cibleProxy,
        changeOrigin: true,
      },
    },
  },
  }
})
