import { build } from 'esbuild';
import { mkdir, copyFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

await mkdir(new URL('./dist', import.meta.url), { recursive: true });
const result = await build({
  entryPoints: { app: new URL('./src/app.js', import.meta.url).pathname,
    comparisons: new URL('./src/comparisons.css', import.meta.url).pathname,
    'job-detail': new URL('./src/job-detail.css', import.meta.url).pathname },
  outdir: new URL('./dist', import.meta.url).pathname,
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
const assets = Object.keys(result.metafile.outputs).map((file) => path.basename(file)).sort();
await writeFile(new URL('./dist/asset-manifest.json', import.meta.url), JSON.stringify({ version: 1, entry: 'app.js', assets }) + '\n');
console.log('Built workbench/ui/dist (HTML, split JavaScript, CSS and exact asset manifest; no runtime CDN).');
