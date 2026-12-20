alter table drawlybot.web_admin_audit_log
  drop constraint if exists web_admin_audit_log_action_check;

alter table drawlybot.web_admin_audit_log
  add constraint web_admin_audit_log_action_check
  check (action in ('status_viewed', 'audit_viewed'));

create or replace function public.drawlybot_web_audit_recent(p_limit integer default 50)
returns table (
  event_id uuid,
  occurred_at timestamptz,
  actor_telegram_id bigint,
  actor_role text,
  action text,
  outcome text
)
language sql
stable
security definer
set search_path = ''
as $$
  select
    log.event_id,
    log.occurred_at,
    log.actor_telegram_id,
    log.actor_role,
    log.action,
    log.outcome
  from drawlybot.web_admin_audit_log as log
  order by log.occurred_at desc, log.event_id desc
  limit least(greatest(coalesce(p_limit, 50), 1), 100);
$$;

revoke all on function public.drawlybot_web_audit_recent(integer) from public, anon, authenticated;
grant execute on function public.drawlybot_web_audit_recent(integer) to service_role;
