const api = globalThis.browser || chrome;
const extensionPage = api.runtime.getURL('blocked.html');
// Chrome 148+ also exposes globalThis.browser. Identify the extension by its own URL.
const family = extensionPage.startsWith('chrome-extension://') ? 'chromium' : 'firefox';
let port, policy = {}, retry, lastSampleAt = 0;
const temporary = new Map();
const redirects = new Map();
const redirecting = new Set();
let detours = 0;
const lastWorkTab = new Map();
const pending = new Map();
let readyDone = !(api.storage && api.storage.session);
let ready = null;

async function saveState() {
  if (!api.storage || !api.storage.session) return;
  try {
    await api.storage.session.set({
      policy,
      // Chrome serializes Infinity as null, Firefox uses structured clone.
      temporary: [...temporary].map(([host, exp]) => [host, exp === Infinity ? null : exp]),
      detours,
      lastWorkTab: [...lastWorkTab.entries()],
      redirects: [...redirects.entries()],
    });
  } catch {}
}

async function restoreState() {
  if (!api.storage || !api.storage.session) return;
  try {
    const saved = await api.storage.session.get([
      'policy',
      'temporary',
      'detours',
      'lastWorkTab',
      'redirects',
    ]);
    if (!saved) return;
    if (saved.policy && typeof saved.policy === 'object') policy = saved.policy;
    temporary.clear();
    if (Array.isArray(saved.temporary)) {
      const now = Date.now() / 1000;
      for (const [host, exp] of saved.temporary) {
        const expiresAt = exp === null ? Infinity : Number(exp);
        if (host && expiresAt > now) temporary.set(host, expiresAt);
      }
    }
    detours = typeof saved.detours === 'number' ? saved.detours : 0;
    lastWorkTab.clear();
    if (Array.isArray(saved.lastWorkTab)) {
      for (const [winId, tabId] of saved.lastWorkTab) lastWorkTab.set(winId, tabId);
    }
    redirects.clear();
    if (Array.isArray(saved.redirects)) {
      for (const [tabId, host] of saved.redirects) redirects.set(tabId, host);
    }
    broadcast();
  } catch {}
}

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
  return !policy.focus_paused && policy.end > Date.now() / 1000;
}

function blocked(host) {
  if (!host || !active()) return false;
  if (listed(host, policy.domains)) return true;
  if (temporary.has(host)) {
    if (temporary.get(host) > Date.now() / 1000) return false;
    temporary.delete(host);
    saveState();
  }
  if (policy.profile === 'closed') {
    return !listed(host, policy.allowed_sites);
  }
  return policy.profile === 'research' && listed(host, policy.blocked_sites);
}

function canAllow(host) {
  return Boolean(port && policy.session && policy.profile === 'closed' && blocked(host)
    && !listed(host, policy.domains));
}

function canPeek(host) {
  return Boolean(port && policy.session && active() && blocked(host)
    && !listed(host, policy.domains));
}

async function checkTab(tab, countDetour = true) {
  if (!readyDone && ready) await ready;
  if (!tab || !tab.url || tab.url === extensionPage) return;
  const host = hostname(tab.url);
  if (blocked(host)) {
    if (redirecting.has(tab.id)) return;
    redirecting.add(tab.id);
    if (countDetour) detours += 1;
    // Never store the original URL. Only the reviewed hostname stays in memory.
    redirects.set(tab.id, host);
    saveState();
    if (countDetour && port) {
      try { port.postMessage({family, blocked_hit: true}); } catch {}
    }
    try { await api.tabs.update(tab.id, {url: extensionPage}); }
    catch { redirects.delete(tab.id); saveState(); }
    finally { redirecting.delete(tab.id); }
  } else {
    const removed = redirects.delete(tab.id);
    let workUpdated = false;
    if (active() && host && tab.active && !tab.incognito && lastWorkTab.get(tab.windowId) !== tab.id) {
      lastWorkTab.set(tab.windowId, tab.id);
      workUpdated = true;
    }
    if (removed || workUpdated) saveState();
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

// Web clients have a separate, narrow interface. Never forward arbitrary
// native messages, browser policy, or an origin supplied by the caller.
const plannerCalls = new Map();
let lastPlannerCall = 0;

function fromPlanner(request, sender, respond) {
  const local = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(sender.origin);
  if (!sender.tab || sender.id || sender.frameId !== 0 || !sender.url ||
      (!local && !sender.origin?.startsWith('https://')) ||
      new URL(sender.url).origin !== sender.origin || request?.version !== 1 ||
      typeof request.key !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(request.key)) return false;
  if (!port || plannerCalls.size >= 4 || Date.now() - lastPlannerCall < 200) {
    respond({ok: false, error: 'Unavailable or busy. Retry later.'});
    return false;
  }
  const call = crypto.randomUUID();
  const message = {planner: {call, origin: sender.origin, request}};
  if (new TextEncoder().encode(JSON.stringify(message)).length > 4096) {
    respond({ok: false, error: 'Request too large.'});
    return false;
  }
  lastPlannerCall = Date.now();
  const timeout = setTimeout(() => finish({ok: false, error: 'Timeout. Retry with the same request_id.'}), 8000);
  function finish(result) {
    if (!plannerCalls.delete(call)) return;
    clearTimeout(timeout);
    respond(result);
  }
  plannerCalls.set(call, finish);
  try { port.postMessage(message); }
  catch { finish({ok: false, error: 'Desktop unavailable.'}); }
  return true;
}

if (family === 'chromium' && api.runtime.onMessageExternal) {
  api.runtime.onMessageExternal.addListener(fromPlanner);
}

async function receive(next) {
  if (next.plannerReply) {
    plannerCalls.get(next.plannerReply)?.(next.result);
    return;
  }
  if (!readyDone && ready) await ready;
  if (next.receipt) {
    const reply = pending.get(next.receipt);
    if (reply) reply(true);
    return;
  }
  let cleared = false;
  const nextActive = !next.focus_paused && (next.end || 0) > Date.now() / 1000;
  const starting = nextActive && (!active() || next.session !== policy.session);
  const rulesChanged = starting
    || next.profile !== policy.profile
    || JSON.stringify(next.domains || []) !== JSON.stringify(policy.domains || [])
    || JSON.stringify(next.blocked_sites || []) !== JSON.stringify(policy.blocked_sites || [])
    || JSON.stringify(next.allowed_sites || []) !== JSON.stringify(policy.allowed_sites || []);
  // A pause releases enforcement but keeps this attempt's reviewed hosts and work tab.
  const held = next.focus_paused && next.session && next.session === policy.session;
  if ((!nextActive && !held) || (policy.session && next.session !== policy.session)) {
    if (temporary.size || redirects.size || detours || lastWorkTab.size) cleared = true;
    temporary.clear();
    redirects.clear();
    detours = 0;
    lastWorkTab.clear();
  }
  const changed = JSON.stringify(next) !== JSON.stringify(policy);
  policy = next;
  if (changed || cleared) saveState();
  if (changed) broadcast();
  if (changed && active()) {
    try {
      const tabs = await api.tabs.query({});
      if (policy.session !== next.session || !active()) return;
      // Sweep all open tabs at entry or rule change; cue edits only check active/audible tabs.
      await Promise.all(tabs.filter(tab => rulesChanged || tab.active || tab.audible)
        .map(tab => checkTab(tab, false)));
    } catch {}
  }
  if (Date.now() - lastSampleAt >= 4000) sample();
}

function connect() {
  if (port) return;
  try {
    port = api.runtime.connectNative('org.focusdesk.local');
  } catch {
    clearTimeout(retry);
    retry = setTimeout(connect, 5000);
    return;
  }
  broadcast();
  port.onMessage.addListener(receive);
  port.onDisconnect.addListener(() => {
    void api.runtime.lastError;
    port = null;
    for (const reply of pending.values()) reply(false);
    for (const reply of plannerCalls.values()) reply({ok: false, error: 'Disconnected. Retry with the same request_id.'});
    broadcast();
    clearTimeout(retry);
    retry = setTimeout(connect, 5000);
  });
}

function handleMessage(msg, sender, sendResponse) {
  const tab = sender.tab;
  const host = redirects.get(tab.id);
  if (msg.type === 'getPolicy') {
    sendResponse({
      ...policy,
      connected: Boolean(port),
      review: canAllow(host) ? host : '',
      peek: canPeek(host) ? host : '',
      daemon_alive: policy.daemon_alive !== false,
      repeated: detours > 1,
    });
  } else if (msg.type === 'openDraft') {
    openDraft(tab).then(() => sendResponse({ok: true}), () => sendResponse({ok: false}));
    return true;
  } else if (msg.type === 'previousPage') {
    // Only a deliberate click on our own blocked page may use browser history.
    // No URL, page content or form data needs to leave the tab.
    if (active() || !port || !api.tabs.goBack
        || (policy.focus_paused && policy.session && msg.session !== policy.session)) {
      sendResponse({ok: false});
      return false;
    }
    api.tabs.goBack(tab.id).then(() => sendResponse({ok: true}), () => sendResponse({ok: false}));
    return true;
  } else if (msg.type === 'return') {
    returnToWork(tab).then(ok => sendResponse({ok}), () => sendResponse({ok: false}));
    return true;
  } else if (msg.session && msg.session === policy.session && port &&
             (active() || (policy.focus_paused && msg.type === 'parkThought'))) {
    if (msg.type === 'allow' && canAllow(host) && host === msg.host) {
      temporary.set(host, Infinity);
      saveState();
      sendResponse({ok: true});
      api.tabs.update(tab.id, {url: 'https://' + host + '/'});
    } else if (msg.type === 'peek' && canPeek(host) && host === msg.host) {
      temporary.set(host, Date.now() / 1000 + 300);
      saveState();
      api.alarms.create('peek:' + host, {delayInMinutes: 5});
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
}

api.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !sender.tab || sender.url !== extensionPage) return false;
  if (!readyDone && ready) {
    ready.then(() => handleMessage(msg, sender, sendResponse));
    return true;
  }
  return handleMessage(msg, sender, sendResponse);
});

api.tabs.onRemoved.addListener(async id => {
  if (!readyDone && ready) await ready;
  let changed = redirects.delete(id);
  for (const [windowId, workId] of lastWorkTab) {
    if (workId === id) {
      lastWorkTab.delete(windowId);
      changed = true;
    }
  }
  if (changed) saveState();
});
api.tabs.onUpdated.addListener((_id, change, tab) => {
  // Firefox reports 'loading' with the previous URL when we redirect a tab.
  // Use the navigation URL, only check reloads outside our own redirects.
  if (change.url) checkTab({...tab, url: change.url});
  else if (change.status === 'loading' && !redirects.has(tab.id)) checkTab(tab);
});
api.tabs.onActivated.addListener(async info => {
  try { await checkTab(await api.tabs.get(info.tabId)); } catch {}
  await sample();
});
api.windows.onFocusChanged.addListener(sample);
api.alarms.onAlarm.addListener(async alarm => {
  if (!readyDone && ready) await ready;
  if (alarm && alarm.name && alarm.name.startsWith('peek:')) {
    const expiredHost = alarm.name.slice(5);
    if (expiredHost) {
      const exp = temporary.get(expiredHost);
      if (exp !== undefined && Number.isFinite(exp)) {
        temporary.delete(expiredHost);
        saveState();
      }
      try {
        const tabs = await api.tabs.query({});
        await Promise.all(
          tabs.filter(tab => hostname(tab.url) === expiredHost).map(tab => checkTab(tab, false))
        );
      } catch {}
    }
    return;
  }
  connect();
});
api.alarms.create('reconnect', {periodInMinutes: 1});
if (!readyDone) ready = restoreState().finally(() => { readyDone = true; });
connect();
setInterval(sample, 2000);

// Reuse a temporary text pad in the same window and browsing context.
async function openDraft(tab) {
  const url = api.runtime.getURL('draft.html');
  const tabs = await api.tabs.query({windowId: tab.windowId});
  const existing = tabs.find(t => t.url === url && t.incognito === tab.incognito);
  if (existing) await api.tabs.update(existing.id, {active: true});
  else await api.tabs.create({windowId: tab.windowId, url, active: true});
}
const toolbar = api.action || api.browserAction;
if (toolbar) toolbar.onClicked.addListener(tab => openDraft(tab).catch(() => {}));
