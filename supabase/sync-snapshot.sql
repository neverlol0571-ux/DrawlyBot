-- DrawlyBot cloud giveaway snapshot RPC.
-- The Edge Function calls this with the server-side service_role key after hashing
-- and validating the shared control key against drawlybot.device_auth.

create table if not exists drawlybot.user_moderation (
  telegram_id bigint primary key,
  username text,
  display_name text not null default '',
  first_seen timestamptz not null default now(),
  last_seen timestamptz not null default now(),
  blocked boolean not null default false,
  banned boolean not null default false,
  updated_at timestamptz not null default now()
);

create or replace function public.drawlybot_sync_snapshot(
  p_action text,
  p_device_id text,
  p_payload jsonb default '{}'::jsonb,
  p_token_hash text default ''
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_g jsonb;
  v_p jsonb;
  v_u jsonb;
  v_result jsonb;
begin
  if not exists (
    select 1 from drawlybot.device_auth
    where singleton = true and secret_hash = p_token_hash
  ) then
    raise exception 'unauthorized';
  end if;

  if p_action = 'get' then
    select jsonb_build_object(
      'giveaways', coalesce((
        select jsonb_agg(to_jsonb(g) order by g.giveaway_id)
        from drawlybot.giveaways g
      ), '[]'::jsonb),
      'participants', coalesce((
        select jsonb_agg(to_jsonb(p) order by p.giveaway_id, p.entry_number)
        from drawlybot.participants p
      ), '[]'::jsonb),
      'users', coalesce((
        select jsonb_agg(jsonb_build_object(
          'telegram_id',u.telegram_id,'username',u.username,
          'display_name',u.display_name,'first_seen',u.first_seen,
          'last_seen',u.last_seen,'blocked',u.blocked,'banned',u.banned
        ) order by u.telegram_id)
        from drawlybot.user_moderation u
      ), '[]'::jsonb)
    ) into v_result;
    return v_result;
  elsif p_action = 'sync' then
    if not exists (
      select 1 from drawlybot.bot_control
      where singleton = true
        and leader_device_id = p_device_id
        and lease_expires_at > now()
    ) then
      raise exception 'not_leader';
    end if;

    for v_g in
      select value from jsonb_array_elements(coalesce(p_payload->'giveaways', '[]'::jsonb))
    loop
      insert into drawlybot.giveaways(
        giveaway_id, title, description, status, max_winners,
        scheduled_close_at, closed_at, drawn_at, winner_ids,
        local_revision, source_device_id, payload, updated_at
      ) values (
        v_g->>'giveaway_id',
        coalesce(v_g->>'title',''),
        nullif(v_g->>'description',''),
        coalesce(v_g->>'status','open'),
        greatest(1,coalesce((v_g->>'max_winners')::integer,1)),
        nullif(v_g->>'scheduled_close_at','')::timestamptz,
        nullif(v_g->>'closed_at','')::timestamptz,
        nullif(v_g->>'drawn_at','')::timestamptz,
        array(select jsonb_array_elements_text(coalesce(v_g->'winner_ids','[]'::jsonb))::bigint),
        greatest(1,coalesce((v_g->>'local_revision')::bigint,1)),
        p_device_id,
        coalesce(v_g->'payload','{}'::jsonb),
        now()
      )
      on conflict (giveaway_id) do update set
        title=excluded.title,
        description=excluded.description,
        status=excluded.status,
        max_winners=excluded.max_winners,
        scheduled_close_at=excluded.scheduled_close_at,
        closed_at=excluded.closed_at,
        drawn_at=excluded.drawn_at,
        winner_ids=excluded.winner_ids,
        local_revision=drawlybot.giveaways.local_revision+1,
        source_device_id=p_device_id,
        payload=excluded.payload,
        updated_at=now();
    end loop;

    for v_p in
      select value from jsonb_array_elements(coalesce(p_payload->'participants', '[]'::jsonb))
    loop
      insert into drawlybot.participants(
        giveaway_id, telegram_id, username, display_name, entry_number, created_at
      ) values (
        v_p->>'giveaway_id',
        (v_p->>'telegram_id')::bigint,
        nullif(v_p->>'username',''),
        coalesce(v_p->>'display_name',''),
        greatest(1,coalesce((v_p->>'entry_number')::integer,1)),
        coalesce(nullif(v_p->>'created_at','')::timestamptz,now())
      )
      on conflict (giveaway_id,telegram_id) do update set
        username=excluded.username,
        display_name=excluded.display_name,
        entry_number=excluded.entry_number;
    end loop;

    for v_u in
      select value from jsonb_array_elements(coalesce(p_payload->'users','[]'::jsonb))
    loop
      insert into drawlybot.user_moderation(
        telegram_id,username,display_name,first_seen,last_seen,blocked,banned,updated_at
      ) values (
        (v_u->>'telegram_id')::bigint,nullif(v_u->>'username',''),
        coalesce(v_u->>'display_name',''),
        coalesce(nullif(v_u->>'first_seen','')::timestamptz,now()),
        coalesce(nullif(v_u->>'last_seen','')::timestamptz,now()),
        coalesce((v_u->>'blocked')::boolean,false),
        coalesce((v_u->>'banned')::boolean,false),now()
      )
      on conflict (telegram_id) do update set
        username=excluded.username,display_name=excluded.display_name,
        last_seen=greatest(drawlybot.user_moderation.last_seen,excluded.last_seen),
        blocked=excluded.blocked,banned=excluded.banned,updated_at=now();
    end loop;

    return jsonb_build_object(
      'ok', true,
      'giveaways', jsonb_array_length(coalesce(p_payload->'giveaways','[]'::jsonb)),
      'participants', jsonb_array_length(coalesce(p_payload->'participants','[]'::jsonb)),
      'users', jsonb_array_length(coalesce(p_payload->'users','[]'::jsonb))
    );
  end if;

  raise exception 'unsupported_action';
end;
$$;

revoke all on function public.drawlybot_sync_snapshot(text,text,jsonb,text) from public, anon, authenticated;
grant execute on function public.drawlybot_sync_snapshot(text,text,jsonb,text) to service_role;


revoke all on table drawlybot.user_moderation from public, anon, authenticated;
grant select, insert, update on table drawlybot.user_moderation to service_role;
