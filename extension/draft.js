// The text only lives in this tab. No page permissions, sync or extension storage.
const draft = document.getElementById('draft');
const statusLine = document.getElementById('status');
const clearButton = document.getElementById('clear');
const copyButton = document.getElementById('copy');

function reset() {
  statusLine.textContent = '';
  clearButton.textContent = 'Clear';
  copyButton.disabled = clearButton.disabled = !draft.value;
}
draft.addEventListener('input', reset);
reset();
copyButton.onclick = async () => {
  reset();
  draft.select();
  try {
    await navigator.clipboard.writeText(draft.value);
    statusLine.textContent = 'Copied. Paste it back into the form.';
  } catch {
    statusLine.textContent = 'Text selected. Press Ctrl+C to copy.';
  }
};
clearButton.onclick = () => {
  if (clearButton.textContent === 'Clear') {
    clearButton.textContent = 'Confirm clear';
    return;
  }
  draft.value = '';
  reset();
  updateDiscardPolicy();
  draft.focus();
};
window.addEventListener('beforeunload', event => {
  if (draft.value) {
    event.preventDefault();
    event.returnValue = true;
  }
});

// Ask the browser to spare a tab with unsent text from automatic memory eviction.
// Never persist the text. Older browsers can decline the tab hint.
const tabs = (globalThis.browser || chrome).tabs;
let hasDraft = false;
let originalPolicy;
async function updateDiscardPolicy() {
  if (hasDraft === Boolean(draft.value)) return;
  hasDraft = Boolean(draft.value);
  try {
    const tab = await tabs.getCurrent();
    if (!tab || typeof tab.autoDiscardable !== 'boolean') return;
    if (originalPolicy === undefined) originalPolicy = tab.autoDiscardable;
    await tabs.update(tab.id, {autoDiscardable: hasDraft ? false : originalPolicy});
  } catch {}
}
draft.addEventListener('input', updateDiscardPolicy);
updateDiscardPolicy();
