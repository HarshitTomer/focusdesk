const api = globalThis.browser || chrome;
const byId = id => document.getElementById(id);
let state = {};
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
function render() {
  const seconds = Math.max(0, Math.ceil((state.end || 0) - Date.now() / 1000));
  const live = seconds > 0;
  const mode = state.profile === 'closed' ? 'Closed work' : 'Research';
  const step = state.next_step || state.carry_note || state.task || 'Return to work';
  const sub = state.next_step || state.carry_note;
  byId('label').textContent = live ? 'Focusdesk  ·  ' + mode : 'Focusdesk';
  byId('timer').textContent = live ? Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0') : '';
  let goalText;
  if (!state.connected) {
    goalText = 'Browser connection unavailable.';
  } else if (state.daemon_alive === false) {
    goalText = "Focusdesk app isn't running — thoughts can't be saved right now.";
  } else if (live) {
    goalText = sub && state.task && sub !== state.task ? state.task : 'This site is paused.';
  } else {
    goalText = 'Protection has ended.';
  }
  byId('goal').textContent = goalText;
  byId('step').textContent = live ? step : 'Ready when you are';
  byId('park').hidden = !live && !byId('thought').value;
  byId('peek').hidden = !live || !state.peek;
  byId('smaller').hidden = !live || !state.connected || !state.repeated;
  byId('exception').hidden = !live || !state.review;
  byId('review').textContent = 'Only ' + state.review + ' in this browser until the session ends. Permanent rules stay unchanged.';
}
function refresh() {
  send('getPolicy', {}, next => {
    if (state.session !== next?.session || state.review !== next?.review) byId('exception').open = false;
    state = next || {};
    render();
  });
}
byId('park').onsubmit = event => {
  event.preventDefault();
  const input = byId('thought');
  const text = input.value;
  if (!text.trim() || input.readOnly) return;
  input.readOnly = true;
  send('parkThought', {text}, result => {
    input.readOnly = false;
    if (result?.ok) input.value = '';
    byId('status').textContent = result?.ok ? 'Saved for later.' : 'Could not confirm saving. Copy your thought or try again.';
  });
};
byId('back').onclick = () => send('return', {}, result => {
  if (!result?.ok) byId('status').textContent = 'Switch to your work window or open your pinned document in Focusdesk.';
});
byId('smaller').onclick = () => send('smaller', {}, result => {
  byId('status').textContent = result?.ok ? 'Edit your next action in Focusdesk.' : 'Open Focusdesk to edit the next action.';
});
byId('peek').onclick = () => send('peek', {host: state.peek}, result => {
  if (!result?.ok) byId('status').textContent = 'This 5-min peek is unavailable. Check the current rules in Focusdesk.';
});
byId('allow').onclick = () => send('allow', {host: state.review}, result => {
  if (!result?.ok) byId('status').textContent = 'This exception is unavailable. Check the current rules in Focusdesk.';
});
api.runtime.onMessage.addListener(msg => {
  if (msg.type === 'policyUpdated') refresh();
});
refresh();
setInterval(render, 1000);
