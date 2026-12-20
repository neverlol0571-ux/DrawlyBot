# Web Admin authentication and deployment test plan

This checklist is required before the read-only Control Center is treated as operational.

## Preconditions

- Configure `TELEGRAM_BOT_TOKEN`, `DRAWLYBOT_DEVELOPER_IDS`, `DRAWLYBOT_CLIENT_IDS`, and the exact `DRAWLYBOT_WEB_ORIGIN` as Edge Function secrets.
- Do not place secret values in Git, issue comments, browser code, screenshots, or chat.
- Deploy only after confirming the function source and the status RPC are present in the intended Supabase project.
- Keep the browser API read-only during this phase.

## Authentication negative tests

| Case | Expected result |
|---|---|
| Missing or empty `initData` | HTTP 401 |
| Missing/malformed hash | HTTP 401 |
| One character changed after signing | HTTP 401 |
| Duplicate query parameter | HTTP 401 |
| Missing user object or invalid numeric ID | HTTP 401 |
| Expired `auth_date` (older than 10 minutes) | HTTP 401 |
| Timestamp more than 30 seconds in the future | HTTP 401 |
| Valid signature for ID in neither allowlist | HTTP 403 |
| Request from an origin other than the configured exact origin | HTTP 403 |
| Non-JSON request body | HTTP 415 |
| Body larger than the configured limit | HTTP 413 |
| Unsupported action | HTTP 400 |

## Role tests

- A valid developer ID resolves to `developer`.
- A valid client ID resolves to `client`.
- An ID in neither list is denied.
- If an ID accidentally appears in both lists, developer precedence is explicit and must be reviewed as an intentional configuration choice.
- Browser-provided IDs or permissions must never influence authorization.
- The current `session` response's permissions are display metadata only; they do not grant API access.

## Status API tests

- A valid developer session and valid client session can each read the same minimal status endpoint.
- An unavailable RPC or missing server secret returns a generic unavailable response, not secret/configuration details.
- Response headers include `Cache-Control: no-store`.
- Status payload contains no device credential, Telegram token, secret key, authorization header, raw error payload, or private user data.
- Browser storage and service-worker caches contain no private status response.

## Two-device checks

- Both registered devices appear with correct online/offline classification.
- A heartbeat older than the server's freshness window is displayed offline.
- Lease owner and desired service state agree with the Android service's reported state.
- Network interruption and recovery do not create two active polling instances.
- These checks must be performed without enabling prize-draw or random-winner workflows.

## Release gate

Do not enable write operations, device commands, backup restore, or settings changes from the web panel until each new endpoint has its own server-side role checks, input validation, audit record, and automated tests. A successful CI run is not proof of a deployed Edge Function or a signed Android APK.
