export async function apiFetch(path: string, init: RequestInit = {}) {
  const url = new URL(path, location.origin)
  if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) throw Error('Invalid API path')
  const headers = new Headers(init.headers)
  headers.set('Authorization', 'Bearer ' + sessionStorage.getItem('ops-token'))
  const response = await window.fetch(url, {...init, headers, redirect:'error'})
  if (response.status === 401) {
    sessionStorage.removeItem('ops-token')
    window.dispatchEvent(new Event('ops-login'))
    throw Error('Session expired')
  }
  return response
}
