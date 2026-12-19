import {makeController, READONLY} from "./core.mjs";
const controller = makeController(chrome);
let port = null;
let serial = Promise.resolve();
let connectionError = "Not connected";
const requests = new Map();
function queue(action) {
  const result = serial.then(action);
  serial = result.catch(() => {});
  return result;
}
function connect() {
  if (port) return;
  const current = chrome.runtime.connectNative("com.victron.claude_harness");
  port = current;
  connectionError = "";
  current.onMessage.addListener(message => {
    if (message.kind === "hello") return;
    // Cancellation bypasses the task queue, so queued work can never run after
    // its CLI caller disconnects or its native-host deadline has expired.
    if (message.kind === "cancel") { const request = requests.get(message.id); if (request) request.cancelled = true; return; }
    const request = {cancelled: false, expiresAt: message.expiresAt};
    requests.set(message.id, request);
    const assertLive = () => {
      if (request.cancelled || port !== current || !Number.isFinite(request.expiresAt) || Date.now() >= request.expiresAt) throw Error("Browser request expired or was cancelled; observe before retry");
    };
    void queue(async () => {
      let reply;
      try {
        reply = {id: message.id, result: await controller.act(message.method, message.arguments || {}, message.session, message.profile, assertLive, request.expiresAt)};
      } catch (error) {
        reply = {id: message.id, error: String(error.message), retrySafe: READONLY.has(message.method)};
      }
      try { current.postMessage(reply); } catch (_) { /* Host closed; mutations must not be replayed. */ }
      requests.delete(message.id);
    });
  });
  current.onDisconnect.addListener(() => {
    connectionError = chrome.runtime.lastError?.message || "Native host disconnected";
    if (port === current) port = null;
    for (const request of requests.values()) request.cancelled = true;
    chrome.action.setBadgeText({text: "!"});
    chrome.action.setBadgeBackgroundColor({color: "#a82d32"});
  });
  chrome.action.setBadgeText({text: ""});
}
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  // Only this exact trusted popup is allowed to grant adoption or connect.
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("popup.html")) return false;
  queue(async () => {
    if (message.kind === "connect") { connect(); return {connected: Boolean(port), error: connectionError}; }
    if (message.kind === "status") return {connected: Boolean(port), error: connectionError, state: await controller.readState()};
    if (message.kind === "adopt") {
      const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
      if (!tab) throw Error("No active tab");
      return await controller.adopt(message.session, tab.id);
    }
    throw Error("Unknown popup operation");
  }).then(result => respond({result}), error => respond({error: error.message}));
  return true;
});
chrome.tabs.onRemoved.addListener(tabId => queue(async () => {
  const state = await controller.readState();
  delete state.owners[tabId];
  await chrome.storage.session.set({harness: state});
}));
chrome.runtime.onInstalled.addListener(() => { connect(); chrome.alarms.create("bridge-reconnect", {periodInMinutes: 1}); });
chrome.runtime.onStartup.addListener(() => { connect(); chrome.alarms.create("bridge-reconnect", {periodInMinutes: 1}); });
chrome.alarms.onAlarm.addListener(alarm => { if (alarm.name === "bridge-reconnect" && !port) connect(); });
connect();
