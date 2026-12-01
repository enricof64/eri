// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.oidc

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.shared.auth.OidcPending
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import io.github.enricof64.eri.shared.model.BrainJson

// Android glue of «Accedi con <provider>» (SPEC §94.6). The sign-in page opens
// in the person's browser (its own task, no extra library); the provider sends
// the browser to `eri://oauth/callback/<app>`, which the app's MainActivity
// receives (intent-filter in each app's manifest) and hands to [OidcRedirects].
// The onboarding screen picks it up and finishes the sign-in. [OidcRedirects] is in commonMain.

/**
 * The pending sign-in, in app-private preferences: it survives the app being
 * killed while the browser is open. It holds the PKCE verifier for at most
 * ten minutes and is deleted on return; never a token.
 */
class PrefsOidcPendingStore(context: Context) : OidcPendingStore {
    private val prefs = context.applicationContext.getSharedPreferences("eri_oidc_signin", Context.MODE_PRIVATE)

    override fun save(p: OidcPending) {
        prefs.edit().putString(KEY, BrainJson.encodeToString(OidcPending.serializer(), p)).commit()
    }

    override fun load(): OidcPending? = prefs.getString(KEY, null)?.let {
        runCatching { BrainJson.decodeFromString(OidcPending.serializer(), it) }.getOrNull()
    }

    override fun clear() { prefs.edit().remove(KEY).commit() }

    private companion object { const val KEY = "pending" }
}

/** The device's name as the person sees it («Pixel 9»), else the model: names the token on the server. */
fun oidcDeviceName(context: Context): String =
    runCatching { Settings.Global.getString(context.contentResolver, Settings.Global.DEVICE_NAME) }.getOrNull()
        ?.trim()?.takeIf { it.isNotEmpty() }
        ?: Build.MODEL.orEmpty().ifBlank { "android" }

/** Opens the provider's page in the browser, in its own task. False = no browser. */
fun openSignInPage(context: Context, url: String): Boolean = try {
    context.startActivity(
        Intent(Intent.ACTION_VIEW, Uri.parse(url))
            .addCategory(Intent.CATEGORY_BROWSABLE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
    )
    true
} catch (_: ActivityNotFoundException) {
    false
}

@Composable
actual fun rememberOidcPlatform(): OidcPlatform {
    val context = LocalContext.current.applicationContext
    return remember(context) {
        object : OidcPlatform {
            override val pendingStore: OidcPendingStore = PrefsOidcPendingStore(context)
            override val deviceName: String get() = oidcDeviceName(context)
            // Android cannot tell that the browser was closed: no onCancelled.
            override fun openSignInPage(url: String, onCancelled: () -> Unit): Boolean = openSignInPage(context, url)
        }
    }
}
