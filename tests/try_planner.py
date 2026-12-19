"""Serve a disposable HTTPS planner client on loopback. Run with Python 3 and OpenSSL."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import ssl
import subprocess
import tempfile


PAGE = b"""<!doctype html>
<meta charset="utf-8">
<title>Focusdesk Companion check</title>
<style>
body {font: 17px/1.5 system-ui; max-width: 40rem; margin: 8vh auto; padding: 1rem; color: #18332e}
input, button {font: inherit; padding: .55rem; margin: .35rem 0}
input {width: 95%} output {display: block; padding: 1rem; background: #edf7f4; white-space: pre-wrap}
</style>
<h1>Focusdesk Companion check</h1>
<p>In Focusdesk, open Settings &rarr; Setup &amp; version &rarr; Connected planners.
Connect <strong id="site"></strong> and leave permanent deletion off.</p>
<label>Temporary planner key
<input type="password" id="key" autocomplete="off" spellcheck="false"></label>
<button id="check">Check connection</button>
<button id="create" disabled>Create one test task</button>
<output id="report" aria-live="polite">The connection check reads context and today's availability.</output>
<p>The key stays in this tab's memory and goes only to Companion.
When finished, revoke this site in Focusdesk, close this tab and press Ctrl+C in the terminal.
Move any test task to Trash in Tasks.</p>
<script>
const byId = id => document.getElementById(id);
const key = byId('key'), report = byId('report'), check = byId('check'), create = byId('create');
byId('site').textContent = location.origin;
const request_id = 'try-' + location.port + '-' + Date.now();
let connected = false, created = false;
async function call(op, args = {}) {
  if (!window.chrome?.runtime?.sendMessage) throw Error('Reload Companion in Chrome, then reload this page.');
  const msg = {version: 1, key: key.value.trim(), op, args};
  if (op === 'create') msg.request_id = request_id;
  const answer = await chrome.runtime.sendMessage('danefcelfpjianfbkefapngmlngngdce', msg);
  if (!answer?.ok) throw Error(answer?.error || 'No response');
  return answer;
}
async function run(write) {
  check.disabled = create.disabled = key.disabled = true;
  report.textContent = 'Contacting Companion...';
  try {
    if (write) {
      const task = await call('create', {fields: {task: 'Focusdesk connection check'}});
      created = true;
      report.textContent = 'Created task #' + task.id + '. Check Tasks in Focusdesk.';
    } else {
      const ctx = await call('context');
      await new Promise(resolve => setTimeout(resolve, 350));
      const day = await call('day');
      connected = true;
      report.textContent = 'Connected. Protocol ' + ctx.version + ', ' + day.date + ', ' +
        day.openings.length + ' openings. No changes made.';
    }
  } catch (err) {
    connected = false;
    report.textContent = err.message;
  } finally {
    check.disabled = key.disabled = false;
    create.disabled = !connected || created;
  }
}
key.oninput = () => { connected = false; create.disabled = true; };
check.onclick = () => run(false);
create.onclick = () => run(true);
</script>"""


class Page(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            # Browsers can close a certificate inspection connection before GET.
            pass

    def do_GET(self):
        if self.path != '/' or self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(PAGE)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy',
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


def main():
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
        cert, key = Path(tmp) / 'cert.pem', Path(tmp) / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256',
                        '-nodes', '-days', '1', '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1',
                        '-keyout', key, '-out', cert], check=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        site = f'https://127.0.0.1:{server.server_port}'
        print(f'Open {site} in Chrome. Verify the temporary certificate fingerprint below.', flush=True)
        subprocess.run(['openssl', 'x509', '-in', cert, '-noout', '-fingerprint', '-sha256'], check=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print(f'Remember to revoke {site} in Focusdesk.')


if __name__ == '__main__':
    main()
