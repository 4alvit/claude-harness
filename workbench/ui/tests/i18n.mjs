import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { preferredLocale, translate, setLocale, getLocale, localeStorageKey, supportedLocales } from '../src/i18n.js';
import ru from '../src/locales/ru.js';
import de from '../src/locales/de.js';
import es from '../src/locales/es.js';
import fr from '../src/locales/fr.js';
const catalogs = { ru, de, es, fr };


const placeholders = (text) => [...text.matchAll(/\{([A-Za-z][A-Za-z0-9_]*)\}/g)].map((match) => match[1]).sort((a, b) => a.localeCompare(b));
for (const [locale, catalog] of Object.entries(catalogs)) test(`${locale}: all translations retain the full source catalog and placeholder counts`, () => {
  assert.deepEqual(Object.keys(catalog).sort((a, b) => a.localeCompare(b)), Object.keys(ru).sort((a, b) => a.localeCompare(b)));
  for (const [source, value] of Object.entries(catalog)) {
    assert.equal(source, source.trim()); assert.ok(value.trim(), source);
    assert.deepEqual(placeholders(value), placeholders(source), source);
  }
});
test('every explicit UI source string has a catalog entry', async () => {
  for (const name of ['app.js', 'job-detail.js', 'comparisons.js', 'i18n.js']) {
    const text = await readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
    for (const match of text.matchAll(/\bt\((['"])((?:\\.|(?!\1).)*)\1/g)) {
      const key = match[2].replace(/\\(['"\\])/g, '$1').trim();
      assert.ok(Object.hasOwn(ru, key), `${name}: ${key}`);
    }
  }
});
test('shared source words are deliberate; catalogs do not silently copy untranslated prose', () => {
  const shared = {
    ru: [], de: ['Host', 'LAN · HTTPS', 'Plan', 'Terminal', 'Terminals'],
    es: ['Host', 'LAN · HTTPS', 'LOCAL', 'Local · HTTP', 'Plan', 'Terminal', '{used} / {max} bytes'],
    fr: ['LOCAL', 'Local · HTTP', 'Plan', 'Plans', 'Terminal'],
  };
  for (const [locale, catalog] of Object.entries(catalogs)) {
    assert.deepEqual(Object.keys(catalog).filter((key) => catalog[key] === key).sort((a, b) => a.localeCompare(b)), shared[locale].sort((a, b) => a.localeCompare(b)), locale);
  }
});
test('documentation manifest and both accessible selectors match supported locales', async () => {
  const manifest = JSON.parse(await readFile(new URL('../../../docs/i18n/languages.json', import.meta.url), 'utf8'));
  assert.equal(manifest.default, 'en');
  assert.deepEqual(manifest.languages.map((entry) => entry.code).sort((a, b) => a.localeCompare(b)), [...supportedLocales].sort((a, b) => a.localeCompare(b)));
  const html = await readFile(new URL('../src/index.html', import.meta.url), 'utf8');
  const selectors = [...html.matchAll(/<select data-locale-select[^>]*>([\s\S]*?)<\/select>/g)];
  assert.equal(selectors.length, 2);
  for (const [element, options] of selectors) {
    assert.match(element, /aria-label="Interface language"/);
    assert.deepEqual([...options.matchAll(/value="([^"]+)"/g)].map((match) => match[1]), supportedLocales);
    assert.equal([...options.matchAll(/translate="no"/g)].length, supportedLocales.length);
  }
});
test('saved locale wins; supported browser language and English are fallbacks', () => {
  assert.equal(preferredLocale('en', ['ru-RU']), 'en');
  assert.equal(preferredLocale('ru', ['en-US']), 'ru');
  assert.equal(preferredLocale('malicious', ['de-DE', 'ru-RU', 'en']), 'de');
  assert.equal(preferredLocale(null, ['pt_BR', 'en-US']), 'en');
  assert.equal(preferredLocale(null, ['fr-FR']), 'fr');
  assert.equal(preferredLocale(null, ['it-IT']), 'en');
  assert.equal(preferredLocale(null, ['es-MX']), 'es');
  assert.equal(preferredLocale(null, ['de-CH']), 'de');
  assert.equal(preferredLocale(null, ['fr-CA']), 'fr');
});
test('missing translations fall back to English and interpolation is one-pass inert text', () => {
  assert.equal(translate('Unknown label {value}', { value: 'safe' }, ru), 'Unknown label safe');
  assert.equal(translate(' Preview {name} ', { name: '<img src=x> {count} $&' }, ru), ' Просмотр <img src=x> {count} $& ');
  assert.equal(translate('Preview {name}', {}, ru), 'Просмотр {name}');
  assert.equal(translate('Known', {}, { Known: '' }), 'Known');
  assert.equal(translate('  ', {}, ru), '  ');
});
test('locale persists, storage denial is harmless, lazy-load failure retains prior language', async () => {
  const calls = [], storage = { setItem: (...args) => calls.push(args) };
  await setLocale('ru', { storage }); assert.equal(getLocale(), 'ru');
  assert.deepEqual(calls, [[localeStorageKey, 'ru']]);
  await setLocale('en', { storage: { setItem() { throw new Error('denied'); } } });
  assert.equal(getLocale(), 'en');
  await assert.rejects(setLocale('ru', { load: { ru: async () => { throw new Error('offline'); } }, storage }), /offline/);
  assert.equal(getLocale(), 'en');
});
test('a slow locale fetch cannot undo the most recent selection', async () => {
  let resolve;
  const slow = setLocale('ru', { persist: false, load: { ru: () => new Promise((done) => { resolve = done; }) } });
  await setLocale('en', { persist: false }); resolve(ru);
  assert.equal(await slow, false); assert.equal(getLocale(), 'en');
});

test('static HTML and status labels have catalog entries except intentional machine/product text', async () => {
  const html = await readFile(new URL('../src/index.html', import.meta.url), 'utf8');
  const brand = new Set(['Harness', 'Harness Workbench', 'Harness Workbench home', 'Workbench', 'WORKBENCH', 'Ctrl C']);
  const stack = [], excluded = new Set(['code', 'pre', 'svg', 'script', 'style']);
  const voids = new Set(['input', 'br', 'meta', 'link', 'img', 'hr']);
  const check = (source) => {
    source = source.trim().replaceAll('&amp;', '&');
    if (!/[A-Za-z]/.test(source) || brand.has(source)) return;
    assert.ok(Object.hasOwn(ru, source), `static HTML: ${source}`);
  };
  for (const match of html.matchAll(/<[^>]*>|[^<]+/g)) {
    const token = match[0];
    if (!token.startsWith('<')) { if (!stack.some((item) => item.skip)) check(token); continue; }
    const end = token.match(/^<\/([\w-]+)/);
    if (end) { const index = stack.findLastIndex((item) => item.tag === end[1]); if (index >= 0) stack.length = index; continue; }
    const start = token.match(/^<([\w-]+)/); if (!start) continue;
    const skip = excluded.has(start[1]) || /translate="no"/.test(token);
    if (!skip && !stack.some((item) => item.skip)) for (const attr of token.matchAll(/(?:title|placeholder|aria-label)="([^"]+)"/g)) check(attr[1]);
    if (!voids.has(start[1]) && !token.endsWith('/>')) stack.push({ tag: start[1], skip });
  }
  const app = await readFile(new URL('../src/app.js', import.meta.url), 'utf8');
  const status = app.slice(app.indexOf('const statusLabels ='), app.indexOf('\n\nfunction el'));
  for (const match of status.matchAll(/:\s*'([^']+)'/g)) assert.ok(Object.hasOwn(ru, match[1]), `status label: ${match[1]}`);
});

for (const locale of Object.keys(catalogs)) test(`${locale}: lazy catalog persists and source fallback stays readable`, async () => {
  const calls = [];
  await setLocale(locale, { storage: { setItem: (...args) => calls.push(args) } });
  assert.equal(getLocale(), locale);
  assert.deepEqual(calls, [[localeStorageKey, locale]]);
  assert.equal(translate('Missing label {name}', { name: '<untrusted>' }, catalogs[locale]), 'Missing label <untrusted>');
});
