import { fileURLToPath } from 'node:url';
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import mermaid from 'astro-mermaid';
import starlightLinksValidator from 'starlight-links-validator';

const section = (label, directory) => ({ label, items: [{ autogenerate: { directory } }] });

// https://astro.build/config
export default defineConfig({
  site: 'https://blackpaw-studio.github.io',
  base: '/homestage',
  trailingSlash: 'always',
  vite: {
    resolve: {
      alias: {
        // The README's screenshots stay in docs/images/; the site imports them from there.
        '@readme-images': fileURLToPath(new URL('../docs/images', import.meta.url)),
      },
    },
    server: { fs: { allow: ['..'] } },
  },
  integrations: [
    // Before starlight, so ```mermaid blocks become diagrams before the code-block renderer sees them.
    mermaid({ autoTheme: true }),
    starlight({
      title: 'HomeStage',
      description: 'Put live camera feeds, Now Playing, deliveries, scores and weather on an Apple HomeView.',
      social: [{ icon: 'github', label: 'GitHub', href: 'https://github.com/blackpaw-studio/homestage' }],
      editLink: { baseUrl: 'https://github.com/blackpaw-studio/homestage/edit/main/site/' },
      plugins: [starlightLinksValidator()],
      sidebar: [
        section('Start here', 'start-here'),
        section('Tutorials', 'tutorials'),
        section('Reference', 'reference'),
        section('Concepts', 'concepts'),
        section('Project', 'project'),
      ],
    }),
  ],
});
