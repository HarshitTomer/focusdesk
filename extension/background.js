const api = globalThis.browser || chrome;
const family = globalThis.browser ? 'firefox' : 'chromium';
const extensionPage = api.runtime.getURL('blocked.html');
let port, policy = {}, retry, lastSampleAt = 0;
const temporary = new Set();
const redirects = new Map();
const redirecting = new Set();
let detours = 0;
const lastWorkTab = new Map();
const pending = new Map();

function hostname(url) {
  try {
    const parsed = new URL(url);
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.hostname.toLowerCase() : '';
  } catch {
    return '';
  }
}

function listed(host, sites) {
  return Array.isArray(sites) && sites.some(raw => {
    const s = String(raw || '').trim().toLowerCase();
    return s && (host === s || host.endsWith('.' + s));
  });
}

function active() {
  return policy.end > Date.now() / 1000;
}

function blocked(host) {
  if (!host || !active()) return false;
  if (listed(host, policy.domains)) return true;
  if (policy.profile === 'closed') {
    return !temporary.has(host) && !listed(host, policy.allowed_sites);
  }
  return policy.profile === 'research' && listed(host, policy.blocked_sites);
}

function canAllow(host) {
  return Boolean(port && policy.session && policy.profile === 'closed' && blocked(host)
    && !listed(host, policy.domains));
}

async function checkTab(tab) {
  if (!tab || !tab.url || tab.url === extensionPage) return;
  const host = hostname(tab.url);
  if (blocked(host)) {
    if (redirecting.has(tab.id)) return;
    redirecting.add(tab.id);
    detours += 1;
    // Never store the original URL. Only the reviewed hostname stays in memory.
    redirects.set(tab.id, host);
    if (port) {
      try { port.postMessage({family, blocked_hit: true}); } catch {}
    }
    try { await api.tabs.update(tab.id, {url: extensionPage}); }
    catch { redirects.delete(tab.id); }
    finally { redirecting.delete(tab.id); }
  } else {
    redirects.delete(tab.id);
    if (active() && host && tab.active && !tab.incognito) lastWorkTab.set(tab.windowId, tab.id);
  }
}

async function returnToWork(tab) {
  const id = lastWorkTab.get(tab.windowId);
  if (id === undefined || id === tab.id || tab.incognito) return false;
  const work = await api.tabs.get(id);
  const host = hostname(work.url);
  if (!host || work.windowId !== tab.windowId || work.incognito || blocked(host)) return false;
  await api.tabs.update(id, {active: true});
  return true;
}

async function sample() {
  if (!port) return;
  try {
    lastSampleAt = Date.now();
    const win = await api.windows.getLastFocused();
    const [tab] = await api.tabs.query({active: true, windowId: win.id});
    port.postMessage({family, host: win.focused && tab && !tab.incognito ? hostname(tab.url) : ''});
  } catch {}
}

function broadcast() {
  try {
    const result = api.runtime.sendMessage({type: 'policyUpdated'});
    if (result && result.catch) result.catch(() => {});
  } catch {}
}

async function receive(next) {
  if (next.receipt) {
    const reply = pending.get(next.receipt);
    if (reply) reply(true);
    return;
  }
  if (!active() || !next.end || next.session !== policy.session) {
    temporary.clear();
    redirects.clear();
    detours = 0;
    lastWorkTab.clear();
  }
  const changed = JSON.stringify(next) !== JSON.stringify(policy);
  policy = next;
  if (changed) broadcast();
  if (changed && active()) {
    const tabs = await api.tabs.query({});
    await Promise.all(tabs.filter(tab => tab.active || tab.audible).map(checkTab));
  }
  if (Date.now() - lastSampleAt >= 4000) sample();
}

function connect() {
  if (port) return;
  port = api.runtime.connectNative('org.focusdesk.local');
  broadcast();
  port.onMessage.addListener(receive);
  port.onDisconnect.addListener(() => {
    void api.runtime.lastError;
    port = null;
    for (const reply of pending.values()) reply(false);
    broadcast();
    clearTimeout(retry);
    retry = setTimeout(connect, 5000);
  });
}

api.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !sender.tab || sender.url !== extensionPage) return false;
  const tab = sender.tab;
  const host = redirects.get(tab.id);
  if (msg.type === 'getPolicy') {
    sendResponse({...policy, connected: Boolean(port), review: canAllow(host) ? host : '',
      repeated: detours > 1});
  } else if (msg.type === 'return') {
    returnToWork(tab).then(ok => sendResponse({ok}), () => sendResponse({ok: false}));
    return true;
  } else if (msg.session && msg.session === policy.session && active() && port) {
    if (msg.type === 'allow' && canAllow(host) && host === msg.host) {
      temporary.add(host);
      sendResponse({ok: true});
      api.tabs.update(tab.id, {url: 'https://' + host + '/'});
    } else if (msg.type === 'smaller') {
      port.postMessage({family, smaller: policy.session});
      sendResponse({ok: true});
    } else if (msg.type === 'parkThought' && String(msg.text || '').trim()) {
      const request = crypto.randomUUID();
      const timeout = setTimeout(() => pending.get(request)?.(false), 5000);
      pending.set(request, ok => {
        clearTimeout(timeout);
        pending.delete(request);
        sendResponse({ok});
      });
      try { port.postMessage({family, request, park: msg.text.trim().slice(0, 240)}); }
      catch { pending.get(request)(false); }
      return true;
    } else sendResponse({ok: false});
  } else sendResponse({ok: false});
  return false;
});

api.tabs.onRemoved.addListener(id => redirects.delete(id));
api.tabs.onUpdated.addListener((_id, change, tab) => {
  if (change.url || change.status === 'loading') checkTab(tab);
});
api.tabs.onActivated.addListener(async info => {
  try { await checkTab(await api.tabs.get(info.tabId)); } catch {}
  await sample();
});
api.windows.onFocusChanged.addListener(sample);
api.alarms.onAlarm.addListener(connect);
api.alarms.create('reconnect', {periodInMinutes: 1});
connect();
setInterval(sample, 2000);
