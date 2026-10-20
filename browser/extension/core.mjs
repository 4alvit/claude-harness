/* Task-scoped Chrome API implementation, independent of native transport. */
export const COLORS = ["grey", "blue", "red", "yellow", "green", "pink", "purple", "cyan", "orange"];
export const READONLY = new Set(["browser_status", "browser_tabs", "browser_snapshot"]);
export const TOOLS = new Set([...READONLY, "browser_open", "browser_navigate", "browser_group", "browser_group_update", "browser_activate", "browser_close", "browser_click", "browser_fill", "browser_reload", "browser_history", "browser_scroll", "browser_select", "browser_check", "browser_submit"]);

export function safeUrl(value) {
  if (typeof value !== "string" || value.length > 8192) throw Error("url must be a string under 8192 characters");
  const url = new URL(value);
  if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) throw Error("Only http(s) URLs without embedded credentials are allowed");
  return url.href;
}
export function sessionId(value) {
  if (typeof value !== "string" || !/^[a-zA-Z0-9_-]{1,80}$/.test(value) || ["__proto__", "constructor", "prototype"].includes(value)) throw Error("Invalid session ID");
  return value;
}
function integer(value) {
  if (!Number.isInteger(value) || value < 0) throw Error("Expected non-negative integer ID");
  return value;
}
function groupOptions(a) {
  const options = {};
  if (a.title !== undefined) {
    if (typeof a.title !== "string" || a.title.length > 100) throw Error("Group title must be at most 100 characters");
    options.title = a.title;
  }
  if (a.color !== undefined) {
    if (!COLORS.includes(a.color)) throw Error("Unknown group color");
    options.color = a.color;
  }
  if (a.collapsed !== undefined) {
    if (typeof a.collapsed !== "boolean") throw Error("collapsed must be boolean");
    options.collapsed = a.collapsed;
  }
  return options;
}
export function summarize(tab, owned) {
  return {id: tab.id, windowId: tab.windowId, groupId: tab.groupId, title: tab.title || "", url: tab.url || "", pendingUrl: tab.pendingUrl, status: tab.status, active: tab.active, owned};
}

export function makeController(chrome) {
  const storage = chrome.storage.session;
  async function readState() {
    const result = await storage.get("harness");
    return result.harness || {owners: {}, sessions: {}};
  }
  async function save(state) { await storage.set({harness: state}); }
  async function owned(state, session, id) {
    integer(id);
    if (state.owners[id] !== session) throw Error("Tab is not owned by this task. User may adopt the active tab through the extension popup.");
    const tab = await chrome.tabs.get(id);
    if (tab.incognito) throw Error("Incognito tabs are unsupported");
    return tab;
  }
  async function ownedGroup(state, session, groupId) {
    integer(groupId);
    const tabs = await chrome.tabs.query({groupId});
    if (!tabs.length || tabs.some(t => state.owners[t.id] !== session)) throw Error("Group contains tabs not owned by this task");
  }
  async function act(method, a, session, profile, assertLive = () => {}, expiresAt = Date.now() + 25000) {
    assertLive();
    const mutate = async operation => { assertLive(); return await operation(); };
    sessionId(session);
    if (!TOOLS.has(method)) throw Error("Unknown browser operation");
    if (!["observe", "control"].includes(profile)) throw Error("Unknown capability profile");
    if (profile === "observe" && !READONLY.has(method)) throw Error("Observe profile cannot mutate Chrome");
    if (!a || typeof a !== "object" || Array.isArray(a)) throw Error("arguments must be an object");
    const state = await readState();
    state.sessions[session] = {lastSeen: Date.now()};
    await save(state);
    if (method === "browser_status") return {connected: true, session, profile, extensionVersion: chrome.runtime.getManifest().version, availableTools: [...TOOLS].sort(), capabilities: {tabGroups: true, historyNavigation: true, pageScroll: true, nativeSelect: true, nativeCheck: true, formSubmit: true, trustedKeyboard: false, arbitraryScript: false, fileUpload: false, screenshot: false}, grantedOrigins: (await chrome.permissions.getAll()).origins || []};
    if (method === "browser_tabs") {
      if (a.scope !== undefined && !["owned", "all"].includes(a.scope)) throw Error("scope must be owned or all");
      const tabs = (await chrome.tabs.query({})).filter(t => !t.incognito && (a.scope === "all" || state.owners[t.id] === session));
      const groupIds = [...new Set(tabs.map(t => t.groupId).filter(id => id >= 0))];
      return {session, tabs: tabs.map(t => summarize(t, state.owners[t.id] === session)), groups: await Promise.all(groupIds.map(id => chrome.tabGroups.get(id)))};
    }
    if (method === "browser_open") {
      const url = safeUrl(a.url);
      const title = a.groupTitle === undefined ? `Claude ${session.slice(-12)}` : a.groupTitle;
      const options = groupOptions({title, color: a.color || "blue"});
      // Create inactive by default, never steal the user's focus implicitly.
      const properties = {url, active: a.active === true};
      if (a.windowId !== undefined) properties.windowId = integer(a.windowId);
      const tab = await mutate(() => chrome.tabs.create(properties));
      state.owners[tab.id] = session;
      await save(state); // Preserve ownership even if grouping fails after create.
      let group;
      for (const candidate of await chrome.tabGroups.query({windowId: tab.windowId, title})) {
        const members = await chrome.tabs.query({groupId: candidate.id});
        if (members.length && members.every(t => state.owners[t.id] === session)) { group = candidate.id; break; }
      }
      const groupId = await mutate(() => chrome.tabs.group({tabIds: [tab.id], ...(group === undefined ? {} : {groupId: group})}));
      await mutate(() => chrome.tabGroups.update(groupId, options));
      return summarize(await chrome.tabs.get(tab.id), true);
    }
    if (method === "browser_group") {
      if (!Array.isArray(a.tabIds) || !a.tabIds.length || a.tabIds.length > 50) throw Error("tabIds must contain 1–50 IDs");
      for (const id of a.tabIds) await owned(state, session, id);
      const options = groupOptions(a);
      if (a.groupId !== undefined) await ownedGroup(state, session, a.groupId);
      const groupId = await mutate(() => chrome.tabs.group({tabIds: a.tabIds, ...(a.groupId === undefined ? {} : {groupId: a.groupId})}));
      return await mutate(() => chrome.tabGroups.update(groupId, options));
    }
    if (method === "browser_group_update") {
      const options = groupOptions(a);
      await ownedGroup(state, session, a.groupId);
      return await mutate(() => chrome.tabGroups.update(a.groupId, options));
    }
    let tab = await owned(state, session, a.tabId);
    if (method === "browser_navigate") return summarize(await mutate(() => chrome.tabs.update(tab.id, {url: safeUrl(a.url)})), true);
    if (method === "browser_reload") { await mutate(() => chrome.tabs.reload(tab.id)); return {tabId: tab.id, dispatched: true}; }
    if (method === "browser_history") {
      if (!["back", "forward"].includes(a.direction)) throw Error("direction must be back or forward");
      await mutate(() => a.direction === "back" ? chrome.tabs.goBack(tab.id) : chrome.tabs.goForward(tab.id));
      return {tabId: tab.id, direction: a.direction, dispatched: true, verifyWith: "browser_tabs", retrySafe: false};
    }
    if (method === "browser_activate") {
      await mutate(() => chrome.tabs.update(tab.id, {active: true}));
      if (a.focusWindow === true) await mutate(() => chrome.windows.update(tab.windowId, {focused: true}));
      return summarize(await chrome.tabs.get(tab.id), true);
    }
    if (method === "browser_close") {
      await mutate(() => chrome.tabs.remove(tab.id));
      delete state.owners[tab.id];
      await save(state);
      return {tabId: tab.id, closed: true};
    }
    // Do not inspect the previous document while navigation is still pending.
    // A short cancellable wait also makes newly opened tabs useful to CLI agents.
    if (method === "browser_snapshot") {
      const until = Date.now() + 4000;
      while ((tab.status === "loading" || tab.pendingUrl) && Date.now() < until) {
        assertLive();
        await new Promise(resolve => setTimeout(resolve, 100));
        tab = await owned(state, session, a.tabId);
      }
      if (tab.status === "loading" || tab.pendingUrl) throw Error("Page is still loading. Observe browser_tabs until status is complete, then take a new snapshot and verify its URL.");
    }
    if (method !== "browser_snapshot" && (tab.status === "loading" || tab.pendingUrl)) throw Error("Page navigation is pending. Wait for loading to complete and take a fresh snapshot before acting.");
    safeUrl(tab.url); // No file://, chrome://, extensions, or privileged documents.
    if (method === "browser_fill" && (typeof a.value !== "string" || a.value.length > 10000)) throw Error("Fill value must be a string at most 10000 characters");
    if (method === "browser_select" && (typeof a.value !== "string" || a.value.length > 2000)) throw Error("Select value must be a string at most 2000 characters");
    if (method === "browser_check" && typeof a.checked !== "boolean") throw Error("checked must be boolean");
    if (method === "browser_scroll" && (!["up", "down", "left", "right"].includes(a.direction) || (a.amount !== undefined && (!Number.isInteger(a.amount) || a.amount < 1 || a.amount > 2000)))) throw Error("Scroll requires a direction and optional integer amount from 1 to 2000");
    if (method !== "browser_snapshot") {
      if (typeof a.snapshotId !== "string" || (method !== "browser_scroll" && typeof a.elementId !== "string") || (a.elementId !== undefined && typeof a.elementId !== "string")) throw Error("Use snapshotId and elementId from a fresh browser_snapshot; elementId is optional only for document scrolling");
    }
    let results;
    try {
      results = await mutate(() => chrome.scripting.executeScript({target: {tabId: tab.id}, func: pageOperation, args: [method, a, expiresAt, tab.url], world: "ISOLATED"}));
    } catch (error) {
      if (/permission|cannot access contents|cannot access a chrome|missing host/i.test(error.message)) throw Error(`${error.message}. For page access, click this extension on that tab, or use its Allow this site button; then take a fresh snapshot.`);
      throw error;
    }
    const result = results[0]?.result;
    if (!result) throw Error("No page result; the tab may have navigated");
    if (result.error) throw Error(result.error);
    return result;
  }
  async function adopt(session, tabId) {
    sessionId(session);
    const state = await readState();
    if (!Object.hasOwn(state.sessions, session)) throw Error("Task session has not connected yet. Run browser_status first.");
    const tab = await chrome.tabs.get(integer(tabId));
    if (tab.incognito) throw Error("Incognito unsupported");
    safeUrl(tab.url);
    state.owners[tabId] = session;
    await save(state);
    return {adopted: tabId, session};
  }
  return {act, adopt, readState};
}

// Fixed, audited DOM routine serialized by Chrome; arbitrary page JS is never accepted.
export function pageOperation(method, a, expiresAt = Date.now() + 25000, expectedUrl) {
  if (Date.now() >= expiresAt) return {error: "Browser request expired; take a fresh snapshot"};
  if (expectedUrl !== undefined && location.href !== expectedUrl) return {error: "Page changed during dispatch; take a fresh snapshot and verify its URL"};
  const visible = el => {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none";
  };
  const labelText = label => {
    if (!label) return "";
    if (!label.childNodes) return label.innerText || "";
    // A wrapping label contains the control too; option text is not its label.
    const read = node => {
      if (node.nodeType === 3) return node.textContent || "";
      if (node.nodeType !== 1) return "";
      if (["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(node.tagName)) return "";
      const style = getComputedStyle(node);
      if (style.display === "none" || style.visibility === "hidden") return "";
      if (node.tagName === "BR") return " ";
      const text = [...node.childNodes].map(read).join("");
      // Preserve rendered word boundaries without splitting adjacent inline text.
      return /^(block|flow-root|flex|grid|list-item|table(?:-.*)?)$/.test(style.display) ? ` ${text} ` : text;
    };
    return read(label).replace(/\s+/g, " ").trim();
  };
  const name = el => (el.getAttribute("aria-label") || labelText(el.labels?.[0]) || el.getAttribute("placeholder") || el.innerText || el.getAttribute("title") || "").trim().slice(0, 180);
  const disabled = el => Boolean(el.disabled || el.matches?.(":disabled") || el.closest?.("[inert]"));
  const options = el => [...el.options].slice(0, 100).map(option => ({value: option.value.length <= 2000 ? option.value : null, label: option.label.slice(0, 180), selected: option.selected, disabled: Boolean(option.disabled || option.parentElement?.disabled)}));
  // Attribute reads avoid named form controls shadowing action/method properties.
  // Bind the base URL too: a new <base> can change an unchanged relative action.
  const formIdentity = el => el.form ? [document.baseURI, ...["id", "action", "method", "target", "enctype", "novalidate"].map(attribute => el.form.getAttribute(attribute)), ...["formaction", "formmethod", "formtarget", "formenctype", "formnovalidate"].map(attribute => el.getAttribute(attribute)), ["BUTTON", "INPUT"].includes(el.tagName) && el.type === "submit" ? el.value : null] : [];
  const fingerprint = el => JSON.stringify([el.tagName, el.getAttribute("id"), el.getAttribute("name"), el.getAttribute("type"), el.getAttribute("role"), name(el), el.getAttribute("href"), el.tagName === "A" ? el.href : null, el.innerText?.slice(0, 160), formIdentity(el), el.tagName === "SELECT" ? [el.options.length, options(el)] : null, ["checkbox", "radio"].includes(el.type) ? [el.checked, el.indeterminate] : null]);
  const scrollState = () => ({x: globalThis.scrollX || 0, y: globalThis.scrollY || 0, width: globalThis.innerWidth || 0, height: globalThis.innerHeight || 0, documentWidth: document.documentElement?.scrollWidth || 0, documentHeight: document.documentElement?.scrollHeight || 0});
  if (method === "browser_snapshot") {
    const nodes = [...document.querySelectorAll("a[href],button,input,textarea,select,[role=button],[role=link],[contenteditable=true],[tabindex],[role=region]")].filter(visible).slice(0, 200);
    const id = crypto.randomUUID();
    let optionBudget = 200;
    const rows = nodes.map((el, index) => {
      const shownOptions = el.tagName === "SELECT" ? options(el).slice(0, optionBudget) : undefined;
      optionBudget -= shownOptions?.length || 0;
      return {elementId: `e${index + 1}`, tag: el.tagName.toLowerCase(), role: el.getAttribute("role"), type: el.getAttribute("type"), name: name(el), disabled: disabled(el), href: el.tagName === "A" ? el.href : undefined, formAvailable: Boolean(el.form), invalid: Boolean(el.willValidate && !el.validity.valid), checked: ["checkbox", "radio"].includes(el.type) ? Boolean(el.checked) : undefined, indeterminate: el.type === "checkbox" ? Boolean(el.indeterminate) : undefined, options: shownOptions, optionsTruncated: el.tagName === "SELECT" ? el.options.length > shownOptions.length : undefined, multiple: el.tagName === "SELECT" ? Boolean(el.multiple) : undefined};
    });
    globalThis.__claudeHarnessSnapshot = {id, nodes, fingerprints: nodes.map(fingerprint), optionValues: rows.map(row => row.options?.map(option => option.value).filter(value => value !== null)), url: location.href, created: Date.now()};
    // innerText excludes hidden inputs; input values, passwords and cookies are never read.
    return {snapshotId: id, url: location.href, title: document.title, text: (document.body?.innerText || "").slice(0, 20000), elements: rows, truncated: nodes.length >= 200, frame: "main", scroll: scrollState()};
  }
  const snap = globalThis.__claudeHarnessSnapshot;
  if (!snap || snap.id !== a.snapshotId || snap.url !== location.href || Date.now() - snap.created > 120000) return {error: "Snapshot is missing, stale or belongs to another navigation; take a fresh snapshot"};
  const match = /^e([1-9][0-9]*)$/.exec(a.elementId);
  const index = match ? Number(match[1]) - 1 : -1;
  const el = snap.nodes[index];
  if (!(method === "browser_scroll" && a.elementId === undefined) && (!el || !el.isConnected || !visible(el) || disabled(el) || fingerprint(el) !== snap.fingerprints[index])) return {error: "Element changed or is unavailable; take a fresh snapshot"};
  globalThis.__claudeHarnessSnapshot = null; // A snapshot authorizes one action only.
  if (method === "browser_scroll") {
    const amount = a.amount ?? 600;
    if (!Number.isInteger(amount) || amount < 1 || amount > 2000 || !["up", "down", "left", "right"].includes(a.direction)) return {error: "Invalid scroll direction or amount"};
    const horizontal = ["left", "right"].includes(a.direction);
    const delta = amount * (["up", "left"].includes(a.direction) ? -1 : 1);
    let target = el;
    if (target) {
      while (target && target !== document.body && target !== document.documentElement) {
        const style = getComputedStyle(target);
        if (horizontal ? target.scrollWidth > target.clientWidth && /auto|scroll/.test(style.overflowX) : target.scrollHeight > target.clientHeight && /auto|scroll/.test(style.overflowY)) break;
        target = target.parentElement;
      }
      if (!target || target === document.body || target === document.documentElement) return {error: "No scrollable container for this element; use document scrolling without elementId"};
    }
    const before = target ? {x: target.scrollLeft, y: target.scrollTop} : {x: globalThis.scrollX || 0, y: globalThis.scrollY || 0};
    (target || globalThis).scrollBy({left: horizontal ? delta : 0, top: horizontal ? 0 : delta, behavior: "instant"});
    const after = target ? {x: target.scrollLeft, y: target.scrollTop} : {x: globalThis.scrollX || 0, y: globalThis.scrollY || 0};
    return {dispatched: true, target: target ? "container" : "document", before, after, changed: before.x !== after.x || before.y !== after.y, verifyWith: "browser_snapshot", retrySafe: false};
  }
  if (method === "browser_click") {
    el.click();
    return {dispatched: true, verifyWith: "browser_snapshot", retrySafe: false};
  }
  if (method === "browser_fill") {
    if (!["INPUT", "TEXTAREA"].includes(el.tagName) || el.readOnly || (el.tagName === "INPUT" && !["text", "search", "email", "url", "tel", "number"].includes(el.type))) return {error: "Only ordinary writable text fields are supported; password, file and hidden inputs are excluded"};
    const proto = el.tagName === "INPUT" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, a.value);
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
    return {dispatched: true, characters: a.value.length, valueMatchesInput: el.value === a.value, verifyWith: "browser_snapshot", retrySafe: false};
  }
  if (method === "browser_select") {
    if (el.tagName !== "SELECT" || el.multiple) return {error: "Only native single-select controls are supported"};
    if (!snap.optionValues[index]?.includes(a.value)) return {error: "Select value was not exposed in the fresh snapshot; do not guess hidden or truncated options"};
    const choices = [...el.options].filter(option => option.value === a.value);
    if (choices.length !== 1 || choices[0].disabled || choices[0].parentElement?.disabled) return {error: "Choose one unambiguous enabled option value from the snapshot"};
    if (el.value === a.value) return {dispatched: false, changed: false, valueMatchesInput: true, verifyWith: "browser_snapshot"};
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(el, a.value);
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
    return {dispatched: true, valueMatchesInput: el.value === a.value, verifyWith: "browser_snapshot", retrySafe: false};
  }
  if (method === "browser_check") {
    if (el.tagName !== "INPUT" || !["checkbox", "radio"].includes(el.type) || typeof a.checked !== "boolean") return {error: "Expected a native checkbox/radio and boolean checked state"};
    if (el.type === "radio" && !a.checked) return {error: "Select another radio option instead of clearing a radio button"};
    if (el.checked === a.checked) return {dispatched: false, changed: false, checked: el.checked, indeterminate: Boolean(el.indeterminate), verifyWith: "browser_snapshot"};
    el.click(); // Native click activation preserves input/change events and app handlers.
    return {dispatched: true, checked: el.checked, matchesRequested: el.checked === a.checked && !el.indeterminate, verifyWith: "browser_snapshot", retrySafe: false};
  }
  if (method === "browser_submit") {
    const form = el.form;
    if (!form || !["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(el.tagName)) return {error: "This observed element has no associated form; use the actual submit control or desktop input"};
    const submitter = (el.tagName === "BUTTON" && el.type === "submit") || (el.tagName === "INPUT" && el.type === "submit") ? el : undefined;
    if (!submitter && (el.tagName === "BUTTON" || (el.tagName === "INPUT" && !["text", "search", "email", "url", "tel", "number", "checkbox", "radio"].includes(el.type)))) return {error: "Use an ordinary form field or an explicit submit button; password/file/reset/image controls are excluded"};
    let observed = null;
    const onSubmit = event => { observed = event; };
    form.addEventListener("submit", onSubmit, {capture: true});
    try { if (submitter) HTMLFormElement.prototype.requestSubmit.call(form, submitter); else HTMLFormElement.prototype.requestSubmit.call(form); }
    finally { form.removeEventListener("submit", onSubmit, {capture: true}); }
    return {dispatched: true, submitEventObserved: Boolean(observed), defaultPrevented: observed ? observed.defaultPrevented : null, verifyWith: "browser_snapshot", retrySafe: false};
  }
  return {error: "Unsupported page operation"};
}
