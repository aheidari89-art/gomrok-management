/** Lightweight session identity shared with the sync cursor without importing the API client. */
let identity = { userId: '', apiBase: '' };

export function setSyncIdentity(userId: string, apiBase: string) {
  identity = { userId: userId || '', apiBase: apiBase || '' };
}

export function getSyncIdentity() {
  return identity;
}
