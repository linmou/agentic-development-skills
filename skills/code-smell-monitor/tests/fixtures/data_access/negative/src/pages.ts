// expect: (none)
declare const supabase: any;
declare function apiGet(path: string, options?: object): Promise<any[]>;
declare function format(value: unknown): string;

export async function loadRoomPage(roomId: string, page: number) {
  const { data } = await supabase.from('messages').select('*').eq('room_id', roomId).range(page * 20, page * 20 + 19);
  return data.slice(0, 5);
}

export async function loadActive() {
  const { data: rows } = await supabase.from('learners').select('id').eq('active', true).limit(100);
  return rows.filter((row: any) => row.id);
}

export async function loadAuthors(ids: string[]) {
  const { data } = await supabase.from('profiles').select('*').in('id', ids).limit(ids.length);
  return data.map((row: any) => format(row));
}

export async function loadOne(fresh: boolean) {
  if (fresh) {
    return supabase.from('stats').select('*').limit(1);
  } else {
    return supabase.from('stats').select('*').limit(1);
  }
}

export async function saveAll(rows: any[]) {
  return supabase.from('audit_log').insert(rows);
}

export async function loadViaCustomApi() {
  return apiGet('/assessments', { limit: 50 });
}

export async function connectWithRetry() {
  for (let attempt = 1; attempt <= 3; attempt++) {
    const { error } = await supabase.from('users').select('count').limit(1);
    if (!error) return true;
  }
  return false;
}
