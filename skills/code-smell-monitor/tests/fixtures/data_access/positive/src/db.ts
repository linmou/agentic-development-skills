export const supabase: any = {};
export const api: any = { apiGet: (_path: string, _options?: object) => Promise.resolve([]) };
export async function getUser(id: string) {
  return await supabase.from('users').select('*').eq('id', id).single();
}
