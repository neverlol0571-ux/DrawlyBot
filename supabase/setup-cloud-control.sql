-- Run once in Supabase SQL Editor to provision the shared DrawlyBot device-control key.
-- Keep the raw key out of GitHub. Enter it only in the encrypted cloud-key field on both phones.
insert into drawlybot.device_auth(singleton, secret_hash, rotated_at)
values (
  true,
  'd063c09a361ef5348e5c988a19160f039018e58ab4fe5c416c9ac5e47617b9b2',
  now()
)
on conflict (singleton) do update
set secret_hash = excluded.secret_hash,
    rotated_at = now();
