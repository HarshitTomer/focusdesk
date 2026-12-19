const api = globalThis.browser || chrome;
const byId = id => document.getElementById(id);
let state = {};
let refreshId = 0;
const copyWarning = 'Your thought is still here. Copy it before closing this tab.';
function send(type, data, callback) {
  const payload = {type, session: state.session, ...data};
  if (globalThis.browser) {
    browser.runtime.sendMessage(payload).then(callback, () => callback(null));
  } else {
    chrome.runtime.sendMessage(payload, response => {
      void chrome.runtime.lastError;
      callback(response);
    });
  }
}
function hasPreviousPage() {
  return Boolean(typeof window !== 'undefined' && window.history && window.history.length > 1);
}
function render() {
  const paused = Boolean(state.focus_paused);
  const seconds = paused ? state.remaining_seconds : Math.max(0, Math.ceil((state.end || 0) - Date.now() / 1000));
  const live = !paused && seconds > 0;
  const mode = state.profile === 'closed' ? 'Closed work' : 'Research';
  const step = state.next_step || state.carry_note || state.task || 'Return to work';
  const sub = state.next_step || state.carry_note;
  byId('label').textContent = paused ? 'Focusdesk  ·  Paused' : live ? 'Focusdesk  ·  ' + mode : 'Focusdesk';
  byId('timer').textContent = live || paused ? Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0') : '';
  let goalText;
  if (!state.connected) {
    goalText = 'Browser connection unavailable.';
  } else if (state.daemon_alive === false) {
    goalText = "Focusdesk app isn't running — thoughts can't be saved right now.";
  } else if (paused) {
    goalText = 'Blocking is off. Resume your timer in Focusdesk.';
  } else if (live) {
    goalText = sub && state.task && sub !== state.task ? state.task : 'This site is paused.';
  } else {
    goalText = 'Protection has ended.';
  }
  byId('goal').textContent = goalText;
  byId('step').textContent = live || paused ? step : 'Ready when you are';
  byId('back').hidden = !live;
  byId('draft').hidden = live;
  byId('previous').hidden = live || !state.connected || !hasPreviousPage();
  const canSave = (live || paused) && state.connected && state.daemon_alive !== false;
  const thought = byId('thought');
  byId('park').hidden = !live && !paused && !thought.value;
  byId('save').disabled = !canSave || thought.readOnly;
  byId('save').textContent = thought.readOnly ? 'Saving…' : 'Save for later';
  // Avoid re-announcing the same live-region warning on every countdown tick.
  const status = byId('status');
  if (thought.value && !canSave) {
    if (status.textContent !== copyWarning) status.textContent = copyWarning;
  } else if (status.textContent === copyWarning) {
    status.textContent = '';
  }
  byId('peek').hidden = !live || !state.peek;
  byId('smaller').hidden = !live || !canSave || !state.repeated;
  byId('exception').hidden = !live || !state.review;
  byId('review').textContent = 'Only ' + state.review + ' in this browser until the session ends. Permanent rules stay unchanged.';
}
function refresh() {
  const requestId = ++refreshId;
  send('getPolicy', {}, next => {
    if (requestId !== refreshId) return;
    if (state.session !== next?.session || state.review !== next?.review) byId('exception').open = false;
    state = next || {};
    render();
  });
}
byId('thought').oninput = () => {
  // A receipt belongs to the previous thought.
  byId('status').textContent = '';
};
byId('park').onsubmit = event => {
  event.preventDefault();
  const input = byId('thought');
  const text = input.value;
  if (!text.trim() || byId('save').disabled) return;
  input.readOnly = true;
  render();
  send('parkThought', {text}, result => {
    input.readOnly = false;
    if (result?.ok) input.value = '';
    render();
    byId('status').textContent = result?.ok ? 'Saved for later.' : 'Could not confirm saving. Copy your thought or try again.';
  });
};
byId('back').onclick = () => send('return', {}, result => {
  if (!result?.ok) byId('status').textContent = 'Switch to your work window or open your pinned document in Focusdesk.';
});
byId('smaller').onclick = () => send('smaller', {}, result => {
  byId('status').textContent = result?.ok ? 'Edit your next action in Focusdesk.' : 'Open Focusdesk to edit the next action.';
});
byId('draft').onclick = () => send('openDraft', {}, result => {
  if (!result?.ok) byId('status').textContent = 'Open the Companion toolbar button in your original window.';
});
byId('previous').onclick = () => {
  if (!hasPreviousPage()) {
    byId('status').textContent = 'Unable to go back. Check your focus timer or browser history.';
    return;
  }
  navigate('previousPage', {}, result => {
    if (!result?.ok) byId('status').textContent = 'Unable to go back. Check your focus timer or browser history.';
  });
};
function navigate(type, data, callback) {
  // Changing this tab would discard an unsaved thought.
  const input = byId('thought');
  if (input.value.trim() || input.readOnly) {
    byId('status').textContent = input.readOnly ? 'Waiting for Focusdesk to save…'
        : 'Save or clear your thought before opening this site.';
    input.focus();
    return;
  }
  send(type, data, callback);
}
byId('peek').onclick = () => navigate('peek', {host: state.peek}, result => {
  if (!result?.ok) byId('status').textContent = 'This 5-min peek is unavailable. Check the current rules in Focusdesk.';
});
byId('allow').onclick = () => navigate('allow', {host: state.review}, result => {
  if (!result?.ok) byId('status').textContent = 'This exception is unavailable. Check the current rules in Focusdesk.';
});
api.runtime.onMessage.addListener(msg => {
  if (msg.type === 'policyUpdated') refresh();
});
refresh();
setInterval(render, 1000);
