import { build } from 'esbuild';
import { mkdir, copyFile } from 'node:fs/promises';

await mkdir(new URL('./dist', import.meta.url), { recursive: true });
await build({
  entryPoints: [new URL('./src/app.js', import.meta.url).pathname],
  outdir: new URL('./dist', import.meta.url).pathname,
  bundle: true,
  minify: true,
  sourcemap: false,
  target: ['es2022'],
  entryNames: 'app',
  legalComments: 'eof',
});
await copyFile(new URL('./src/index.html', import.meta.url), new URL('./dist/index.html', import.meta.url));
console.log('Built workbench/ui/dist (HTML, JavaScript, CSS; no runtime CDN).');
