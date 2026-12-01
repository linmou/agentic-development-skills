export const supabase: any = {};

export async function listRooms() {
  const { data } = await supabase.from('rooms').select('*');
  return data;
}

export async function getMember(id: string) {
  return supabase.from('members').select('*').eq('id', id).single();
}
