import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins:[react()],
  test:{coverage:{provider:'v8',include:['src/**/*.{ts,tsx}'],reporter:['text-summary','lcov'],thresholds:{lines:90,branches:90}}},
  server:{proxy:{'/api':'http://127.0.0.1:8000'}}
})
