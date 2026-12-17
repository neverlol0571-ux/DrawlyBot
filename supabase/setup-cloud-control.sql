-- Run once in Supabase SQL Editor to provision the shared DrawlyBot device-control key.
-- Keep the raw key out of GitHub. Enter it only in the encrypted cloud-key field on both phones.
insert into drawlybot.device_auth(singleton, secret_hash, rotated_at)
values (
  true,
  '2d4ece457663513752a99871bdd908c9865679e440dfa5c943b43c7ded6a4da6',
  now()
)
on conflict (singleton) do update
set secret_hash = excluded.secret_hash,
    rotated_at = now();
