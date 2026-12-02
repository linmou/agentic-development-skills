declare const supabase: any;
// Test files are skipped by default: this unbounded read must not be reported.
export const all = () => supabase.from('messages').select('*');
