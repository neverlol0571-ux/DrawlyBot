# DrawlyBot device control and cloud synchronization

This document covers the supported generic administration scope: device presence, service state, lease ownership, command delivery, diagnostics, and safe configuration handling.

## Security boundary

- Android devices communicate with the cloud Edge Function using a paired-device control credential.
- The Edge Function validates the supplied credential and invokes restricted database procedures using server-side credentials.
- The Supabase service-role key must never be embedded in an APK, Python package, web asset, or client-visible configuration.
- Browser clients must not receive the Android device-control credential.
- The web administration function verifies Telegram Mini App `initData` server-side and resolves developer/client roles from server-only allowlists.
- Each future administrative API operation must repeat authentication and enforce its required role. A role or permissions array returned to the browser is for display only, never authorization.

## Device-control invariants

- At most one device may hold the active lease for a shared Telegram polling session.
- A standby device must not start a second polling loop while another device has a fresh heartbeat reporting the service as running.
- A new command generation supersedes older pending or claimed commands. Superseded rows remain available for audit.
- Polling returns only commands from the current generation.
- Completion is accepted only for the current generation.
- A device reports its final service state before releasing its lease.
- If cloud connectivity is lost repeatedly, the local polling service must stop before its lease can expire, preventing split-brain operation.
- Disabling cloud control must not silently leave a remote service running. The app should wait for confirmed stop; if confirmation fails, cloud control remains enabled and the user is informed.

## Status and diagnostics

The generic status surface may expose:
- Device identifier and app version.
- Last heartbeat and online/offline classification.
- Current lease owner and lease expiry.
- Current command generation and queue health.
- Service running/stopped state and last reported transition.
- Sanitized error summaries.

Do not expose bearer credentials, raw authorization headers, secret hashes, bot tokens, or private user data in status responses or logs.

## Web authentication scaffold

Source: `supabase/functions/drawlybot-web-admin/index.ts`.

Required server environment variables:
- `TELEGRAM_BOT_TOKEN`
- `DRAWLYBOT_DEVELOPER_IDS`
- `DRAWLYBOT_CLIENT_IDS`
- `DRAWLYBOT_WEB_ORIGIN`

The current function supports session authentication and a read-only `status` action. It validates Telegram's signed initialization data, checks its age, and resolves a role from server-side allowlists. The status action invokes the service-role-only status RPC; it does not expose settings, messages, backups, audit records, or device commands. The function has not been deployed and is not production-ready.

## Rollout checklist

1. Configure the required Edge Function secrets through the secure Supabase environment.
2. Deploy the authentication function and verify the exact HTTPS origin.
3. Test valid, expired, modified, and unauthorized Telegram initialization data.
4. Test developer and client identities independently, including an ID present in neither allowlist.
5. Implement each read or write endpoint with server-side role checks and audit logging.
6. Keep administrative APIs deny-by-default until the role matrix is tested.
7. Confirm browser bundles contain no service-role key or device-control credential.
8. Confirm PWA caching contains static assets only, never private API responses.
9. Test lease expiry, device handoff, network loss, and recovery with two devices.
10. Verify that backups exclude credentials and pass integrity checks before restore.

## Current limitations

- The web UI contains a read-only status client for Telegram Mini Apps. It refreshes while visible and displays an unavailable state until the Edge Function is deployed and configured with server-side secrets and the exact HTTPS origin.
- The Telegram Mini App function is an authentication scaffold, not a complete administration API.
- Do not infer that a successful Python CI run verifies Android compilation or APK signing.
- Do not enable browser-based control until authenticated endpoints, server-side role enforcement, and audit tests are complete.


## Read-only web status RPC

Migration `20261220212904_drawlybot_web_status_rpc` adds `public.drawlybot_web_status()`. It returns only:
- Device identifier/name, platform, app version, heartbeat-derived online status, reported service state, and timestamps.
- Desired service state, current generation, lease owner, lease expiry, and control update time.

It deliberately excludes device authentication hashes, Telegram tokens, raw errors, user records, and command payloads. The function uses a fixed empty search path and is executable only by `service_role`; execution is revoked from `PUBLIC`, `anon`, and `authenticated`.

The web-admin Edge Function's `status` action first validates signed Telegram Mini App data and the server-side developer/client allowlist, then invokes this RPC with the server-side service-role key. No service-role key is returned to the browser. The function has not yet been deployed. The static web UI is configured to call it, but live status remains unavailable until deployment and secret configuration are complete.


## Web UI status client

`web/index.html` now calls the authenticated Edge Function with Telegram Mini App `initData` and requests only the read-only `status` action. It renders returned device names, versions, heartbeat times, online status, and desired service state using DOM text nodes. It does not store credentials or cache private API responses. The UI displays an unavailable state if opened outside Telegram or if the API is not deployed/configured.


## Open database security item

A direct catalog check on the connected project reports row-level security disabled for `drawlybot.user_moderation`. This was left unchanged because enabling RLS without reviewing the app's read/write paths and adding suitable policies could break legitimate server-side operations. Before exposing this table through any client-facing API, audit all access paths, decide which server role owns each operation, then enable RLS and add narrowly scoped policies. Do not treat the absence of a current Supabase advisor warning as proof that the table is protected.
