import { build } from 'esbuild';
import { mkdir, copyFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

await mkdir(new URL('./dist', import.meta.url), { recursive: true });
const result = await build({
  entryPoints: { app: fileURLToPath(new URL('./src/app.js', import.meta.url)),
    comparisons: fileURLToPath(new URL('./src/comparisons.css', import.meta.url)),
    'job-detail': fileURLToPath(new URL('./src/job-detail.css', import.meta.url)) },
  outdir: fileURLToPath(new URL('./dist', import.meta.url)),
  bundle: true,
  minify: true,
  sourcemap: false,
  target: ['es2022'],
  format: 'esm',
  splitting: true,
  metafile: true,
  entryNames: '[name]',
  chunkNames: '[name]-[hash]',
  legalComments: 'eof',
  charset: 'utf8',
});
await copyFile(new URL('./src/index.html', import.meta.url), new URL('./dist/index.html', import.meta.url));
const assets = Object.keys(result.metafile.outputs).map((file) => path.basename(file)).sort((a, b) => a.localeCompare(b));
await writeFile(new URL('./dist/asset-manifest.json', import.meta.url), JSON.stringify({ version: 1, entry: 'app.js', assets }) + '\n');
console.log('Built workbench/ui/dist (HTML, split JavaScript, CSS and exact asset manifest; no runtime CDN).');
