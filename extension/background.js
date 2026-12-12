const api = globalThis.browser || chrome;
let port, policy = {}, retry, timer, lastSampleAt = 0, sessionRedirects = 0, lastSessionKey = '';
const family = /Firefox\//.test(navigator.userAgent) ? 'firefox' : 'chromium';
const extensionPage = api.runtime.getURL('blocked.html');

function hostname(url) {
  try {
    const parsed = new URL(url);
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.hostname.toLowerCase() : '';
  } catch {
    return '';
  }
}

function listed(host, sites) {
  if (!Array.isArray(sites)) return false;
  return sites.some(raw => {
    const s = String(raw || '').trim().toLowerCase();
    return s && (host === s || host.endsWith('.' + s));
  });
}

function blocked(host) {
  if (!host || !policy.end || Date.now() / 1000 >= policy.end) return false;
  if (policy.profile === 'closed') return !listed(host, policy.allowed_sites);
  if (policy.profile === 'research') {
    return listed(host, policy.domains) || listed(host, policy.blocked_sites);
  }
  return false;
}

function policySnapshot() {
  return Object.assign({}, policy, {redirect_count: sessionRedirects});
}

function broadcastPolicy() {
  try {
    const result = api.runtime.sendMessage({type: 'policyUpdated', policy: policySnapshot()});
    if (result && typeof result.catch === 'function') result.catch(() => {});
  } catch {}
}

async function checkTab(tab) {
  if (!tab || !tab.url) return;
  if (blocked(hostname(tab.url))) {
    sessionRedirects += 1;
    if (port) {
      try { port.postMessage({family, blocked_hit: true}); } catch {}
    }
    broadcastPolicy();
    // Preserve the back button. Never put the previous URL in a log or query.
    try { await api.tabs.update(tab.id, {url: extensionPage}); } catch {}
  }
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

function connect() {
  if (port) return;
  port = api.runtime.connectNative('org.focusdesk.local');
  port.onMessage.addListener(async state => {
    const next = state || {};
    const sessionKey = (next.profile || '') + ':' + (next.task || '');
    if (next.profile === 'off' || sessionKey !== lastSessionKey) {
      if (next.profile === 'off' || lastSessionKey) sessionRedirects = 0;
      lastSessionKey = next.profile === 'off' ? '' : sessionKey;
    }
    const changed = JSON.stringify(next) !== JSON.stringify(policy);
    policy = next;
    if (changed) broadcastPolicy();
    if (changed && policy.end) {
      const tabs = await api.tabs.query({});
      await Promise.all(tabs.filter(tab => tab.active || tab.audible).map(checkTab));
    }
    if (Date.now() - lastSampleAt >= 4000) {
      sample();
    }
  });
  port.onDisconnect.addListener(() => {
    void api.runtime.lastError;
    port = null;
    clearTimeout(retry);
    retry = setTimeout(connect, 5000);
  });
}

api.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === 'getPolicy') {
    sendResponse(policySnapshot());
  } else if (msg && msg.type === 'parkThought') {
    const text = String(msg.text || '').trim().slice(0, 240);
    if (port && text) {
      try {
        port.postMessage({family, park: text});
        sendResponse({ok: true});
        return false;
      } catch {}
    }
    sendResponse({ok: false});
  }
  return false;
});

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
timer = setInterval(sample, 2000);
