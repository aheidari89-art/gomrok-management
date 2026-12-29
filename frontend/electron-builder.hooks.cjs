const path = require('node:path');
const { verifyBackend } = require('../scripts/verify_windows_backend.cjs');

exports.beforePack = async context => {
  if (context.electronPlatformName !== 'win32') return;
  verifyBackend(path.resolve(context.packager.projectDir, '../backend/dist/gomrok-backend'));
};

exports.afterPack = async context => {
  if (context.electronPlatformName !== 'win32') return;
  verifyBackend(path.join(context.appOutDir, 'resources', 'backend'));
};
