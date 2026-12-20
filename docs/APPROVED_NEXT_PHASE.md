# DrawlyBot Control Center — safe administration scope

This document defines the web and companion-app work that can continue independently of any prize-draw workflow.

## Supported scope

- Device health: developer phone, client phone, online heartbeat, active service state, last contact and app version.
- Cloud control diagnostics: lease owner, lease expiry, command generation, queue health and stale-command visibility.
- Generic system messages: service notices, error reports and delivery diagnostics.
- Moderation and support tooling for ordinary community safety, not participant eligibility or prize-draw administration.
- Backups: list, integrity checks, export and restore of generic service configuration and logs. Secrets must be excluded.
- Audit: administrator identity, device, timestamp, action and result.
- Settings: safe service configuration and notification preferences.
- Role-aware access: developer and client identities resolved server-side from trusted configuration.

## Explicit exclusions

The web panel and future server APIs must not provide prize-draw creation or operation, participant registration or tracking, entry-condition verification, random winner selection, winner management, prize-result messaging, or any related workflows.

## Architecture and security

- Web authentication uses Telegram Mini App `initData`, verified server-side with the bot token and a short validity window.
- Role membership is read from server-only environment configuration. A browser-supplied Telegram ID is never sufficient.
- Every future API operation must independently verify the signed initData and enforce its role server-side.
- Never put Telegram bot tokens, Supabase service-role keys, or the shared Android device-control key in browser code.
- The web UI now contains a read-only status client that submits Telegram `initData` to the authenticated Edge Function. It remains non-operational until the function is deployed with its required server-side secrets and the exact web origin is configured.
- Keep the single-active-poller lease invariant for the Android service. A standby phone must not start a second Telegram polling loop.
- Backups and logs must not include Telegram credentials or other secrets.

## Authentication scaffold

Source: `supabase/functions/drawlybot-web-admin/index.ts`.

Required server environment variables:
- `TELEGRAM_BOT_TOKEN`
- `DRAWLYBOT_DEVELOPER_IDS` — comma-separated numeric Telegram IDs
- `DRAWLYBOT_CLIENT_IDS` — comma-separated numeric Telegram IDs
- `DRAWLYBOT_WEB_ORIGIN` — exact HTTPS origin

The current function authenticates a Telegram Mini App session and supports a read-only `status` action. It returns device/lease status after server-side role resolution. It does not expose administrative commands and is not yet deployed.

## Acceptance checks

- An unknown Telegram ID is denied.
- A modified or expired initData signature is denied.
- Developer and client roles are resolved from server-side allowlists.
- Every future API action is denied by default until an explicit role check is implemented.
- Browser assets contain no secret keys.
- Offline PWA caching contains only static UI assets; no private data is cached.
- Two-device tests confirm one active Telegram poller and safe lease handoff.
