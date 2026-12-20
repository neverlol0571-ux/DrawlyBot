# DrawlyBot cloud control

Target Supabase project: `WILDRIFT-Cloud` (`fiutbhvdgrndtntdtojq`).

The DrawlyBot tables live in the dedicated `drawlybot` schema. RLS is enabled on the schema's tables. The Android app must never contain the Supabase service-role key.

## Control path

Android devices call the `drawlybot-sync` Edge Function with a per-installation shared control key in the Authorization bearer header. The function hashes the supplied key with SHA-256 and calls the restricted `public.drawlybot_control` RPC using the server-side service-role key. The RPC validates the hash against `drawlybot.device_auth` before it accepts commands.

Supported actions:
- `status`: fetch desired state, current leader lease and device status.
- `sync_snapshot` / `get_snapshot`: transfer giveaway, participant and winner data through the authenticated single-leader snapshot RPC.
- `heartbeat`: refresh a device's online status and runtime state.
- `request`: enqueue start, stop or restart.
- `claim`: atomically acquire/renew the single active polling lease.
- `poll`: claim the next command only for the current lease holder.
- `complete`: acknowledge a command.
- `release`: relinquish the active lease.

## Safety and rollout

- The Edge Function is deployed with JWT verification disabled only because it performs its own bearer-key validation.
- The RPC is SECURITY DEFINER with a fixed empty search_path and EXECUTE revoked from PUBLIC, anon and authenticated; only service_role can invoke it.
- Do not ship the service-role key in the APK or Python package. The Android app only sends the shared DrawlyBot control key to the Edge Function.
- The device-auth hash must be provisioned before pairing works. Run `supabase/setup-cloud-control.sql` once in the Supabase SQL Editor, then enter the matching raw key in the encrypted cloud-key field on both phones.
- The Android foreground service now includes a cloud heartbeat/lease/command polling loop, a persistent per-installation device ID, and an encrypted control-key field. Both phones must keep DrawlyBot's foreground cloud-control service active; the second phone can stay in standby while the elected leader runs Telegram polling.
- The `drawlybot.device_auth` singleton must contain the SHA-256 hash of the shared control key before pairing works. The current project inspection showed this table has no provisioned key yet, so the app will reject cloud calls until the key is provisioned securely.
- The elected leader uploads a giveaway snapshot every 30 seconds; standby devices download and merge it. This synchronizes giveaway records, participants, winner results and scheduled-close state. Local SQLite export/restore remains available from the Android settings panel. Telegram credentials are deliberately excluded from backup files.
- The current snapshot sync does not mirror every transient delivery queue or Telegram bot session; those remain local to the active leader. The local backup file is the full SQLite backup and includes those queues.
- One device must hold the lease at a time. Never run two Telegram polling loops for the same bot token concurrently.
- A stopped bot still needs the lightweight control service alive if it must receive remote start commands. The app must distinguish “bot stopped” from “cloud control agent stopped”.


## Generation-safe command handoff (2026-12-21)

The live control RPC now tracks a monotonically increasing `generation` on every command:
- A new start/stop/restart request supersedes older pending or claimed commands without deleting their audit rows.
- Poll only returns a command from the current generation.
- Completion is accepted only for the current generation.
- A start/restart request from a standby device is rejected while another device has a fresh heartbeat reporting the bot as running.
- A stopped bot with no pending command releases its lease, so either paired device can become the next leader.
- Status derives `is_online` from a recent heartbeat (30-second window), rather than trusting a stale stored boolean.
- The Android service reports final bot state before lease release and stops its local poller after repeated cloud failures before the lease can expire.
- Disabling cloud control now requests and waits for a confirmed global stop. If confirmation fails, cloud control stays enabled.

The migration was applied to the live project on 2026-12-21. Old pending/claimed commands were marked failed with a superseded reason, not deleted. Existing desired state and giveaway data were not reset.

## Important operational constraint

A browser must not receive the shared device-control key or Supabase service-role key. The web control center must authenticate the Telegram Mini App signature server-side and resolve developer/client roles from trusted server configuration. The web UI currently exists as a design foundation only; it is not connected to administrative APIs yet.
