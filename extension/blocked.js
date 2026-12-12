const api = globalThis.browser || chrome;
let currentPolicy = {};

const badgeEl = document.getElementById('badge');
const timerEl = document.getElementById('timer');
const headingEl = document.getElementById('heading');
const goalBoxEl = document.getElementById('goal-box');
const goalTextEl = document.getElementById('goal-text');
const descEl = document.getElementById('desc');
const allowedBoxEl = document.getElementById('allowed-box');
const allowedChipsEl = document.getElementById('allowed-chips');
const backBtn = document.getElementById('back-btn');

backBtn.addEventListener('click', () => {
  history.back();
});

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return String(m).padStart(2, '0') + ':' + String(r).padStart(2, '0');
}

function render(policy) {
  currentPolicy = policy || {};
  const now = Date.now() / 1000;
  const active = Boolean(currentPolicy.end && currentPolicy.end > now && currentPolicy.profile && currentPolicy.profile !== 'off');

  if (!active) {
    badgeEl.textContent = 'Focus complete';
    timerEl.textContent = '00:00';
    headingEl.textContent = 'Session complete.';
    descEl.textContent = 'Your focus block has ended. You can return to the previous page or close this tab.';
    backBtn.classList.remove('hidden');
  } else {
    badgeEl.textContent = currentPolicy.profile === 'closed' ? 'Closed work mode' : 'Research mode';
    timerEl.textContent = formatClock(currentPolicy.end - now);
    headingEl.textContent = 'Back to your task.';
    descEl.textContent =
      currentPolicy.profile === 'closed'
        ? 'Only your allowlisted work sites are available during Closed work.'
        : 'This distracting site is blocked for the rest of your focus session.';
    backBtn.classList.add('hidden');
  }

  if (currentPolicy.task) {
    goalTextEl.textContent = currentPolicy.task;
    goalBoxEl.classList.remove('hidden');
  } else {
    goalBoxEl.classList.add('hidden');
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

function fetchPolicy() {
  try {
    if (globalThis.browser && typeof globalThis.browser.runtime.sendMessage === 'function') {
      globalThis.browser.runtime.sendMessage({type: 'getPolicy'}).then(render).catch(() => {});
    } else {
      api.runtime.sendMessage({type: 'getPolicy'}, response => {
        void api.runtime.lastError;
        if (response) render(response);
      });
    }
  } catch {}
}

api.runtime.onMessage.addListener(msg => {
  if (msg && msg.type === 'policyUpdated') {
    render(msg.policy);
  }
});

fetchPolicy();
setInterval(() => render(currentPolicy), 1000);
