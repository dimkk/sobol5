// Only wakeups are in process; content and ordering are always read from SQLite.
const listeners=new Set<()=>void>();
export function notifyOfficeCommit(){for(const notify of listeners)notify();}
export function registerOfficeListener(notify:()=>void){listeners.add(notify);return ()=>listeners.delete(notify);}
