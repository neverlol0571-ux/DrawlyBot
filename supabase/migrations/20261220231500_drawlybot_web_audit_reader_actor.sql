create or replace function public.drawlybot_web_audit_recent(
  p_limit integer default 50,
  p_actor_telegram_id bigint default null,
  p_actor_role text default null
)
returns table (
  event_id uuid,
  occurred_at timestamptz,
  actor_telegram_id bigint,
  actor_role text,
  action text,
  outcome text
)
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_actor_telegram_id is null or p_actor_telegram_id <= 0
     or p_actor_role <> 'developer' then
    raise exception 'invalid_audit_actor';
  end if;

  insert into drawlybot.web_admin_audit_log (
    actor_telegram_id, actor_role, action, outcome
  ) values (
    p_actor_telegram_id, 'developer', 'audit_viewed', 'success'
  );

  return query
    select log.event_id, log.occurred_at, log.actor_telegram_id,
           log.actor_role, log.action, log.outcome
    from drawlybot.web_admin_audit_log as log
    order by log.occurred_at desc, log.event_id desc
    limit least(greatest(coalesce(p_limit, 50), 1), 100);
end;
$$;

revoke all on function public.drawlybot_web_audit_recent(integer, bigint, text) from public, anon, authenticated;
grant execute on function public.drawlybot_web_audit_recent(integer, bigint, text) to service_role;
