package ir.gomrok.management;

import android.content.Context;
import android.content.SharedPreferences;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.CancellationSignal;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.security.keystore.UserNotAuthenticatedException;
import android.util.Base64;
import android.util.Log;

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
 * The refresh token is encrypted with an AES key inside the Android Keystore. The key accepts a
 * strong fingerprint only, and a fingerprint opens a 30 second window. Every encrypt or decrypt
 * after that window asks for the fingerprint again, so a copied app folder is not enough to read
 * the token. The window also lets the app save the new token the server sends right after a
 * fingerprint sign-in, without a second prompt.
 *
 * Android 9 has no BiometricManager and Android 10 has no Authenticators class, so each API level
 * gets its own small holder class. A missing class then never stops the app on an older phone.
 */
@CapacitorPlugin(name = "DeviceBiometric")
public class DeviceBiometricPlugin extends Plugin {

    private static final String TAG = "DeviceBiometric";
    private static final String KEY_NAME = "gomrok_bio_token_key";
    private static final String PREFS = "gomrok_bio";
    private static final String CIPHERTEXT = "token";
    private static final String IV = "iv";
    private static final String KEYSTORE = "AndroidKeyStore";
    private static final int AUTH_WINDOW_SECONDS = 30;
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

        static void strongOnly(BiometricPrompt.Builder builder) {
            builder.setAllowedAuthenticators(
                android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG);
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

    private SecretKey key() throws Exception {
        SecretKey key = loadKey();
        if (key != null) return key;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE);
        KeyGenParameterSpec.Builder builder = new KeyGenParameterSpec.Builder(KEY_NAME,
            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            builder.setUserAuthenticationParameters(AUTH_WINDOW_SECONDS, KeyProperties.AUTH_BIOMETRIC_STRONG);
        } else {
            builder.setUserAuthenticationValidityDurationSeconds(AUTH_WINDOW_SECONDS);
        }
        generator.init(builder.build());
        return generator.generateKey();
    }

    /** True when the Keystore wants a fresh fingerprint before it uses the key. */
    private boolean needsAuth(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof UserNotAuthenticatedException) return true;
            String message = cause.getMessage();
            if (message != null && message.toLowerCase().contains("not authenticated")) return true;
        }
        return false;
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
            encrypt(call, key(), value.getBytes("UTF-8"), true);
        } catch (Exception error) {
            Log.e(TAG, "save failed", error);
            call.reject("biometric_save_failed");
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

    /** Returns the token only after the phone confirms the fingerprint. */
    @PluginMethod
    public void read(PluginCall call) {
        if (!fingerprintReady()) { call.reject("biometric_unavailable"); return; }
        String encrypted = prefs().getString(CIPHERTEXT, null);
        String iv = prefs().getString(IV, null);
        if (encrypted == null || iv == null) { call.reject("no_credentials"); return; }
        try {
            decrypt(call, key(), Base64.decode(encrypted, Base64.NO_WRAP),
                Base64.decode(iv, Base64.NO_WRAP), true);
        } catch (Exception error) {
            Log.e(TAG, "read failed", error);
            clearStoredToken();
            call.reject("biometric_read_failed");
        }
    }

    private void encrypt(PluginCall call, SecretKey key, byte[] plain, boolean mayPrompt) {
        Cipher cipher;
        byte[] encrypted;
        try {
            cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key);
            encrypted = cipher.doFinal(plain);
        } catch (Exception error) {
            if (mayPrompt && needsAuth(error)) {
                promptFingerprint(call, () -> encrypt(call, key, plain, false));
                return;
            }
            Log.e(TAG, "encrypt failed", error);
            clearStoredToken();
            call.reject("biometric_save_failed");
            return;
        }
        prefs().edit()
            .putString(CIPHERTEXT, Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .putString(IV, Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
            .apply();
        call.resolve();
    }

    private void decrypt(PluginCall call, SecretKey key, byte[] encrypted, byte[] iv, boolean mayPrompt) {
        byte[] plain;
        try {
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, iv));
            plain = cipher.doFinal(encrypted);
        } catch (Exception error) {
            if (mayPrompt && needsAuth(error)) {
                promptFingerprint(call, () -> decrypt(call, key, encrypted, iv, false));
                return;
            }
            Log.e(TAG, "decrypt failed", error);
            clearStoredToken();
            call.reject("biometric_decrypt_failed");
            return;
        }
        try {
            JSObject out = new JSObject();
            out.put("value", new String(plain, "UTF-8"));
            call.resolve(out);
        } catch (Exception error) {
            call.reject("biometric_decrypt_failed");
        }
    }

    /** Shows the phone's fingerprint prompt; runs the next step only after a successful check. */
    private void promptFingerprint(PluginCall call, Runnable next) {
        final String title = call.getString("title", "ورود به سامانه");
        final String subtitle = call.getString("subtitle", "");
        final String negative = call.getString("negative", "لغو");
        getActivity().runOnUiThread(() -> {
            try {
                BiometricPrompt.Builder builder = new BiometricPrompt.Builder(getActivity())
                    .setTitle(title)
                    .setNegativeButton(negative, getActivity().getMainExecutor(), (dialog, which) -> call.reject("user_cancel"));
                if (subtitle != null && !subtitle.isEmpty()) builder.setSubtitle(subtitle);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) Api30.strongOnly(builder);
                builder.build().authenticate(new CancellationSignal(), getActivity().getMainExecutor(),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override
                        public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            next.run();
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
                Log.e(TAG, "prompt failed", error);
                call.reject("biometric_failed");
            }
        });
    }

    private void clearStoredToken() {
        prefs().edit().remove(CIPHERTEXT).remove(IV).apply();
    }
}
