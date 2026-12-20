# DrawlyBot Control Center

DrawlyBot is being maintained here as a general-purpose administration and device-operations project. The supported development scope is limited to device health, secure administrator identity, service diagnostics, system messages, settings, audit records, and safe backup handling.

Legacy application components may remain in the repository, but this documentation does not describe or support prize-draw workflows, participant handling, or winner selection. Those features are outside the maintained scope.

## Current components

- `android/` — Android companion application sources and foreground device-control service.
- `android/developer/` — developer companion module.
- `android/logviewer/` — companion log viewer.
- `web/` — responsive Control Center design foundation and static PWA shell. It is not a live administrative panel and has no administrative API connection.
- `supabase/functions/drawlybot-web-admin/` — Telegram Mini App authentication scaffold. It verifies signed `initData` and resolves roles from server-only allowlists. It currently supports session authentication only.
- `docs/APPROVED_NEXT_PHASE.md` — supported scope and security acceptance criteria.
- `docs/CLOUD_SYNC.md` — device-control architecture and rollout notes.

## Security model

- Telegram Mini App `initData` is verified on the server using the Telegram bot token.
- Developer and client roles are resolved from server-side numeric Telegram ID allowlists.
- Browser-supplied user IDs and permission arrays are not authorization evidence.
- Every future API operation must independently authenticate the request and enforce its role server-side.
- Never put a Telegram bot token, Supabase service-role key, or Android device-control key in browser assets.
- Keep the single-active-poller lease invariant: two devices must never run the same Telegram polling session concurrently.
- Backups and diagnostic exports must exclude credentials and secret values.

## Authentication environment

The Edge Function requires these server-side environment variables:

- `TELEGRAM_BOT_TOKEN`
- `DRAWLYBOT_DEVELOPER_IDS` — comma-separated numeric Telegram IDs.
- `DRAWLYBOT_CLIENT_IDS` — comma-separated numeric Telegram IDs.
- `DRAWLYBOT_WEB_ORIGIN` — exact HTTPS origin allowed to call the function.

The authentication scaffold is not considered deployed until these values are configured securely and the function is deployed. It currently returns a verified session and role only; it does not expose administrative data or commands.

## CI and Android builds

Python checks run through GitHub Actions. Android builds use `.github/workflows/android.yml` and are triggered by relevant Android or bot-source changes, or manually through GitHub Actions.

A successful Python workflow is not evidence that an APK was built. A successful debug APK build is not a signed release. Release APKs require a persistent signing key configured as GitHub Actions secrets. Never commit keystores, passwords, bot tokens, or cloud keys.

## Local checks

Run Python tests with:

```bash
python -m unittest discover -s tests -v
```

Android builds should be validated through the Android workflow, and the generated artifact should be checked for the intended application ID and signing certificate before installation.

## Next development focus

1. Complete server-side role enforcement for generic administration endpoints.
2. Add authenticated, read-only device and service status.
3. Add audited generic settings and system-message operations.
4. Implement safe backup metadata and integrity checks without exposing secrets.
5. Validate two-device lease handoff and recovery.
6. Connect the web UI only after the API and authorization tests pass.

The web design foundation must not be presented as a functioning admin panel until those checks are complete.


## Read-only web status API

The web-admin Edge Function accepts the `status` action after validating Telegram Mini App `initData` and resolving the developer/client role from server-only allowlists. It calls `public.drawlybot_web_status()` using the server-side Supabase service-role key. The SQL function returns only device presence, app version, reported service state, and lease/control metadata; it omits device credentials and error payloads.

The RPC is executable by `service_role` only. It is not granted to `anon` or `authenticated`. The Edge Function is source code only until its required secrets are configured and it is deployed. The web UI is still not connected to it.


The Control Center includes a read-only Telegram Mini App status client. It is not live until the `drawlybot-web-admin` Edge Function is deployed and configured with its server-side secrets and exact HTTPS origin. No service-role key or device-control credential is shipped to the browser.
