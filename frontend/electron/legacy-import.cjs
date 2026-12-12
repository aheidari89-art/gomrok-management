'use strict';
const fs = require('node:fs');
const path = require('node:path');

/**
 * First start of the single-user edition on a PC that already used the multi-user desktop app:
 * COPY (never move) its database, documents and exports into the single-user folder.
 *
 * The old files stay untouched, so nothing is lost if the copy is unwanted. The database is copied last
 * and through a temporary name; an interrupted copy leaves no database behind and is simply repeated.
 * Returns true when data was copied.
 */
function importLegacyData({ userData, dataRoot, target }) {
  const legacyDb = path.join(userData, 'gomrok-desktop.sqlite3');
  if (fs.existsSync(target) || !fs.existsSync(legacyDb)) return false;
  fs.mkdirSync(dataRoot, { recursive: true });
  for (const dir of ['documents', 'exports']) {
    const from = path.join(userData, dir);
    if (fs.existsSync(from)) fs.cpSync(from, path.join(dataRoot, dir), { recursive: true, force: true });
  }
  const partial = `${target}.importing`;
  fs.copyFileSync(legacyDb, partial);
  fs.renameSync(partial, target);
  return true;
}

module.exports = { importLegacyData };
