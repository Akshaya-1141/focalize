import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

function classicTags() {
  return {
    name: 'classic-tags',
    transformIndexHtml(html: string) {
      return html
        .replace(/\s*type="module"/g, '')
        .replace(/\s*crossorigin/g, '')
        .replace(/<script src="\/assets\/app\.js"><\/script>/, '<script src="/assets/app.js" defer></script>')
    },
  }
}

export default defineConfig({
  plugins: [react(), classicTags()],
  base: '/',
  build: {
    cssCodeSplit: false,
    modulePreload: false,
    rollupOptions: {
      output: {
        format: 'iife',
        name: 'FocalizeApp',
        inlineDynamicImports: true,
        entryFileNames: 'assets/app.js',
        chunkFileNames: 'assets/[name].js',
        assetFileNames: 'assets/app[extname]',
      },
    },
  },
  server: {
    host: '0.0.0.0',
    port: 4321,
    strictPort: true,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: false,
      },
    },
  },
})
