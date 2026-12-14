// Real Windows code signing with Azure Artifact Signing (before: Trusted Signing).
//
// This file is used only through `npm run electron:dist:azure`, so the normal
// build stays unsigned when the values below are missing. It merges the build
// config from package.json and adds the signing part.
//
// Certificate details come from environment variables. No key, password or
// account name is kept in the repository.
//
//   GOMROK_PUBLISHER_NAME   The subject CN of the certificate, for example
//                           "Gomrok Management LLC". The app checks the update
//                           signature against this name, so it must match.
//   AZURE_SIGNING_ENDPOINT  For example https://weu.codesigning.azure.net
//   AZURE_SIGNING_ACCOUNT   The Artifact Signing account name.
//   AZURE_SIGNING_PROFILE   The certificate profile name.
//
// The sign-in uses the Azure environment credential, so it also needs
// AZURE_TENANT_ID, AZURE_CLIENT_ID and one of AZURE_CLIENT_SECRET,
// AZURE_CLIENT_CERTIFICATE_PATH or AZURE_USERNAME + AZURE_PASSWORD.

const base = require('./package.json').build;

const required = [
  'GOMROK_PUBLISHER_NAME',
  'AZURE_SIGNING_ENDPOINT',
  'AZURE_SIGNING_ACCOUNT',
  'AZURE_SIGNING_PROFILE',
];

const missing = required.filter((name) => !process.env[name]);
if (missing.length > 0) {
  throw new Error(
    `Windows signing is not configured. Set these environment variables: ${missing.join(', ')}`,
  );
}

module.exports = {
  ...base,
  win: {
    ...base.win,
    // signAndEditExecutable is absent from package.json on purpose: a false
    // value there skips signing and version editing completely.
    signAndEditExecutable: true,
    publisherName: process.env.GOMROK_PUBLISHER_NAME,
    azureSignOptions: {
      endpoint: process.env.AZURE_SIGNING_ENDPOINT,
      codeSigningAccountName: process.env.AZURE_SIGNING_ACCOUNT,
      certificateProfileName: process.env.AZURE_SIGNING_PROFILE,
      // electron-builder 25 does not add a timestamp itself. Without one the
      // signature stops being valid when the certificate expires.
      FileDigest: 'SHA256',
      TimestampRfc3161: 'http://timestamp.acs.microsoft.com',
      TimestampDigest: 'SHA256',
    },
  },
};
