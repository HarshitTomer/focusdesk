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
  draft.focus();
};
window.addEventListener('beforeunload', event => {
  if (draft.value) {
    event.preventDefault();
    event.returnValue = true;
  }
});
