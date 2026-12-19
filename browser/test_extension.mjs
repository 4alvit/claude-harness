import assert from "node:assert/strict";
import {makeController, safeUrl, sessionId, pageOperation, TOOLS} from "./extension/core.mjs";

function fixture() {
  let state = {};
  let nextTab = 10, nextGroup = 100;
  const tabs = new Map([[1, {id: 1, windowId: 1, groupId: -1, title: "Personal tab", url: "https://personal.test", incognito: false}]]);
  const groups = new Map();
  const events = [];
  const chrome = {
    storage: {session: {get: async () => structuredClone(state), set: async next => {state = structuredClone(next);}}},
    runtime: {getManifest: () => ({version: "1.2.0"})},
    permissions: {getAll: async () => ({origins: []})},
    tabs: {
      get: async id => { if (!tabs.has(id)) throw Error("No tab"); return {...tabs.get(id)}; },
      query: async query => [...tabs.values()].filter(t => Object.entries(query).every(([key, value]) => t[key] === value)).map(t => ({...t})),
      create: async props => { const tab = {id: nextTab++, windowId: 1, groupId: -1, title: "New", incognito: false, ...props}; tabs.set(tab.id, tab); events.push(["create", props]); return {...tab}; },
      update: async (id, props) => { Object.assign(tabs.get(id), props); events.push(["update", id, props]); return {...tabs.get(id)}; },
      remove: async id => { tabs.delete(id); events.push(["remove", id]); },
      reload: async id => { events.push(["reload", id]); },
      goBack: async id => { events.push(["back", id]); },
      goForward: async id => { events.push(["forward", id]); },
      group: async ({tabIds, groupId}) => { const id = groupId ?? nextGroup++; if (!groups.has(id)) groups.set(id, {id, windowId: tabs.get(tabIds[0]).windowId}); for (const tabId of tabIds) tabs.get(tabId).groupId = id; events.push(["group", tabIds]); return id; },
    },
    tabGroups: {
      query: async query => [...groups.values()].filter(g => Object.entries(query).every(([key,value]) => g[key] === value)),
      update: async (id, properties) => { Object.assign(groups.get(id), properties); events.push(["group_update", id]); return {...groups.get(id)}; },
      get: async id => ({...groups.get(id)}),
    },
    windows: {update: async (...args) => {events.push(["window", ...args]);}},
    scripting: {executeScript: async args => {events.push(["script", args]); return [{result:{snapshotId: "snapshot-test"}}];}},
  };
  const controller = makeController(chrome);
  const act = (method, args = {}, session = "task-a", profile = "control") => controller.act(method, args, session, profile);
  return {act, controller, tabs, groups, events, chrome};
}

for (const url of ["javascript:alert(1)", "file:///tmp/file", "chrome://settings", "https://u:p@example.com", "data:text/html,abc"]) assert.throws(() => safeUrl(url));
assert.equal(safeUrl("https://example.com"), "https://example.com/");
assert.throws(() => sessionId("../other"));
assert.throws(() => sessionId("__proto__"));

const f = fixture();
const status = await f.act("browser_status");
assert.equal(status.extensionVersion, "1.2.0");
assert.deepEqual(status.availableTools, [...TOOLS].sort((a, b) => a.localeCompare(b)));
assert.equal(status.capabilities.formSubmit, true);
assert.equal(status.capabilities.trustedKeyboard, false);
assert.equal(status.capabilities.interactiveSnapshot, true);
assert.equal(status.capabilities.autocompleteReadiness, true);
await assert.rejects(f.act("browser_close", {tabId:1}), /not owned/);
await assert.rejects(f.act("browser_open", {url:"https://example.com"}, "task-a", "observe"), /Observe/);
assert.equal(f.events.length, 0, "denials occur before UI mutations");
const first = await f.act("browser_open", {url:"https://example.com", groupTitle:"📚 Research", color:"cyan"});
assert.equal(first.owned, true);
assert.equal(first.active, false);
const second = await f.act("browser_open", {url:"https://example.org", groupTitle:"📚 Research", color:"cyan"});
assert.equal(second.groupId, first.groupId, "same-task tabs reuse named group");
assert.equal(f.groups.get(first.groupId).color, "cyan");
await f.act("browser_history", {tabId:first.id,direction:"back"});
assert.deepEqual(f.events.at(-1), ["back",first.id]);
await f.act("browser_history", {tabId:first.id,direction:"forward"});
assert.deepEqual(f.events.at(-1), ["forward",first.id]);
await assert.rejects(f.act("browser_history", {tabId:1,direction:"back"}), /not owned/);
for (const method of ["browser_history", "browser_scroll", "browser_select", "browser_check", "browser_submit"]) {
  await assert.rejects(f.act(method, {tabId:first.id}, "task-a", "observe"), /Observe/);
}
const beforePending = f.events.length;
f.tabs.get(first.id).pendingUrl = "https://example.org";
await assert.rejects(f.act("browser_check", {tabId:first.id,snapshotId:"old",elementId:"e1",checked:true}), /navigation is pending/);
assert.equal(f.events.length, beforePending, "pending navigation blocks page execution");
delete f.tabs.get(first.id).pendingUrl;
assert.equal((await f.act("browser_tabs")).tabs.length, 2);
assert.equal((await f.act("browser_tabs", {scope:"all"})).tabs.length, 3);
assert.equal((await f.act("browser_tabs", {}, "task-b")).tabs.length, 0);
await assert.rejects(f.act("browser_navigate", {tabId:first.id,url:"https://example.net"}, "task-b"), /not owned/);
await assert.rejects(f.act("browser_group", {tabIds:[first.id,1]}), /not owned/);
const before = f.events.length;
await assert.rejects(f.act("browser_group_update", {groupId:first.groupId,color:"black"}), /Unknown group color/);
assert.equal(f.events.length, before);
await f.act("browser_group_update", {groupId:first.groupId,title:"Finished",collapsed:true});
assert.equal(f.groups.get(first.groupId).collapsed, true);
f.tabs.get(1).groupId = first.groupId;
await assert.rejects(f.act("browser_group_update", {groupId:first.groupId,title:"oops"}), /not owned/);
f.tabs.get(1).groupId = -1;
await f.act("browser_status", {}, "task-b");
await f.controller.adopt("task-b", first.id);
await assert.rejects(f.act("browser_close", {tabId:first.id}), /not owned/);
await f.act("browser_navigate", {tabId:first.id,url:"https://example.net"}, "task-b");
assert.equal(f.tabs.get(first.id).url, "https://example.net/");
await f.act("browser_snapshot", {tabId:first.id}, "task-b", "observe");
assert.equal(f.events.at(-1)[0], "script");
await f.act("browser_activate", {tabId:first.id,focusWindow:true}, "task-b");
assert.equal(f.events.at(-1)[0], "window");
await f.act("browser_close", {tabId:first.id}, "task-b");
assert.equal(f.tabs.has(first.id), false);
assert.equal(f.tabs.has(1), true, "personal tab remains untouched");

const cancel = fixture();
let cancelled = false;
const check = () => {if (cancelled) throw Error("cancelled");};
const create = cancel.chrome.tabs.create;
cancel.chrome.tabs.create = async props => {const tab = await create(props); cancelled = true; return tab;};
await assert.rejects(cancel.controller.act("browser_open", {url:"https://example.com"}, "task", "control", check), /cancelled/);
assert.equal(cancel.events.length, 1, "cancellation after create prevents later group mutations");
assert.equal((await cancel.controller.readState()).owners[10], "task", "partial new tab ownership retained for recovery");
assert.equal(pageOperation("browser_click", {}, Date.now()-1).error.includes("expired"), true);

// Readiness retries only snapshots, remains bounded and obeys cancellation.
const ready = fixture();
const readyTab = await ready.act("browser_open", {url:"https://fixture.test"});
const scripts = [];
let polls = 0, neverReady = false, cancelRead = false;
ready.chrome.scripting.executeScript = async request => {
  scripts.push(request.args);
  const [method, args] = request.args;
  if (method === "browser_fill") return [{result:{dispatched:true, _readinessToken:"private-token"}}];
  assert.equal(request.world, "ISOLATED");
  if (args._readinessToken) {
    polls++;
    if (cancelRead) cancelled = true;
    const status = args._readinessTimeout ? "timeout" : neverReady || polls < 3 ? "waiting" : "ready";
    return [{result:{...(status === "waiting" ? {} : {snapshotId:"ready-snapshot"}), readiness:{condition:"autocomplete_options",status}}}];
  }
  return [{result:{snapshotId:"plain-snapshot",readiness:{condition:null,status:"not_applicable"}}}];
};
const fillArgs = {tabId:readyTab.id,snapshotId:"observed",elementId:"e1",value:"query"};
assert(!Object.hasOwn(await ready.act("browser_fill", fillArgs), "_readinessToken"));
const readyResult = await ready.act("browser_snapshot", {tabId:readyTab.id,mode:"interactive"});
assert.equal(readyResult.readiness.status, "ready");
assert(readyResult.readiness.waitedMs >= 25);
assert.equal(scripts.filter(args => args[0] === "browser_fill").length, 1, "observation never replays fill");
const plain = await ready.act("browser_snapshot", {tabId:readyTab.id});
assert.equal(plain.readiness.status, "not_applicable"); assert.equal(plain.readiness.waitedMs, 0);
await ready.act("browser_fill", fillArgs); neverReady = true;
const timeoutResult = await ready.act("browser_snapshot", {tabId:readyTab.id});
assert.equal(timeoutResult.readiness.status, "timeout");
assert(timeoutResult.readiness.waitedMs >= 200 && timeoutResult.readiness.waitedMs < 3000);
assert(scripts.filter(args => args[0] === "browser_snapshot").length < 20, "bounded polling must terminate");
await ready.act("browser_fill", fillArgs); cancelRead = true; cancelled = false;
const beforeCancel = scripts.length;
await assert.rejects(ready.controller.act("browser_snapshot", {tabId:readyTab.id}, "task-a", "control", check), /cancelled/);
assert.equal(scripts.length, beforeCancel + 1, "cancelled wait performs no further page evaluation");
cancelRead = false; neverReady = false;
assert.equal((await ready.act("browser_snapshot", {tabId:readyTab.id})).readiness.status, "ready", "read-only cancellation preserves pending readiness");
await assert.rejects(ready.act("browser_snapshot", {tabId:readyTab.id,mode:"invalid"}), /mode/);

// DOM fingerprint regression: same node reused with a different field label.
const input = {tagName:"INPUT", type:"text", labels:[{innerText:"Old purpose"}], innerText:"", disabled:false, readOnly:false, isConnected:true,
  getBoundingClientRect:()=>({width:100,height:20}),getAttribute:key=>({type:"text"}[key] || null)};
globalThis.document = {querySelectorAll:()=>[input],body:{innerText:"Form"},title:"Fixture"};
globalThis.location = {href:"https://example.com"};
globalThis.getComputedStyle = ()=>({display:"block",visibility:"visible"});
const snap = pageOperation("browser_snapshot", {});
input.labels[0].innerText = "New purpose";
assert.match(pageOperation("browser_fill", {snapshotId:snap.snapshotId,elementId:"e1",value:"x"}).error, /changed/);
console.log("Chrome controller: ownership, adoption, group integrity, URL/profile restrictions and DOM dispatch passed");
