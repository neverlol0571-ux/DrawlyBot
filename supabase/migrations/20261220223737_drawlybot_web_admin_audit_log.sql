create table if not exists drawlybot.web_admin_audit_log (
  event_id uuid primary key default gen_random_uuid(),
  occurred_at timestamptz not null default now(),
  actor_telegram_id bigint not null check (actor_telegram_id > 0),
  actor_role text not null check (actor_role in ('developer', 'client')),
  action text not null check (action in ('status_viewed')),
  outcome text not null check (outcome in ('success', 'unavailable'))
);

create index if not exists web_admin_audit_log_occurred_at_idx
  on drawlybot.web_admin_audit_log (occurred_at desc);

alter table drawlybot.web_admin_audit_log enable row level security;
revoke all on table drawlybot.web_admin_audit_log from public, anon, authenticated, service_role;

create or replace function public.drawlybot_web_audit_event(
  p_actor_telegram_id bigint,
  p_actor_role text,
  p_action text,
  p_outcome text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_actor_telegram_id is null or p_actor_telegram_id <= 0
     or p_actor_role not in ('developer', 'client')
     or p_action not in ('status_viewed')
     or p_outcome not in ('success', 'unavailable') then
    raise exception 'invalid_audit_event';
  end if;

  insert into drawlybot.web_admin_audit_log (
    actor_telegram_id, actor_role, action, outcome
  ) values (
    p_actor_telegram_id, p_actor_role, p_action, p_outcome
  );
end;
$$;

revoke all on function public.drawlybot_web_audit_event(bigint, text, text, text) from public, anon, authenticated;
grant execute on function public.drawlybot_web_audit_event(bigint, text, text, text) to service_role;
