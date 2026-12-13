package ir.gomrok.management;

import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.CancellationSignal;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Small fingerprint check for the login screen.
 *
 * It uses the Android system prompt only (API 28+), so the app needs no extra library.
 * The saved sign-in token is kept by the web layer; this plugin only proves that the phone owner
 * is present before that token is used.
 */
@CapacitorPlugin(name = "DeviceBiometric")
public class DeviceBiometricPlugin extends Plugin {

    @PluginMethod
    public void isAvailable(PluginCall call) {
        JSObject result = new JSObject();
        boolean available = false;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            BiometricManager manager = getContext().getSystemService(BiometricManager.class);
            available = manager != null
                && manager.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) == BiometricManager.BIOMETRIC_SUCCESS;
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            BiometricManager manager = getContext().getSystemService(BiometricManager.class);
            available = manager != null && manager.canAuthenticate() == BiometricManager.BIOMETRIC_SUCCESS;
        }
        result.put("available", available);
        call.resolve(result);
    }

    @PluginMethod
    public void verify(PluginCall call) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) {
            call.reject("biometric_unavailable");
            return;
        }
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
                prompt.authenticate(new CancellationSignal(), getActivity().getMainExecutor(),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override
                        public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            call.resolve();
                        }

                        @Override
                        public void onAuthenticationError(int errorCode, CharSequence errString) {
                            call.reject("biometric_error_" + errorCode);
                        }
                    });
            } catch (Exception error) {
                call.reject(error.getMessage() == null ? "biometric_failed" : error.getMessage());
            }
        });
    }
}
