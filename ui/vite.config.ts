import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Everything is bundled: the packaged app runs without a network.
  build: { chunkSizeWarningLimit: 2000, assetsInlineLimit: 0 },
})
