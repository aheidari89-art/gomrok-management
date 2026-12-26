/** Lightweight session identity shared with the sync cursor without importing the API client. */
let identity = { userId: '', apiBase: '', systemSlug: '' };

export function setSyncIdentity(userId: string, apiBase: string, systemSlug = '') {
  identity = { userId: userId || '', apiBase: apiBase || '', systemSlug: systemSlug || '' };
}

export function getSyncIdentity() {
  return identity;
}
