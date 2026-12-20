import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwindcss from '@tailwindcss/vite';

// The bundle goes where `routerctl web` serves it from. It is committed, so a clone runs without Node.
export default defineConfig({
  plugins: [tailwindcss(), svelte()],
  // shadcn-svelte components import from $lib; the page is plain Vite, not SvelteKit, so the alias is ours.
  resolve: { alias: { $lib: fileURLToPath(new URL('./src/lib', import.meta.url)) } },
  base: '/',
  build: {
    outDir: '../routerctl/views/web/static',
    emptyOutDir: true,
    target: 'es2022',
    sourcemap: false,
  },
});
