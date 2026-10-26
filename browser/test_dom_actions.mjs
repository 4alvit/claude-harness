/* DOM-shaped fixtures exercise observable action contracts without opening Chrome. */
import assert from "node:assert/strict";
import {pageOperation} from "./extension/core.mjs";

class Element extends EventTarget {
  constructor(tag, type = "") {
    super();
    Object.assign(this, {tagName: tag, type, disabled: false, readOnly: false, isConnected: true, innerText: "", labels: [], attrs: {}, willValidate: false, parentElement: null, clickCount: 0});
  }
  getAttribute(name) { return name === "type" ? this.type : this.attrs[name] ?? null; }
  getBoundingClientRect() { const top = Math.max(0, nodes.indexOf(this)) * 30; return this.rect || {left:0,top,right:100,bottom:top+20,width:100,height:20}; }
  matches() { return Boolean(this.disabledAncestor); }
  closest(selector) {
    if (selector.includes('[contenteditable]') && this.attrs.contenteditable !== undefined) return this;
    return selector.includes('[inert]') ? this.inertAncestor || null : selector.startsWith('form,dialog') ? this.scope || null : null;
  }
  contains(other) { return other === this; }
  click() { this.clickCount++; }
}
class Input extends Element {
  constructor(type = "text") { super("INPUT", type); this._value = ""; this.checked = false; this.indeterminate = false; }
  get value() { return this._value; }
  set value(value) { this._value = String(value); }
  click() {
    super.click();
    if (this.type === "checkbox") this.checked = !this.checked;
    if (this.type === "radio") this.checked = true;
    this.indeterminate = false;
    this.dispatchEvent(new Event("input")); this.dispatchEvent(new Event("change"));
  }
}
class Select extends Element {
  constructor() {
    super("SELECT"); this.multiple = false;
    this.options = [{value:"direct",label:"Direct HTTPS",selected:true,disabled:false}, {value:"access",label:"Cloudflare Access",selected:false,disabled:false}, {value:"disabled",label:"Unavailable",selected:false,disabled:true}];
  }
  get value() { return this.options.find(option => option.selected)?.value || ""; }
  set value(value) { for (const option of this.options) option.selected = option.value === value; }
}
class Form extends EventTarget {
  constructor() { super(); this.action = "https://fixture.test/save"; this.method = "post"; this.noValidate = false; this.valid = true; this.calls = []; }
  getAttribute(name) { return name === "id" ? "settings" : this.attrs?.[name] ?? ({action:this.action,method:this.method,target:this.target,enctype:this.enctype,novalidate:this.noValidate ? "" : null}[name] ?? null); }
  requestSubmit(submitter) {
    this.calls.push(submitter);
    if (!this.valid && !this.noValidate && !submitter?.formNoValidate) return;
    const event = new Event("submit", {cancelable: true});
    Object.defineProperty(event, "submitter", {value: submitter || null});
    this.dispatchEvent(event);
  }
}
globalThis.HTMLInputElement = Input;
globalThis.HTMLTextAreaElement = Input;
globalThis.HTMLSelectElement = Select;
globalThis.HTMLFormElement = Form;
globalThis.location = {href: "https://fixture.test/"};
globalThis.scrollX = 0; globalThis.scrollY = 0;
globalThis.innerWidth = 800; globalThis.innerHeight = 600;
globalThis.scrollBy = ({left,top}) => {globalThis.scrollX = Math.max(0,globalThis.scrollX+left); globalThis.scrollY = Math.max(0,globalThis.scrollY+top);};
globalThis.getComputedStyle = el => ({display:el.display || "block",visibility:el.visibility || "visible",overflowX:el.overflowX || "visible",overflowY:el.overflowY || "visible"});
let nodes = [];
globalThis.document = {
  title:"Local fixture",body:{innerText:"Public form text"},documentElement:{scrollWidth:1200,scrollHeight:3000},querySelectorAll:()=>nodes,
  createTreeWalker: root => {let index = 0; return {nextNode: () => (root.textNodes || [])[index++] || null};},
  createRange: () => {let node; return {selectNodeContents: value => {node = value;}, getClientRects: () => [node.rect || node.parentElement.getBoundingClientRect()]};},
  elementFromPoint: (x, y) => nodes.find(el => {const r = el.getBoundingClientRect(); return x >= r.left && x < r.right && y >= r.top && y < r.bottom;}),
};
const snapshot = () => pageOperation("browser_snapshot", {});
function action(method, element, extra = {}) {
  const snap = snapshot();
  const args = {snapshotId:snap.snapshotId,...extra};
  if (element) args.elementId = `e${nodes.indexOf(element)+1}`;
  return pageOperation(method, args);
}

const input = new Input(); input.labels = [{innerText:"Name"}];
const secret = new Input("password"); secret.value = "TEST_SECRET_DO_NOT_EXPOSE";
const select = new Select(); select.labels = [{innerText:"Connection mode"}];
const checkbox = new Input("checkbox"); checkbox.labels = [{innerText:"Enable gateway"}];
const radio = new Input("radio");
nodes = [input, secret, select, checkbox, radio];
const initial = snapshot();
assert.equal(JSON.stringify(initial).includes(secret.value), false, "password values never leave the DOM");
assert.equal(initial.elements[2].options[1].label, "Cloudflare Access");
assert.equal(initial.elements[3].checked, false);
assert.equal(initial.scroll.documentHeight, 3000);

const textNode = textContent => ({nodeType:3,textContent});
const labelNode = (tagName, childNodes = [], display = "inline", visibility = "visible") => ({nodeType:1,tagName,childNodes,display,visibility});
const labelCases = [
  ["line break", [textNode("First"), labelNode("BR"), textNode("Name")], "First Name"],
  ["block boundary", [textNode("First"), labelNode("DIV", [textNode("Name")], "block"), textNode("Suffix")], "First Name Suffix"],
  ["adjacent inline text", [labelNode("SPAN", [textNode("First")]), labelNode("SPAN", [textNode("Name")])], "FirstName"],
  ["authored inline whitespace", [textNode("  First\n"), labelNode("SPAN", [textNode("  Name  ")])], "First Name"],
  ["inline containers", [textNode("First"), labelNode("SPAN", [textNode("Name")], "inline-block"), labelNode("SPAN", [textNode("Suffix")], "contents")], "FirstNameSuffix"],
  ["hidden breaks and blocks", [textNode("First"), labelNode("BR", [], "none"), labelNode("DIV", [textNode("hidden")], "block", "hidden"), textNode("Name")], "FirstName"],
  ["nested controls", [
    textNode("Connection"), labelNode("BR"), textNode("mode"),
    labelNode("SPAN", [
      labelNode("SELECT", [labelNode("OPTION", [textNode("Direct HTTPS")]), labelNode("OPTION", [textNode("Cloudflare Access")])]),
      labelNode("TEXTAREA", [textNode("private draft")]),
      labelNode("BUTTON", [textNode("Change setting")]),
      labelNode("INPUT", [textNode("private value")]),
    ]),
  ], "Connection mode"],
];
for (const display of ["flow-root", "flex", "grid", "list-item", "table", "table-row", "table-cell"]) {
  labelCases.push([`${display} boundary`, [textNode("First"), labelNode("SPAN", [textNode("Name")], display), textNode("Suffix")], "First Name Suffix"]);
}
for (const [description, children, expected] of labelCases) {
  input.labels = [labelNode("LABEL", children)];
  assert.equal(snapshot().elements[0].name, expected, description);
}
const labelBreak = labelNode("BR");
input.labels = [labelNode("LABEL", [textNode("First"), labelBreak, textNode("Name")])];
const labelSnapshot = snapshot();
labelBreak.display = "none";
assert.match(pageOperation("browser_fill", {snapshotId:labelSnapshot.snapshotId,elementId:"e1",value:"unexpected"}).error, /changed/, "a changed rendered label must invalidate the old target");
assert.equal(input.value, "", "stale label rejection must happen before changing the control");
input.labels = [{innerText:"Name"}];

assert.equal(action("browser_fill", input, {value:"ordinary text"}).valueMatchesInput, true);
assert.equal(input.value, "ordinary text");
assert.match(action("browser_fill", secret, {value:"new"}).error, /not supported/);
let changes = 0;
select.addEventListener("change", () => changes++);
assert.equal(action("browser_select", select, {value:"access"}).valueMatchesInput, true);
assert.equal(select.value, "access"); assert.equal(changes, 1);
assert.equal(action("browser_select", select, {value:"access"}).dispatched, false);
assert.equal(changes, 1, "idempotent selection must not fire another action");
assert.match(action("browser_select", select, {value:"disabled"}).error, /enabled/);
assert.match(action("browser_select", select, {value:"unknown"}).error, /not exposed/);
select.multiple = true;
assert.match(action("browser_select", select, {value:"direct"}).error, /not supported/);
select.multiple = false;
const staleOptions = snapshot();
select.options[0].label = "A different option";
assert.match(pageOperation("browser_select", {snapshotId:staleOptions.snapshotId,elementId:"e3",value:"direct"}).error, /changed/);

assert.equal(action("browser_check", checkbox, {checked:true}).matchesRequested, true);
assert.equal(checkbox.clickCount, 1);
assert.equal(action("browser_check", checkbox, {checked:true}).dispatched, false);
assert.equal(checkbox.clickCount, 1, "matching state must never toggle a checkbox");
assert.equal(action("browser_check", checkbox, {checked:false}).matchesRequested, true);
assert.match(action("browser_check", radio, {checked:false}).error, /another radio/);
assert.equal(action("browser_check", radio, {checked:true}).checked, true);
checkbox.disabledAncestor = true;
assert.equal(snapshot().elements[3].disabled, true);
assert.match(action("browser_check", checkbox, {checked:true}).error, /unavailable/);
checkbox.disabledAncestor = false;

const scrollSnapshot = snapshot();
let result = pageOperation("browser_scroll", {snapshotId:scrollSnapshot.snapshotId,direction:"down",amount:500});
assert.equal(result.after.y, 500); assert.equal(result.changed, true);
assert.match(pageOperation("browser_scroll", {snapshotId:scrollSnapshot.snapshotId,direction:"down",amount:500}).error, /Snapshot/);
assert.equal(action("browser_scroll", null, {direction:"up",amount:500}).after.y, 0);
assert.equal(action("browser_scroll", null, {direction:"up",amount:500}).changed, false);
assert.match(action("browser_scroll", null, {direction:"down",amount:0}).error, /Invalid/);
const container = new Element("DIV");
Object.assign(container, {scrollWidth:200,clientWidth:200,scrollHeight:500,clientHeight:100,scrollTop:0,scrollLeft:0,overflowY:"auto",scrollBy({left,top}){this.scrollTop += top; this.scrollLeft += left;}});
input.parentElement = container;
assert.equal(action("browser_scroll", input, {direction:"down",amount:50}).after.y, 50);
input.parentElement = null;
assert.match(action("browser_scroll", input, {direction:"down"}).error, /not supported/);

assert.match(action("browser_submit", input).error, /not supported/);
const form = new Form(); input.form = form;
const button = new Element("BUTTON", "submit"); button.form = form; button.innerText = "Save";
nodes.push(button);
let observedSubmitter;
form.addEventListener("submit", event => {observedSubmitter = event.submitter; event.preventDefault();});
// Form controls can shadow named instance properties; use the native prototype.
form.requestSubmit = () => {throw Error("shadowed method must not be invoked");};
result = action("browser_submit", button);
assert.equal(result.submitEventObserved, true); assert.equal(result.defaultPrevented, true);
assert.equal(observedSubmitter, button); assert.equal(form.calls.at(-1), button);
result = action("browser_submit", input);
assert.equal(result.submitEventObserved, true); assert.equal(form.calls.at(-1), undefined);
form.valid = false;
assert.equal(action("browser_submit", button).submitEventObserved, false, "requestSubmit preserves native validation");
button.formNoValidate = true;
assert.equal(action("browser_submit", button).submitEventObserved, true);
const changedForm = snapshot(); form.action = "https://fixture.test/different";
assert.match(pageOperation("browser_submit", {snapshotId:changedForm.snapshotId,elementId:"e1"}).error, /changed/);
for (const attribute of ["target", "enctype"]) {
  const stale = snapshot(); form[attribute] = `new-${attribute}`;
  assert.match(pageOperation("browser_submit", {snapshotId:stale.snapshotId,elementId:"e6"}).error, /changed/, `changed form ${attribute} must invalidate submission`);
}
for (const attribute of ["formaction", "formmethod", "formtarget", "formenctype", "formnovalidate"]) {
  const stale = snapshot(); button.attrs[attribute] = `new-${attribute}`;
  assert.match(pageOperation("browser_submit", {snapshotId:stale.snapshotId,elementId:"e6"}).error, /changed/, `changed submitter ${attribute} must invalidate submission`);
}
button.value = "save";
const staleSubmitValue = snapshot(); button.value = "delete";
assert.match(pageOperation("browser_submit", {snapshotId:staleSubmitValue.snapshotId,elementId:"e6"}).error, /changed/, "changed submitter value must never dispatch another action");
form.action = {tagName:"INPUT",value:"shadowed"}; form.attrs = {action:"https://fixture.test/save"};
const shadowedAction = snapshot(); form.attrs.action = "https://fixture.test/delete";
assert.match(pageOperation("browser_submit", {snapshotId:shadowedAction.snapshotId,elementId:"e1"}).error, /changed/, "named controls must not hide a changed action attribute");
const link = new Element("A"); link.attrs.href = "./next"; link.href = "https://fixture.test/next"; nodes.push(link);
const relativeLink = snapshot(); link.href = "https://different.test/next";
assert.match(pageOperation("browser_click", {snapshotId:relativeLink.snapshotId,elementId:"e7"}).error, /changed/, "a changed resolved URL must invalidate an unchanged href attribute");
assert.match(pageOperation("browser_snapshot", {}, Date.now()+1000, "https://wrong.test/").error, /changed during dispatch/);

// Type-compatible operations remain tied to this snapshot, not model claims.
let current = snapshot();
assert(current.elements[0].supportedOperations.includes("browser_fill"));
assert(!current.elements[1].supportedOperations.includes("browser_fill"));
assert(!current.elements[3].supportedOperations.includes("browser_fill"));
assert(current.elements[3].supportedOperations.includes("browser_check"));
input.readOnly = true;
assert.match(pageOperation("browser_fill", {snapshotId:current.snapshotId,elementId:"e1",value:"wrong"}).error, /changed/);
assert(!snapshot().elements[0].supportedOperations.includes("browser_fill"));
input.readOnly = false;

// A full snapshot may inspect an offscreen control but cannot activate it.
link.rect = {left:0,top:900,right:100,bottom:920,width:100,height:20};
current = snapshot();
assert(current.elements.some(row => row.elementId === "e7"));
assert.match(pageOperation("browser_click", {snapshotId:current.snapshotId,elementId:"e7"}).error, /outside the viewport/);
assert(!pageOperation("browser_snapshot", {mode:"interactive"}).elements.some(row => row.elementId === "e7"));
delete link.rect;
const hitTest = document.elementFromPoint;
current = snapshot();
document.elementFromPoint = () => new Element("DIV");
assert.match(pageOperation("browser_click", {snapshotId:current.snapshotId,elementId:"e7"}).error, /covered/);
document.elementFromPoint = hitTest;

// Nearby context changes invalidate the target without exporting private text.
const scope = new Element("FORM"), contextText = {textContent:"Account Alice",parentElement:scope};
scope.textNodes = [contextText]; input.scope = scope;
current = snapshot(); contextText.textContent = "Account Bob";
assert.match(pageOperation("browser_fill", {snapshotId:current.snapshotId,elementId:"e1",value:"wrong"}).error, /context changed/);
assert.equal(JSON.stringify(snapshot()).includes("Account Bob"), false);
input.scope = null;

scope.textNodes[0].textContent = "x".repeat(21000); input.scope = scope;
current = snapshot();
assert.equal(current.elements[0].contextTruncated, true);
assert.deepEqual(current.elements[0].supportedOperations, []);
assert.match(pageOperation("browser_fill", {snapshotId:current.snapshotId,elementId:"e1",value:"wrong"}).error, /context is too large/);
scope.textNodes[0].textContent = "Complete context";
current = snapshot();
const createWalker = document.createTreeWalker, now = Date.now;
const deadline = now() + 1000; let clock = deadline - 100;
Date.now = () => clock;
document.createTreeWalker = root => {clock = deadline + 1; return createWalker(root);};
try {
  assert.match(pageOperation("browser_fill", {snapshotId:current.snapshotId,elementId:"e1",value:"wrong"}, deadline).error, /expired before input/);
} finally { Date.now = now; document.createTreeWalker = createWalker; }
input.scope = null;

// Compact text is bounded; full reading keeps the original page text.
const visibleParagraph = new Element("P"), offscreenParagraph = new Element("P");
offscreenParagraph.rect = {left:0,top:900,right:100,bottom:920,width:100,height:20};
document.body.textNodes = [{textContent:"Visible copy",parentElement:visibleParagraph},{textContent:"Offscreen copy",parentElement:offscreenParagraph}];
assert.equal(pageOperation("browser_snapshot", {mode:"interactive"}).text, "Visible copy");
assert.equal(snapshot().text, "Public form text");
document.body.textNodes[0].textContent = "x".repeat(7000);
const compact = pageOperation("browser_snapshot", {mode:"interactive"});
assert.equal(compact.text.length, 6000); assert.equal(compact.textTruncated, true);
assert.match(pageOperation("browser_snapshot", {mode:"unexpected"}).error, /mode/);

const editable = new Element("DIV"); editable.attrs.contenteditable = "true"; editable.innerText = "PRIVATE_EDITABLE_CANARY";
nodes.push(editable);
document.body.textNodes = [{textContent:editable.innerText,parentElement:editable}];
assert.equal(JSON.stringify(pageOperation("browser_snapshot", {mode:"interactive"})).includes(editable.innerText), false, "editable contents must not leak through a target name");
const editorRegion = new Element("DIV"); editorRegion.attrs.role = "region";
editorRegion.innerText = `Editor ${editable.innerText}`; editorRegion.querySelector = () => editable;
editorRegion.textNodes = [{textContent:"Editor",parentElement:editorRegion}, {textContent:editable.innerText,parentElement:editable}];
nodes.push(editorRegion);
assert.equal(JSON.stringify(pageOperation("browser_snapshot", {mode:"interactive"})).includes(editable.innerText), false, "editable contents must not leak through an ancestor target name");
assert.equal(pageOperation("browser_snapshot", {mode:"interactive"}).elements.at(-1).name, "Editor");

const unavailableSelect = new Select(); unavailableSelect.options = [{value:"x",label:"Unavailable",disabled:true}];
nodes.push(unavailableSelect);
assert(!snapshot().elements.at(-1).supportedOperations.includes("browser_select"));
unavailableSelect.options = [{value:"x",label:"Duplicate A"},{value:"x",label:"Duplicate B"}];
assert(!snapshot().elements.at(-1).supportedOperations.includes("browser_select"));
unavailableSelect.options = [];
assert(!snapshot().elements.at(-1).supportedOperations.includes("browser_select"));

console.log("DOM action contracts: select, check, scroll, form submission, navigation and stale/secret guards passed");
