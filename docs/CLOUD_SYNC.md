# DrawlyBot cloud control

Target Supabase project: `WILDRIFT-Cloud` (`fiutbhvdgrndtntdtojq`).

The DrawlyBot tables live in the dedicated `drawlybot` schema. RLS is enabled on the schema's tables. The Android app must never contain the Supabase service-role key.

## Control path

Android devices call the `drawlybot-sync` Edge Function with a per-installation shared control key in the Authorization bearer header. The function hashes the supplied key with SHA-256 and calls the restricted `public.drawlybot_control` RPC using the server-side service-role key. The RPC validates the hash against `drawlybot.device_auth` before it accepts commands.

Supported actions:
- `status`: fetch desired state, current leader lease and device status.
- `heartbeat`: refresh a device's online status and runtime state.
- `request`: enqueue start, stop or restart.
- `claim`: atomically acquire/renew the single active polling lease.
- `poll`: claim the next command only for the current lease holder.
- `complete`: acknowledge a command.
- `release`: relinquish the active lease.

## Safety and rollout

- The Edge Function is deployed with JWT verification disabled only because it performs its own bearer-key validation.
- The RPC is SECURITY DEFINER with a fixed empty search_path and EXECUTE revoked from PUBLIC, anon and authenticated; only service_role can invoke it.
- Do not ship the service-role key in the APK or Python package.
- The device-auth hash still needs secure provisioning before the endpoint can authorize any device. Until that is done, requests fail closed.
- The Android foreground service still needs its cloud heartbeat/command poll loop, durable device ID and encrypted control-key setting. The two-phone control feature is not complete until that client implementation is shipped and tested.
- One device must hold the lease at a time. Never run two Telegram polling loops for the same bot token concurrently.
- A stopped bot still needs the lightweight control service alive if it must receive remote start commands. The app must distinguish “bot stopped” from “cloud control agent stopped”.

