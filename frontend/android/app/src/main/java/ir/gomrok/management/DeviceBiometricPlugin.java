package ir.gomrok.management;

import android.content.Context;
import android.content.SharedPreferences;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.CancellationSignal;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * Fingerprint check and the Keystore-protected sign-in token for the login screen.
 *
 * The refresh token is encrypted with an AES key inside the Android Keystore. The key needs a
 * fingerprint for every use, so the token can only be read after the phone confirms the owner.
 *
 * Android 9 has no BiometricManager and Android 10 has no Authenticators class, so each API level
 * gets its own small holder class. A missing class then never stops the app on an older phone.
 */
@CapacitorPlugin(name = "DeviceBiometric")
public class DeviceBiometricPlugin extends Plugin {

    private static final String KEY_NAME = "gomrok_bio_token_key";
    private static final String PREFS = "gomrok_bio";
    private static final String CIPHERTEXT = "token";
    private static final String IV = "iv";
    private static final String KEYSTORE = "AndroidKeyStore";
    // Prompt error codes: the user backed out, so this is a cancel and not a failure.
    private static final int ERROR_CANCELED = 5;
    private static final int ERROR_USER_CANCELED = 10;
    private static final int ERROR_NEGATIVE_BUTTON = 13;

    /** Android 11 and newer: only a strong biometric (class 3) unlocks the key. */
    private static class Api30 {
        static boolean available(Context context) {
            android.hardware.biometrics.BiometricManager manager =
                context.getSystemService(android.hardware.biometrics.BiometricManager.class);
            return manager != null && manager.canAuthenticate(
                android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG)
                == android.hardware.biometrics.BiometricManager.BIOMETRIC_SUCCESS;
        }
    }

    /** Android 10: the no-argument check reports strong biometrics only, which is what we need. */
    private static class Api29 {
        @SuppressWarnings("deprecation")
        static boolean available(Context context) {
            android.hardware.biometrics.BiometricManager manager =
                context.getSystemService(android.hardware.biometrics.BiometricManager.class);
            return manager != null && manager.canAuthenticate()
                == android.hardware.biometrics.BiometricManager.BIOMETRIC_SUCCESS;
        }
    }

    /** Android 9 has no BiometricManager at all, so the fingerprint hardware is asked directly. */
    private static class Api28 {
        @SuppressWarnings("deprecation")
        static boolean available(Context context) {
            android.hardware.fingerprint.FingerprintManager manager =
                (android.hardware.fingerprint.FingerprintManager) context.getSystemService(Context.FINGERPRINT_SERVICE);
            return manager != null && manager.isHardwareDetected() && manager.hasEnrolledFingerprints();
        }
    }

    private SharedPreferences prefs() {
        return getContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private boolean fingerprintReady() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) return Api30.available(getContext());
        if (Build.VERSION.SDK_INT == Build.VERSION_CODES.Q) return Api29.available(getContext());
        if (Build.VERSION.SDK_INT == Build.VERSION_CODES.P) return Api28.available(getContext());
        return false;
    }

    private SecretKey loadKey() throws Exception {
        KeyStore store = KeyStore.getInstance(KEYSTORE);
        store.load(null);
        return (SecretKey) store.getKey(KEY_NAME, null);
    }

    private SecretKey createKey() throws Exception {
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE);
        KeyGenParameterSpec.Builder builder = new KeyGenParameterSpec.Builder(KEY_NAME,
            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Strong biometric only, on every use, with no device-credential or time window.
            builder.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG);
        } else {
            // Android 9 and 10: -1 means the user authenticates for each use.
            builder.setUserAuthenticationValidityDurationSeconds(-1);
        }
        generator.init(builder.build());
        return generator.generateKey();
    }

    @PluginMethod
    public void isAvailable(PluginCall call) {
        JSObject result = new JSObject();
        result.put("available", fingerprintReady());
        call.resolve(result);
    }

    @PluginMethod
    public void hasCredentials(PluginCall call) {
        JSObject result = new JSObject();
        result.put("saved", prefs().contains(CIPHERTEXT));
        call.resolve(result);
    }

    @PluginMethod
    public void save(PluginCall call) {
        String value = call.getString("value", "");
        if (value == null || value.isEmpty()) { call.reject("empty_value"); return; }
        if (!fingerprintReady()) { call.reject("biometric_unavailable"); return; }
        try {
            SecretKey key = loadKey();
            if (key == null) key = createKey();
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key);
            byte[] encrypted = cipher.doFinal(value.getBytes("UTF-8"));
            prefs().edit()
                .putString(CIPHERTEXT, Base64.encodeToString(encrypted, Base64.NO_WRAP))
                .putString(IV, Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
                .apply();
            call.resolve();
        } catch (Exception error) {
            clearStoredToken();
            call.reject(error.getMessage() == null ? "biometric_save_failed" : error.getMessage());
        }
    }

    @PluginMethod
    public void clear(PluginCall call) {
        clearStoredToken();
        try {
            KeyStore store = KeyStore.getInstance(KEYSTORE);
            store.load(null);
            store.deleteEntry(KEY_NAME);
        } catch (Exception ignored) {
            // the stored token is gone already
        }
        call.resolve();
    }

    /** Shows the fingerprint prompt and returns the decrypted token only after a successful check. */
    @PluginMethod
    public void read(PluginCall call) {
        if (!fingerprintReady()) { call.reject("biometric_unavailable"); return; }
        String encrypted = prefs().getString(CIPHERTEXT, null);
        String iv = prefs().getString(IV, null);
        if (encrypted == null || iv == null) { call.reject("no_credentials"); return; }
        try {
            SecretKey key = loadKey();
            if (key == null) { clearStoredToken(); call.reject("no_credentials"); return; }
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)));
            byte[] data = Base64.decode(encrypted, Base64.NO_WRAP);
            showPrompt(call, cipher, data);
        } catch (Exception error) {
            clearStoredToken();
            call.reject(error.getMessage() == null ? "biometric_read_failed" : error.getMessage());
        }
    }

    private void showPrompt(PluginCall call, Cipher cipher, byte[] data) {
        final String title = call.getString("title", "ورود به سامانه");
        final String subtitle = call.getString("subtitle", "");
        final String negative = call.getString("negative", "لغو");
        getActivity().runOnUiThread(() -> {
            try {
                BiometricPrompt.Builder builder = new BiometricPrompt.Builder(getActivity())
                    .setTitle(title)
                    .setNegativeButton(negative, getActivity().getMainExecutor(), (dialog, which) -> call.reject("user_cancel"));
                if (subtitle != null && !subtitle.isEmpty()) builder.setSubtitle(subtitle);
                BiometricPrompt prompt = builder.build();
                prompt.authenticate(new BiometricPrompt.CryptoObject(cipher), new CancellationSignal(),
                    getActivity().getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                        @Override
                        public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            try {
                                Cipher authorized = result.getCryptoObject() == null ? cipher : result.getCryptoObject().getCipher();
                                JSObject out = new JSObject();
                                out.put("value", new String(authorized.doFinal(data), "UTF-8"));
                                call.resolve(out);
                            } catch (Exception error) {
                                clearStoredToken();
                                call.reject("biometric_decrypt_failed");
                            }
                        }

                        @Override
                        public void onAuthenticationError(int errorCode, CharSequence errString) {
                            if (errorCode == ERROR_NEGATIVE_BUTTON
                                || errorCode == ERROR_USER_CANCELED
                                || errorCode == ERROR_CANCELED) {
                                call.reject("user_cancel");
                                return;
                            }
                            call.reject("biometric_error_" + errorCode);
                        }
                    });
            } catch (Exception error) {
                call.reject(error.getMessage() == null ? "biometric_failed" : error.getMessage());
            }
        });
    }

    private void clearStoredToken() {
        prefs().edit().remove(CIPHERTEXT).remove(IV).apply();
    }
}
