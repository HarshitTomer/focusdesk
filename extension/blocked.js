const api = globalThis.browser || chrome;
let currentPolicy = {};
const openedAt = Date.now();

const badgeEl = document.getElementById('badge');
const shieldBadgeEl = document.getElementById('shield-badge');
const timerEl = document.getElementById('timer');
const headingEl = document.getElementById('heading');
const goalBoxEl = document.getElementById('goal-box');
const goalTextEl = document.getElementById('goal-text');
const stepBoxEl = document.getElementById('step-box');
const stepTextEl = document.getElementById('step-text');
const breathWrapEl = document.getElementById('breath-wrap');
const breathTextEl = document.getElementById('breath-text');
const breathFillEl = document.getElementById('breath-fill');
const parkBoxEl = document.getElementById('park-box');
const parkFormEl = document.getElementById('park-form');
const parkInputEl = document.getElementById('park-input');
const parkStatusEl = document.getElementById('park-status');
const allowedBoxEl = document.getElementById('allowed-box');
const allowedChipsEl = document.getElementById('allowed-chips');
const backBtn = document.getElementById('back-btn');

backBtn.addEventListener('click', () => {
  history.back();
});

function sendMessage(payload, cb) {
  try {
    if (globalThis.browser && typeof globalThis.browser.runtime.sendMessage === 'function') {
      globalThis.browser.runtime.sendMessage(payload).then(res => cb && cb(res)).catch(() => cb && cb(null));
    } else {
      api.runtime.sendMessage(payload, response => {
        void api.runtime.lastError;
        if (cb) cb(response || null);
      });
    }
  } catch {
    if (cb) cb(null);
  }
}

parkFormEl.addEventListener('submit', e => {
  e.preventDefault();
  const text = parkInputEl.value.trim();
  if (!text) return;
  sendMessage({type: 'parkThought', text}, res => {
    if (res && res.ok) {
      parkInputEl.value = '';
      parkStatusEl.textContent = 'Parked to Focusdesk. Close this tab and return to your next tiny step.';
    } else {
      parkStatusEl.textContent = 'Could not reach Focusdesk right now.';
    }
  });
});

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return String(m).padStart(2, '0') + ':' + String(r).padStart(2, '0');
}

function updateBreath() {
  const elapsed = (Date.now() - openedAt) / 1000;
  const pct = Math.min(100, Math.round((elapsed / 10) * 100));
  breathFillEl.style.width = pct + '%';
  if (elapsed >= 10) {
    breathTextEl.textContent = '10s impulse reset complete — close this tab or jump right back to your tiny step.';
  }
}

function render(policy) {
  currentPolicy = policy || {};
  const now = Date.now() / 1000;
  const active = Boolean(currentPolicy.end && currentPolicy.end > now && currentPolicy.profile && currentPolicy.profile !== 'off');

  const count = Number(currentPolicy.redirect_count || 0);
  if (active && count > 0) {
    shieldBadgeEl.textContent = 'Impulse caught #' + count;
    shieldBadgeEl.classList.remove('hidden');
  } else {
    shieldBadgeEl.classList.add('hidden');
  }

  if (!active) {
    badgeEl.textContent = 'Focus complete';
    timerEl.textContent = '00:00';
    headingEl.textContent = 'Session complete.';
    breathWrapEl.classList.add('hidden');
    parkBoxEl.classList.add('hidden');
    backBtn.classList.remove('hidden');
  } else {
    badgeEl.textContent = currentPolicy.profile === 'closed' ? 'Closed work mode' : 'Research mode';
    timerEl.textContent = formatClock(currentPolicy.end - now);
    headingEl.textContent = 'Impulse caught — protect your flow.';
    breathWrapEl.classList.remove('hidden');
    parkBoxEl.classList.remove('hidden');
    backBtn.classList.add('hidden');
    updateBreath();
  }

  if (currentPolicy.task) {
    goalTextEl.textContent = currentPolicy.task;
    goalBoxEl.classList.remove('hidden');
  } else {
    goalBoxEl.classList.add('hidden');
  }

  const nextStep = currentPolicy.next_step || currentPolicy.carry_note || '';
  if (active && nextStep) {
    stepTextEl.textContent = nextStep;
    stepBoxEl.classList.remove('hidden');
  } else {
    stepBoxEl.classList.add('hidden');
  }

  allowedChipsEl.textContent = '';
  const sites = Array.isArray(currentPolicy.allowed_sites) ? currentPolicy.allowed_sites : [];
  if (active && currentPolicy.profile === 'closed' && sites.length) {
    allowedBoxEl.style.display = 'block';
    for (const raw of sites) {
      const host = String(raw || '').trim().toLowerCase();
      if (!/^[a-z0-9.-]+$/.test(host)) continue;
      const link = document.createElement('a');
      link.className = 'chip';
      link.href = 'https://' + host + '/';
      link.textContent = host;
      allowedChipsEl.appendChild(link);
    }
  } else {
    allowedBoxEl.style.display = 'none';
  }
}

api.runtime.onMessage.addListener(msg => {
  if (msg && msg.type === 'policyUpdated') {
    render(msg.policy);
  }
});

sendMessage({type: 'getPolicy'}, res => {
  if (res) render(res);
});
setInterval(() => render(currentPolicy), 500);
