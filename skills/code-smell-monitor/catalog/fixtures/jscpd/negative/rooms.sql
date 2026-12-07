select r.id, r.name, r.created_at, r.updated_at, r.owner_id, r.visibility,
       count(m.id) as members
from rooms r
left join room_members m on m.room_id = r.id
where r.status = 'active' and r.visibility in ('public', 'unlisted')
group by r.id, r.name, r.created_at, r.updated_at, r.owner_id, r.visibility
order by r.name
limit 50;
