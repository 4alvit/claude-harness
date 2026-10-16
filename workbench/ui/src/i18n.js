// Only authored interface strings belong here. Never pass model output, user text,
// command lines, paths, IDs, receipts or server error messages through t().
export const supportedLocales = Object.freeze(['en', 'ru', 'de', 'es', 'fr']);
export const localeStorageKey = 'harness-workbench.locale';
const loaders = {
  ru: () => import('./locales/ru.js').then((module) => module.default),
  de: () => import('./locales/de.js').then((module) => module.default),
  es: () => import('./locales/es.js').then((module) => module.default),
  fr: () => import('./locales/fr.js').then((module) => module.default)
};
let locale = 'en', messages = {}, generation = 0;
const listeners = new Set();

export function preferredLocale(saved, languages = []) {
  if (supportedLocales.includes(saved)) return saved;
  for (const language of languages) {
    const candidate = String(language).toLowerCase().split(/[-_]/)[0];
    if (supportedLocales.includes(candidate)) return candidate;
  }
  return 'en';
}
export function getLocale() { return locale; }
export function translate(source, params = {}, catalog = messages) {
  const key = source.trim();
  if (!key) return source;
  const translated = Object.hasOwn(catalog, key) ? catalog[key] : key;
  const text = typeof translated === 'string' && translated ? translated : key;
  // One pass prevents substitutions inside parameter values. Callers render text,
  // never innerHTML; parameters may contain untrusted names and file paths.
  return source.slice(0, source.length - source.trimStart().length) +
    text.replace(/\{([A-Za-z][A-Za-z0-9_]*)\}/g, (match, name) => Object.hasOwn(params, name) ? String(params[name]) : match) +
    source.slice(source.trimEnd().length);
}
export const t = (source, params) => translate(source, params);
export function onLocaleChange(listener) { listeners.add(listener); return () => listeners.delete(listener); }
export async function setLocale(requested, { persist = true, storage, load = loaders } = {}) {
  const next = supportedLocales.includes(requested) ? requested : 'en', current = ++generation;
  // A failed optional catalog leaves the current usable language unchanged.
  const catalog = next === 'en' ? {} : await load[next]();
  if (current !== generation) return false;
  locale = next; messages = catalog;
  if (persist) {
    try { (storage || globalThis.localStorage)?.setItem(localeStorageKey, next); } catch { /* Private browsing can deny storage. */ }
  }
  for (const listener of listeners) listener(next);
  return true;
}

export async function initializeLanguage(doc = document) {
  // Capture server-authored HTML once, before the application creates any user
  // content. No observer or subsequent scan can accidentally translate evidence.
  const texts = [], attributes = [];
  const walk = doc.createTreeWalker(doc.body, 4);
  while (walk.nextNode()) {
    const node = walk.currentNode;
    if (/[A-Za-z]/.test(node.data) && !node.parentElement.closest('script, style, code, pre, svg, [translate="no"]')) texts.push({ node, source: node.data });
  }
  for (const element of doc.querySelectorAll('[title], [placeholder], [aria-label]')) {
    if (element.closest('[translate="no"]')) continue;
    for (const name of ['title', 'placeholder', 'aria-label']) {
      const source = element.getAttribute(name);
      if (source) attributes.push({ element, name, source, previous: source });
    }
  }
  const selectors = [...doc.querySelectorAll('[data-locale-select]')];
  const apply = () => {
    doc.documentElement.lang = locale;
    for (const { node, source } of texts) if (node.isConnected) node.data = t(source);
    for (const item of attributes) if (item.element.isConnected && item.element.getAttribute(item.name) === item.previous) {
      item.previous = t(item.source); item.element.setAttribute(item.name, item.previous);
    }
    for (const select of selectors) select.value = locale;
  };
  onLocaleChange(apply);
  for (const select of selectors) select.addEventListener('change', async () => {
    selectors.forEach((item) => { item.disabled = true; });
    const status = doc.getElementById('language-status');
    try { await setLocale(select.value); status.textContent = ''; }
    catch { status.textContent = t('Language could not be loaded. Refresh the page and try again.'); apply(); }
    finally { selectors.forEach((item) => { item.disabled = false; }); }
  });
  let saved;
  try { saved = globalThis.localStorage?.getItem(localeStorageKey); } catch { /* Use browser preference. */ }
  try { await setLocale(preferredLocale(saved, navigator.languages || [navigator.language]), { persist: false }); }
  catch { apply(); }
}
