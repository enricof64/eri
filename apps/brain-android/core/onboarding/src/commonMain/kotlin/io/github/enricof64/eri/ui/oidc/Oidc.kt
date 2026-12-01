// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.oidc

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.shared.auth.Oidc
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

// «Accedi con <provider>» (SPEC §94.6), the part the screen shares. PKCE, state and the exchange are
// in :core:network (OidcFlow); here are the platform's two jobs: opening the provider's page and
// getting the redirect `eri://oauth/callback/<app>` back.
//   Android: the person's browser; the activity receives the redirect (intent-filter) and calls [OidcRedirects.offer].
//   iOS: ASWebAuthenticationSession, which hands the redirect back by itself.

/** Redirects that reached the app and wait for the onboarding screen. */
object OidcRedirects {
    private val _pending = MutableStateFlow<String?>(null)
    val pending: StateFlow<String?> = _pending.asStateFlow()

    /** Call with the redirect: true = it was a sign-in redirect (taken). */
    fun offer(dataString: String?): Boolean {
        if (!Oidc.isRedirect(dataString)) return false
        _pending.value = dataString!!.trim()
        return true
    }

    /** The screen took it. */
    fun consume(value: String) { _pending.compareAndSet(value, null) }
}

interface OidcPlatform {
    /** Where the pending sign-in waits while the provider's page is open (the PKCE verifier, never a token). */
    val pendingStore: OidcPendingStore

    /** The device's name as the person sees it: names the token on the server. */
    val deviceName: String

    /**
     * Opens the provider's page. The redirect comes back through [OidcRedirects.offer]; [onCancelled]
     * is called when the person closes the page without finishing (iOS only: Android cannot tell).
     * False = nothing could open the page.
     */
    fun openSignInPage(url: String, onCancelled: () -> Unit): Boolean
}

@Composable
expect fun rememberOidcPlatform(): OidcPlatform
