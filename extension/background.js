const api = globalThis.browser || chrome;
let port, policy = {}, retry, timer;
const family = /Firefox\//.test(navigator.userAgent) ? 'firefox' : 'chromium';
const extensionPage = api.runtime.getURL('blocked.html');
function hostname(url) {
  try {
    const parsed = new URL(url);
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.hostname.toLowerCase() : '';
  } catch { return ''; }
}
function listed(host, sites) {
  return sites.some(s => host === s || host.endsWith('.' + s));
}
function blocked(host) {
  if (!host || !policy.end || Date.now() / 1000 >= policy.end) return false;
  if (policy.profile === 'closed') return !listed(host, policy.allowed_sites);
  return policy.profile === 'research' && listed(host, policy.domains);
}
async function checkTab(tab) {
  if (blocked(hostname(tab.url))) {
    // Preserve the back button. Never put the previous URL in a log or query.
    try { await api.tabs.update(tab.id, {url: extensionPage}); } catch {}
  }
}
async function sample() {
  if (!port) return;
  try {
    const win = await api.windows.getLastFocused();
    const [tab] = await api.tabs.query({active:true,windowId:win.id});
    port.postMessage({family,host:win.focused && tab && !tab.incognito ? hostname(tab.url) : ''});
  } catch {}
}
function connect() {
  if (port) return;
  port = api.runtime.connectNative('org.focusdesk.local');
  port.onMessage.addListener(async state => {
    const changed = JSON.stringify(state) !== JSON.stringify(policy);
    policy = state;
    if (changed && policy.end) {
      const tabs = await api.tabs.query({});
      await Promise.all(tabs.filter(tab => tab.active || tab.audible).map(checkTab));
    }
  });
  port.onDisconnect.addListener(() => {
    void api.runtime.lastError;
    port = null;
    clearTimeout(retry);
    retry = setTimeout(connect, 5000);
  });
}
api.tabs.onUpdated.addListener((id, change, tab) => { if (change.url) checkTab(tab); });
api.tabs.onActivated.addListener(async info => {
  try { await checkTab(await api.tabs.get(info.tabId)); } catch {}
  await sample();
});
api.windows.onFocusChanged.addListener(sample);
api.alarms.onAlarm.addListener(connect);
api.alarms.create('reconnect', {periodInMinutes:1});
connect();
timer = setInterval(sample, 2000);
