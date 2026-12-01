// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.ui.oidc

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import io.github.enricof64.eri.shared.auth.OidcPending
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import platform.AuthenticationServices.ASPresentationAnchor
import platform.AuthenticationServices.ASWebAuthenticationPresentationContextProvidingProtocol
import platform.AuthenticationServices.ASWebAuthenticationSession
import platform.Foundation.NSError
import platform.Foundation.NSURL
import platform.UIKit.UIApplication
import platform.UIKit.UIDevice
import platform.UIKit.UIWindow
import platform.darwin.NSObject

/** The pending sign-in in `NSUserDefaults` (PKCE verifier for at most ten minutes, deleted on return; never a token). */
class KeyValueOidcPendingStore(private val kv: KeyValueStorage) : OidcPendingStore {
    override fun save(p: OidcPending) = kv.putString(KEY, BrainJson.encodeToString(OidcPending.serializer(), p))
    override fun load(): OidcPending? = kv.getString(KEY)?.let {
        runCatching { BrainJson.decodeFromString(OidcPending.serializer(), it) }.getOrNull()
    }
    override fun clear() = kv.putString(KEY, null)

    private companion object { const val KEY = "eri_oidc_signin.pending" }
}

/**
 * «Accedi con <provider>» on iOS: [ASWebAuthenticationSession] opens the provider's page in the
 * system sheet and hands back the redirect `eri://oauth/callback/<app>` itself (no URL-scheme
 * registration needed in the host app). The redirect then follows the same road as on Android.
 */
private class IosOidcPlatform : OidcPlatform {
    override val pendingStore: OidcPendingStore = KeyValueOidcPendingStore(UserDefaultsKeyValueStorage())
    override val deviceName: String get() = UIDevice.currentDevice.name.ifBlank { "iphone" }

    // ASWebAuthenticationSession keeps its context provider weakly, and a running session must not be collected.
    private var session: ASWebAuthenticationSession? = null
    private val anchorProvider = object : NSObject(), ASWebAuthenticationPresentationContextProvidingProtocol {
        override fun presentationAnchorForWebAuthenticationSession(session: ASWebAuthenticationSession): ASPresentationAnchor {
            val app = UIApplication.sharedApplication
            return (app.windows.firstOrNull { (it as? UIWindow)?.isKeyWindow() == true } ?: app.windows.firstOrNull()) as? UIWindow
        }
    }

    override fun openSignInPage(url: String, onCancelled: () -> Unit): Boolean {
        val nsUrl = NSURL.URLWithString(url) ?: return false
        val s = ASWebAuthenticationSession(
            uRL = nsUrl,
            callbackURLScheme = "eri",
            completionHandler = { callback: NSURL?, error: NSError? ->
                session = null
                // Cancelled by the person, or any error: the same thing for them, nothing to finish.
                val redirect = callback?.absoluteString
                if (error != null || redirect == null || !OidcRedirects.offer(redirect)) onCancelled()
            },
        )
        s.presentationContextProvider = anchorProvider
        // The provider's own login may already be in Safari: share it (single sign-on).
        s.prefersEphemeralWebBrowserSession = false
        session = s
        return s.start()
    }
}

@Composable
actual fun rememberOidcPlatform(): OidcPlatform = remember { IosOidcPlatform() }
