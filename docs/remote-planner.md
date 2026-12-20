# Optional remote planner setup

The desktop works offline. This opt-in service lets one external planner use the same tasks and reminders without Chrome. No MCP, Cloudflare or hosted database is required. Planning data returned to a cloud planner leaves the laptop. Only grant access to a planner you trust.

## Switch an existing Funnel to private Serve

From your clean main checkout with Focusdesk 1.10.0 already installed, run as your desktop user:

```bash
git pull --ff-only origin main
bash setup-planner.sh serve
```

No desktop reinstall, new enrollment or key rotation is needed. The helper checks the loopback API, updates the dedicated HTTPS route and checks the saved configuration. Look for **Verified private Serve on HTTPS 443. Funnel is off. REST key unchanged.** If setup fails the public route may still be active. Inspect `sudo tailscale serve status` before sending credentials. Shared or unrelated configurations need manual review. Never reset the whole configuration.

Ask Muse to use its existing tailnet connection to reach the same hostname. Verify an anonymous 401 followed by an authenticated 200 using the existing vault credential. A 401 alone cannot distinguish private Serve from public Funnel. From a device outside the tailnet with Tailscale disabled, the endpoint should no longer return a Focusdesk response.

Serve limits network access to permitted tailnet clients. The helper leaves tailnet membership, grants and ACLs unchanged. Review [Tailscale access controls](https://tailscale.com/kb/1018/acls) to restrict the planner device to the laptop on TCP 443. Broader existing grants can still allow other connections. A REST key remains required.

## One-time setup on Pop!_OS COSMIC

1. Finish any active timer. In a normal desktop terminal open your Focusdesk repository. Update a clean main checkout and reinstall the desktop. Skip the pull if you already have this version locally.

   ```bash
   git pull --ff-only origin main
   bash install.sh
   focusdesk --version
   ```

   Expect 1.10.0 or later. The regular installer installs the service definition. It leaves the API disabled on a fresh installation.

2. For a planner on your tailnet use `bash setup-planner.sh serve`. This also performs local setup. Use `bash setup-planner.sh local` for loopback setup alone. Local setup leaves any existing forwarding unchanged.

   Optional public access requires `bash setup-planner.sh funnel` and typing `publish`. Anyone on the internet can then contact the authenticated endpoint. Both modes use persistent forwarding. Reserve 127.0.0.1 port 48271 for Focusdesk even when logged out. Use a trusted single-user computer. The hostname may appear in public certificate records.

3. Enter your sudo password locally when prompted. The helper installs python3-aiohttp and Tailscale if needed. Follow any sign-in link in your browser. Enable MagicDNS and HTTPS certificates if prompted. Private [Serve](https://tailscale.com/kb/1312/serve) requires no Funnel permission. Enroll the planner on the same tailnet if needed.

4. Check `sudo tailscale serve status` for a tailnet-only HTTPS address forwarding to `http://127.0.0.1:48271`. Copy only the hostname, for example `laptop.example.ts.net`. If setup stopped for approval, rerun the helper after approval.

5. Run `bash setup-planner.sh prompt` and paste the full printed prompt into Muse. The command reads your private Serve configuration and inserts only the hostname. For manual setup use the [single Muse prompt](../PLANNER.md#one-prompt-for-muse). The complete guide is served by Focusdesk after authentication. No repository access or additional file upload is required.

6. Complete Muse's secure credential entry when prompted. In **Settings → Setup & version → Connected planners → Generate REST key**, choose read-only for monitoring or management for scheduling. Enter the entire key in the verified vault form only. Never paste it into chat. Reuse an existing credential when updating. A replacement invalidates the previous key and resets optional permissions.

7. Verify Muse reports the laptop date, allowed commands and one existing task or an empty list. Review suspected duplicates first. Choose your planning scope and check-in times in response to the audit. No sample tasks are needed. The laptop must be awake, connected and logged into the desktop. No Chrome tab is needed. Offline requests are not queued.

## Paste into Muse

Use the [one prompt in PLANNER.md](../PLANNER.md#one-prompt-for-muse) for first use and connector updates. **Copy planner guide** in Settings provides the same guide if you need an offline copy.

## Let Muse manage the day

Upgrade with `git pull --ff-only origin main` and `bash install.sh` after finishing active timers. Existing private Serve and REST credentials are preserved. With Focusdesk 1.11.0 or later, open **Settings → Setup & version → Connected planners**. Under **rest:manage**, check **Allow day planning with this REST key**. If you have **rest:read**, first issue a management key and replace the old credential in the vault. Generating a replacement key resets day access.

The added permission shares schedule titles, recent effort, goal trends and assessment deadlines. It lets one REST planner reserve one-off commitments and breaks, and change future blocks created through the REST planner, including those made before a key rotation. Your manual Day blocks, classes, routines and goal settings stay under your control. Existing task access is broader and includes all ordinary tasks. Weekly plans and recurring check-ins live in Muse. Confirm its schedule and permissions there. Turn off the checkbox to stop new day planning calls. To stop ordinary task writes too, revoke the key.

## Let Muse adjust personal reminders

Under **Settings → Setup & version → Connected planners → rest:manage**, enable **List personal schedules, skip or move reminders, and disable reminder rules**. This option defaults off. It shares personal schedule titles and timing. Muse can skip or move one reminder or stop a series. Automatic starts remain read-only. Ask Muse to refresh context and guide edition 7, then identify the rule by title, time and weekdays before making changes.

## Give Muse long-term planning access

After finishing your current timer, update to 1.12.0 or later with `git pull --ff-only origin main` and `bash install.sh`. Keep the existing private Serve route and management credential. Under **Settings → Setup & version → Connected planners → rest:manage**, enable the options you want.

- **Create and edit goals and reminder times** allows changing nonautomatic goals, including existing targets.
- **Manage courses, class times, assessments and prep tasks** allows access to course details, class slots and assessment deadlines, including linked preparation tasks. It excludes grades and attendance.
- **Plan and revise recurring Day routines** permits creating, revising and ending planner-created series, including series saved by an earlier management key. It leaves existing personal series, sleep and meal settings alone.

These are independent of **Allow day planning with this REST key**. Keep day planning on for availability, recent effort and conflict checks. Turning a permission off stops future calls under that permission. Existing records and their scheduled reminders stay in place. The ordinary management key still permits task edits. Rotating it resets optional permissions.

## Personal daily routine

In 1.14.0 or later, enable **Read daily routine and propose timing changes for approval** under **Connected planners → rest:manage**. This independent permission defaults off. The current key can read all saved profiles and dated exceptions, including historical dates. No key rotation or Tailscale change is needed. Turn it off to stop future configuration reads. Day planning still shows individual busy intervals if enabled.

Ask Muse to refresh the guide and read GET `/v1/daily_routine` before planning. The API has no write method for this configuration. Muse can submit one suggestion at a time. In **Day**, review the affected schedule, old and new times and the reason. **Approve** validates and saves the change. **Reject** leaves your settings alone. A manual routine change invalidates a pending suggestion. Turning off this permission or replacing the REST key clears the proposal. Existing 1.13 routine readers can now propose changes without a new key. No remote approval endpoint exists.

## Stop or troubleshoot

- **Revoke** the REST row in Focusdesk to cut off new authenticated calls immediately. Remove the credential and recurring jobs in the planner too. Revocation leaves existing reminders intact.
- Run `bash setup-planner.sh off` before uninstalling or repurposing the port. Verify `sudo tailscale serve status` no longer lists Focusdesk. This leaves Tailscale installed. If another route prevents automatic cleanup, inspect the configuration with the network owner. For a dedicated private route use `sudo tailscale serve --bg --https=443 http://127.0.0.1:48271 off`. For a public route substitute `funnel` for `serve`. Then run `systemctl --user disable --now focusdesk-api.service`. Avoid global reset commands.
- Check `systemctl --user status focusdesk.service focusdesk-api.service` and `journalctl --user -u focusdesk-api.service -n 30`. Successful new writes log the operation and task ID. The desktop also saves a transaction receipt. No request body is needed in a support report.
- A local `curl -i http://127.0.0.1:48271/v1/context` without a token should return 401. A public 502 generally means the local service is unavailable. A 503 may mean the desktop is unavailable. A 429 means wait a minute. The API allows 120 requests per rolling minute across callers and four simultaneous requests. A busy public endpoint can prevent legitimate calls. Turn off Funnel if unexpected traffic persists.

## Handoff for Codex running on the laptop

> Use the existing Focusdesk checkout. Preserve local changes, fast-forward main if clean and read docs/remote-planner.md. Check for an active focus session, existing Tailscale Serve/Funnel routes and port conflicts before making changes. Install Focusdesk and run bash setup-planner.sh serve as the normal COSMIC user. Let me handle sudo, Tailscale login and any network policy approvals. Never view or collect the REST key. Verify user services, exact HTTPS hostname and anonymous HTTP 401 locally and via HTTPS. Tell me the bare hostname and stop before credential entry. Do not reset other routes or alter firewall rules.
