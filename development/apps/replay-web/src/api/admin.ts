export type AdminIdentity = {username: string; role: 'admin'};

export class AuthError extends Error {
  constructor(public status: number) { super('Authentication request failed'); }
}

export function notifySessionCleared() {
  window.dispatchEvent(new Event('fyp-auth-cleared'));
  if(typeof window.BroadcastChannel==='function'){
    const channel=new window.BroadcastChannel('fyp-development-session');channel.postMessage('clear');channel.close();
  }
}

export async function authRequest(action: 'session' | 'login' | 'logout', body?: unknown, signal?: AbortSignal): Promise<AdminIdentity | null> {
  if(action==='logout') notifySessionCleared();
  const response = await fetch(`/api/v1/auth/${action}`, {
    method: action === 'session' ? 'GET' : 'POST',
    credentials: 'same-origin', cache: 'no-store', signal,
    ...(action === 'session' ? {} : {headers: {'Content-Type':'application/json', 'X-FYP-Admin':'1'}, body:JSON.stringify(body ?? {})}),
  });
  if (!response.ok) { if(response.status===401) notifySessionCleared(); throw new AuthError(response.status); }
  if (action === 'logout' && response.status === 204) return null;
  const value = await response.json();
  if (value?.authenticated !== true || value?.identity?.role !== 'admin' ||
      typeof value?.identity?.username !== 'string' || Array.from(value.identity.username).length < 1 || Array.from(value.identity.username).length > 128) {
    throw new AuthError(503);
  }
  return {username:value.identity.username, role:'admin'};
}
