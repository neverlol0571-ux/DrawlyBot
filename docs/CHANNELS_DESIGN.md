# Channel requirements architecture

## Channel types

DrawlyBot separates channels into two independent types. A channel can be configured in one or both registries, but each registry keeps its own behavior and validation.

### Sponsor channels

Sponsor channels are channels where DrawlyBot must verify a participant's current Telegram membership using Bot API `getChatMember`.

Each sponsor channel record stores:
- Telegram chat ID (canonical identity; usernames and invite links are lookup/display values only);
- display title and public/invite URL;
- owner scope: developer or client;
- access state: pending, accessible, missing_admin_rights, inaccessible, or invalid;
- last successful access check timestamp and diagnostic message.

When a developer or client adds a sponsor channel, the bot resolves the link and probes access. A channel is marked verifiable only if the bot can resolve it and has administrator rights. If not, the UI shows the exact channels requiring the bot to be added as an administrator, with their links and a retry action. Recheck never deletes the channel record. Duplicate channel IDs are rejected or merged without creating duplicate requirements.

At giveaway creation, selected sponsor channels are validated again. A giveaway cannot be published with a required sponsor channel whose membership cannot be checked. During entry, every selected sponsor membership is checked with `getChatMember`; non-members are shown the missing channels and can retry through the same giveaway deep link.

Developer and client registries remain separate. A client may use its own sponsor channels and explicitly selected developer sponsor channels; no developer channel is silently injected into every client giveaway.

### Referral channels

Referral channels do not use sponsor-channel membership checks and do not require the bot to be an administrator.

Each referral campaign receives a unique tracked route. The route records a participant's explicit bot interaction, campaign/channel identity, Telegram user ID, and timestamp before opening the destination channel. A recorded click or bot-start event is never labelled as proof of subscription.

Referral verification is represented as separate evidence states:
- clicked / bot-started: a tracked referral action occurred;
- joined_confirmed: Telegram provided a reliable join event or an independently verifiable membership result;
- unverified: the participant's actual subscription cannot be established.

A public `t.me/channel` link click cannot be observed by a Telegram bot. A bot deep-link intermediary can track an explicit interaction, but cannot prove that the user subscribed or remained subscribed. The UI and giveaway rules must state this distinction clearly. Do not invent verification or grant a subscription check based only on a click.

## Giveaway integration

- Sponsor and referral requirements are stored separately and selected independently per giveaway.
- Duplicate destinations are deduplicated by canonical Telegram chat ID when available; unresolved referral URLs remain distinct until normalized.
- Organizer ownership (developer/client) is retained and results continue to be delivered to the creator.
- Cloud snapshots and local backup/restore include channel registries, campaign links, and giveaway requirement associations.
- Loss of bot administrator rights changes sponsor channel state to inaccessible and blocks new entries that require it until the organizer rechecks or removes that requirement. Existing participant records are preserved.

## Security and reliability

- Never treat a channel username or URL alone as proof of access or membership.
- Never treat a referral click as proof of subscription.
- Do not silently downgrade an unavailable sponsor check to a click check.
- Do not expose private invite links to users who are not meant to see them.
- Keep developer and client permissions separate; client changes must not edit developer-owned records.
