select r.id, r.name, count(s.id) as sessions, max(s.started_at) as last_started
from rooms r
join sessions s on s.room_id = r.id
where r.status = 'active' and s.status in ('active', 'paused')
group by r.id, r.name
having count(s.id) > 3
order by last_started desc;
