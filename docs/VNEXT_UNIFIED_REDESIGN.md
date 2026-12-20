# DrawlyBot vNext — unified visual redesign

## Product direction

The next release is a single, polished DrawlyBot Android application. The three existing APK modules remain build targets during migration, but the main app becomes the primary experience. Do not publish APKs until the complete release candidate is built, checked, and packaged as one archive.

## Visual system

- Consistent dark glass interface across Android, embedded web panel, and Telegram bot messages.
- Base palette: near-black / deep purple surfaces, violet highlights, warm orange actions, restrained red for errors, green for healthy status.
- Soft gradients, translucent layered cards, subtle borders, rounded corners, clear typography, consistent iconography and spacing.
- Responsive layout: compact bottom navigation on phones; expanded navigation on larger screens.
- Accessibility: readable contrast, scalable text, descriptive labels, clear loading/empty/error states.
- Use the existing primary DrawlyBot app icon for every Android module and web/PWA icon family.

## One-app information architecture

1. **Главная** — bot status, current device, cloud connection, quick safe controls.
2. **Панель** — web control center embedded in the main app, with a secure Android-to-server authentication bridge; never inject cloud secrets into WebView.
3. **Логи** — live local log stream, filters, severity, search, export with secret redaction.
4. **Устройства** — device heartbeat, active leader, sync state, last contact.
5. **Уведомления** — unified in-app event inbox for service, connectivity, diagnostics, and sync events.
6. **Настройки** — cloud pairing, appearance, diagnostics, backup preferences.

## Telegram bot presentation

- Replace plain text-only admin responses with consistent formatted messages, concise headings, status indicators, and inline navigation buttons where supported.
- Keep messages readable in Telegram clients and provide a text fallback.
- Do not expose credentials, raw authorization headers, private tokens, or unredacted logs.
- Keep bot functionality within generic community/service administration; this release does not implement prize draws, entrant handling, or winner selection.

## Engineering sequence

1. Inventory all Android modules, Python bot entry points, web assets, and current icon resources.
2. Establish shared design tokens and component patterns.
3. Redesign the main Android app and consolidate log viewing/notifications into it.
4. Embed the web panel and implement server-verified app authentication; keep the browser read-only until every action has server-side authorization.
5. Redesign the standalone Developer and Logs companion apps with the same design system and icon while retaining compatibility during migration.
6. Redesign Telegram bot message templates and inline navigation.
7. Add tests for UI assets, auth boundaries, secret redaction, bot message formatting, and cloud sync.
8. Build and verify all three APKs, confirm package IDs/signatures/icons, then create one ZIP archive containing the three APKs, checksums, and release notes.

## Release gates

- No debug APK presented as a production release.
- No use of the old exposed signing key.
- No Supabase service-role key, Telegram bot token, or device-control credential in APK assets, WebView JavaScript, or repository.
- No new cloud credential is considered active until the server-side verifier and all required clients are configured consistently.
- Test on a real Android device before calling the release ready.
- Deliver only the final archive after all three APKs pass build and verification.
