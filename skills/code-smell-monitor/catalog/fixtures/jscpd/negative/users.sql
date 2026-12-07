insert into audit_log (actor, action, target_table, target_id, payload, recorded_at)
select 'system', 'nightly-cleanup', 'sessions', s.id,
       jsonb_build_object('status', s.status, 'ended_at', s.ended_at),
       now()
from sessions s
where s.ended_at < now() - interval '30 days'
  and s.status = 'closed';
