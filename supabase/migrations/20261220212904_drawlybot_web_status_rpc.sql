CREATE OR REPLACE FUNCTION public.drawlybot_web_status()
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $function$
  SELECT jsonb_build_object(
    'control',
    COALESCE((
      SELECT jsonb_build_object(
        'desired_state', c.desired_state,
        'generation', c.generation,
        'leader_device_id', c.leader_device_id,
        'lease_expires_at', c.lease_expires_at,
        'updated_at', c.updated_at
      )
      FROM drawlybot.bot_control AS c
      WHERE c.singleton = true
    ), '{}'::jsonb),
    'devices',
    COALESCE((
      SELECT jsonb_agg(
        jsonb_build_object(
          'device_id', d.device_id,
          'device_name', d.device_name,
          'platform', d.platform,
          'app_version', d.app_version,
          'is_online', COALESCE(d.last_seen_at > now() - interval '30 seconds', false),
          'bot_state', d.bot_state,
          'last_seen_at', d.last_seen_at,
          'updated_at', d.updated_at
        )
        ORDER BY d.updated_at DESC
      )
      FROM drawlybot.device_nodes AS d
    ), '[]'::jsonb)
  );
$function$;

REVOKE ALL ON FUNCTION public.drawlybot_web_status() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.drawlybot_web_status() FROM anon;
REVOKE ALL ON FUNCTION public.drawlybot_web_status() FROM authenticated;
GRANT EXECUTE ON FUNCTION public.drawlybot_web_status() TO service_role;
