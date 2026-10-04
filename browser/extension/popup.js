const $ = id => document.getElementById(id);
const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
let origin = null;
try { const url = new URL(tab?.url); if (["https:", "http:"].includes(url.protocol)) origin = `${url.origin}/*`; } catch (_) {}
$("site").textContent = origin || "This page does not support site access.";
$("allow").disabled = $("revoke").disabled = !origin;
async function send(message) {
  const response = await chrome.runtime.sendMessage(message);
  if (response.error) throw Error(response.error);
  return response.result;
}
async function refresh() {
  const status = await send({kind: "status"});
  $("status").textContent = status.connected ? "Local bridge connected" : status.error;
  const selected = $("session").value;
  $("session").replaceChildren();
  for (const [id] of Object.entries(status.state.sessions).filter(([id]) => id !== "diagnostic").sort((a,b) => b[1].lastSeen - a[1].lastSeen).slice(0, 20)) {
    const option = document.createElement("option"); option.value = id; option.textContent = id; $("session").append(option);
  }
  if (selected) $("session").value = selected;
  $("adopt").disabled = !$("session").value || !origin;
}
function report(action) { return async () => { try { await action(); } catch (error) { $("status").textContent = error.message; } }; }
$("connect").onclick = report(async () => { await send({kind:"connect"}); await refresh(); });
$("adopt").onclick = report(async () => { const result = await send({kind:"adopt",session:$("session").value}); $("status").textContent = `Tab ${result.adopted} belongs to ${result.session}`; });
$("allow").onclick = report(async () => { const granted = await chrome.permissions.request({origins:[origin]}); $("status").textContent = granted ? `Site access granted: ${origin}` : "Site access was not granted"; });
$("revoke").onclick = report(async () => { await chrome.permissions.remove({origins:[origin]}); $("status").textContent = "Saved site access removed. Temporary activeTab access lasts until navigation to another origin or tab close."; });
await refresh();
