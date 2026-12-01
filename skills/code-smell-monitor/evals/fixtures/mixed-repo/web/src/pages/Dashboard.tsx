import { supabase, listRooms, getMember } from '../services/db';

export async function loadDashboard() {
  const rooms = await listRooms();
  const owners = [];
  for (const room of rooms) {
    owners.push(await getMember(room.owner_id));
  }
  const { data: sessions } = await supabase.from('sessions').select('*');
  return { rooms, owners, active: (sessions ?? []).filter((s: any) => s.active) };
}
