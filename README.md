# DrawlyBot Control Center

DrawlyBot is being maintained here as a general-purpose administration and device-operations project. The supported scope is device health, secure administrator identity, service diagnostics, system messages, settings, audit records, and safe backup handling.

Legacy application components may remain in the repository, but this documentation does not describe or support prize-draw workflows, participant handling, or winner selection. Those features are outside the maintained scope.

## Current components

- `android/` — Android companion application sources and foreground device-control service.
- `android/developer/` — developer companion module.
- `android/logviewer/` — companion log viewer.
- `web/` — responsive Control Center PWA shell with a read-only Telegram Mini App status client.
- `supabase/functions/drawlybot-web-admin/` — server-side Telegram Mini App authentication and read-only device status endpoint.
- `supabase/migrations/20261220212904_drawlybot_web_status_rpc.sql` — service-role-only status RPC.
- `tests/test_web_admin_assets.py` — browser asset security and inline JavaScript syntax checks.
- `docs/APPROVED_NEXT_PHASE.md` — supported scope and security acceptance criteria.
- `docs/CLOUD_SYNC.md` — device-control architecture and rollout notes.
- `docs/ANDROID_SIGNING_RECOVERY.md` — signing-key incident status and safe Android release recovery gates.

## Current status

The web client submits Telegram Mini App `initData` to the Supabase Edge Function and requests only the read-only `status` action. It refreshes while the Telegram Mini App is visible and renders device heartbeat, app version, online status, and desired service state.

The Edge Function source is in GitHub but has not been deployed to Supabase. It requires the server-side secrets below and a verified HTTPS origin before the web client can display live status. Until deployment, the UI intentionally shows an unavailable state.

## Security model

- Telegram Mini App `initData` is verified on the server using the Telegram bot token and a short validity window.
- Developer and client roles are resolved from server-side numeric Telegram ID allowlists.
- Browser-supplied user IDs and permission arrays are not authorization evidence.
- The status RPC is executable by `service_role` only. It is not granted to `PUBLIC`, `anon`, or `authenticated`.
- The browser receives no Supabase secret/service-role key, Telegram bot token, or Android device-control credential.
- Private API responses use `Cache-Control: no-store` and are not written to browser storage or the PWA cache.
- Keep the single-active-poller lease invariant: two devices must never run the same Telegram polling session concurrently.
- Backups and diagnostic exports must exclude credentials and secret values.

## Authentication environment

The Edge Function requires these server-side environment variables:

- `TELEGRAM_BOT_TOKEN`
- `DRAWLYBOT_DEVELOPER_IDS` — comma-separated numeric Telegram IDs.
- `DRAWLYBOT_CLIENT_IDS` — comma-separated numeric Telegram IDs.
- `DRAWLYBOT_WEB_ORIGIN` — exact HTTPS origin allowed to call the function.

Supabase provides `SUPABASE_SECRET_KEYS` to Edge Functions on current projects; the function reads the default secret key from it. It also supports the legacy `SUPABASE_SERVICE_ROLE_KEY` environment variable for compatibility. Neither value belongs in browser code or Git.

## CI and Android builds

Python checks run through GitHub Actions, including Deno type-checking of the Edge Function and tests for the static web assets. Android builds use `.github/workflows/android.yml` and are triggered by relevant Android or bot-source changes, or manually through GitHub Actions.

A successful Python workflow is not evidence that an APK was built. A successful debug APK build is not a signed release. Release APKs require a persistent signing key configured as GitHub Actions secrets. Never commit keystores, passwords, bot tokens, or cloud keys.

## Local checks

Run Python tests with:

```bash
python -m unittest discover -s tests -v
```

Android builds should be validated through the Android workflow, and the generated artifact should be checked for the intended application ID and signing certificate before installation.

## Next development focus

1. Configure and deploy the read-only status Edge Function securely.
2. Test developer, client, unknown, expired, and tampered Telegram identities.
3. Add audited generic diagnostics and system-message reads.
4. Implement safe backup metadata and integrity checks without exposing secrets.
5. Validate two-device lease handoff and recovery.
6. Add write operations only after explicit server-side role checks and audit tests.

The web panel must remain read-only until each additional API operation has complete server-side authorization and tests.
