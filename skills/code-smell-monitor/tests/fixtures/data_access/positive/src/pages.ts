// expect: client_side_pagination, loop_read, n_plus_one, n_plus_one, over_fetching, repeated_read, unbounded_read, unbounded_read
import { supabase, getUser } from './db';
declare function apiGet(path: string, options?: object): Promise<any[]>;

export async function loadRoomPage(roomId: string, page: number) {
  const { data } = await supabase.from('messages').select('*').eq('room_id', roomId);
  return data.slice(page * 20, page * 20 + 20);
}

export async function loadActive() {
  const { data: rows } = await supabase.from('learners').select('id, active');
  return (rows ?? []).filter((row: any) => row.active);
}

export async function loadAuthors(ids: string[]) {
  for (const id of ids) {
    await supabase.from('profiles').select('*').eq('id', id).single();
  }
  return Promise.all(ids.map(id => getUser(id)));
}

export async function loadDashboard() {
  const first = await supabase.from('stats').select('*').limit(1);
  const again = await supabase.from('stats').select('*').limit(1);
  return [first, again];
}

export async function loadEverything() {
  return supabase.from('audit_log').select('*');
}

export async function loadViaCustomApi() {
  return apiGet('/assessments');
}

export async function readAllPages(roomId: string) {
  const rows: any[] = [];
  for (let offset = 0; ; offset += 500) {
    const page = await supabase.from('events').select('*').eq('room_id', roomId).range(offset, offset + 499);
    rows.push(...page.data);
    if (page.data.length < 500) return rows;
  }
}
