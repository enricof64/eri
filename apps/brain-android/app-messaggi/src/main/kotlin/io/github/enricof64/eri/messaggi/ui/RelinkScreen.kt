// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import android.annotation.SuppressLint
import android.webkit.CookieManager
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.StringResource

/**
 * In-app re-link of the Google Messages bridge (EXPERIMENT, SPEC §352). The owner signs in to
 * Google in a WebView with a fresh, isolated cookie jar; the cookies go ONCE to brain-assist,
 * which drives the bridge; then the app shows the emoji to tap in Google Messages on the phone.
 *
 * Known limits, said plainly in the UI: Google may refuse sign-in in an embedded browser
 * ("this browser or app may not be secure"); the fallback is to paste the cookies, which on
 * Android needs a computer (the phone's browser cannot show them).
 */
@Composable
fun RelinkScreen(vm: RelinkViewModel, onClose: (relinked: Boolean) -> Unit) {
    val c = BrainTheme.colors
    val ui by vm.ui.collectAsStateWithLifecycle()
    // Entered: start a flow; left (any way): abandon it and reset (see RelinkViewModel.leave).
    DisposableEffect(Unit) {
        vm.start()
        onDispose { vm.leave() }
    }
    BackHandler { onClose(ui is RelinkUi.Done) }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
        Row(Modifier.heightIn(min = 56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { onClose(ui is RelinkUi.Done) }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1, modifier = Modifier.size(22.dp))
            }
            Text(stringResource(Res.string.relink_title), style = BrainType.screenTitle.copy(fontSize = 20.sp), color = c.t1, modifier = Modifier.semantics { heading() })
        }
        when (val s = ui) {
            RelinkUi.Starting -> Busy(Res.string.relink_starting)
            RelinkUi.Sending -> Busy(Res.string.relink_sending)
            is RelinkUi.SignIn -> SignIn(s, onCookies = vm::submitCookies)
            is RelinkUi.Emoji -> Column(
                Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(s.emoji, fontSize = 120.sp, textAlign = TextAlign.Center)
                Text(
                    stringResource(Res.string.relink_emoji_instruction), style = BrainType.screenTitle.copy(fontSize = 20.sp), color = c.t1,
                    textAlign = TextAlign.Center, modifier = Modifier.padding(top = 16.dp),
                )
                Text(
                    stringResource(Res.string.relink_emoji_waiting), style = BrainType.meta, color = c.t3,
                    textAlign = TextAlign.Center, modifier = Modifier.padding(top = 12.dp),
                )
            }
            RelinkUi.Done -> Column(
                Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(stringResource(Res.string.relink_done), style = BrainType.screenTitle.copy(fontSize = 20.sp), color = c.t1, textAlign = TextAlign.Center)
                BrainButton(stringResource(Res.string.relink_close), { onClose(true) }, modifier = Modifier.padding(top = 20.dp))
            }
            is RelinkUi.Failed -> Column(
                Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(stringResource(relinkProblemText(s.problem)), color = c.t1, style = BrainType.body, textAlign = TextAlign.Center)
                Row(Modifier.padding(top = 20.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BrainButton(stringResource(Res.string.relink_retry), vm::start)
                    BrainButton(stringResource(Res.string.relink_close), { onClose(false) }, filled = false)
                }
            }
        }
    }
}

private fun relinkProblemText(p: RelinkProblem): StringResource = when (p) {
    RelinkProblem.Network -> Res.string.relink_err_network
    RelinkProblem.WrongEmoji -> Res.string.relink_err_wrong_emoji
    RelinkProblem.CancelledOnPhone -> Res.string.relink_err_cancelled
    RelinkProblem.Timeout -> Res.string.relink_err_timeout
    RelinkProblem.PhoneNotResponding -> Res.string.relink_err_phone_not_responding
    RelinkProblem.NoDevices -> Res.string.relink_err_no_devices
    RelinkProblem.PhoneInactive -> Res.string.relink_err_phone_inactive
    RelinkProblem.AccountCantPair -> Res.string.relink_err_account
    RelinkProblem.CookiesMissing -> Res.string.relink_err_cookies_missing
    RelinkProblem.CookiesUnreadable -> Res.string.relink_err_cookies_unreadable
    RelinkProblem.BridgeUnavailable -> Res.string.relink_err_bridge
    RelinkProblem.Other -> Res.string.relink_err_other
}

@Composable
private fun Busy(label: StringResource) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        CircularProgressIndicator(color = BrainTheme.colors.aqua)
        Text(stringResource(label), color = BrainTheme.colors.t2, modifier = Modifier.padding(top = 16.dp))
    }
}

@Composable
private fun SignIn(s: RelinkUi.SignIn, onCookies: (String) -> Unit) {
    val c = BrainTheme.colors
    var paste by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        Text(
            stringResource(Res.string.relink_signin_hint), color = c.t2, style = BrainType.meta,
            modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
        )
        if (s.problem != null) {
            Text(
                stringResource(relinkProblemText(s.problem)), color = c.rose, style = BrainType.meta,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
            )
        }
        if (paste) {
            PasteCookies(onSend = onCookies, onBack = { paste = false })
        } else {
            GoogleSignInWebView(url = s.loginUrl, onSignedIn = onCookies, modifier = Modifier.weight(1f).fillMaxWidth())
            BrainButton(
                stringResource(Res.string.relink_paste_cta), { paste = true }, filled = false,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp),
            )
        }
    }
}

@Composable
private fun PasteCookies(onSend: (String) -> Unit, onBack: () -> Unit) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(Res.string.relink_paste_hint), color = c.t2, style = BrainType.body)
        OutlinedTextField(
            value = text, onValueChange = { text = it }, modifier = Modifier.fillMaxWidth().height(180.dp),
            label = { Text(stringResource(Res.string.relink_paste_label)) },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            BrainButton(stringResource(Res.string.relink_send), { onSend(text) }, enabled = text.isNotBlank())
            BrainButton(stringResource(Res.string.relink_use_google), onBack, filled = false)
        }
    }
}

private const val SIGNED_IN_HOST = "https://messages.google.com/"

/**
 * Google sign-in with a fresh cookie jar. [CookieManager] is app-global, so it is emptied before
 * the page loads AND right after the cookies are read AND when the view goes away: if the
 * browser kept the session it would rotate the very cookies the bridge now owns (the reason
 * the bridge docs demand a private window). The user agent is NOT spoofed.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun GoogleSignInWebView(url: String, onSignedIn: (String) -> Unit, modifier: Modifier) {
    val cm = remember { CookieManager.getInstance() }
    var delivered by remember { mutableStateOf(false) }
    DisposableEffect(Unit) {
        cm.removeAllCookies(null)
        cm.flush()
        onDispose {
            cm.removeAllCookies(null)
            cm.flush()
            WebStorage.getInstance().deleteAllData()
        }
    }
    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            WebView(ctx).apply {
                settings.javaScriptEnabled = true
                settings.domStorageEnabled = true
                settings.saveFormData = false
                settings.allowFileAccess = false
                settings.allowContentAccess = false
                cm.setAcceptCookie(true)
                cm.setAcceptThirdPartyCookies(this, true)
                webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView?, finished: String?) {
                        if (delivered || finished == null || !finished.startsWith(SIGNED_IN_HOST)) return
                        // The Google cookies apply to every *.google.com host; OSID lives on messages.google.com.
                        val header = listOfNotNull(cm.getCookie("https://messages.google.com"), cm.getCookie("https://accounts.google.com"))
                            .joinToString("; ")
                        // Keep the page and the jar until the required cookies are all there.
                        if (!hasRequiredGoogleCookies(header)) return
                        delivered = true
                        cm.removeAllCookies(null)
                        cm.flush()
                        onSignedIn(header)
                    }
                }
                // The URL comes from the bridge: only Google's own https pages (audit 2026-11-29)
                if (LoginUrlPolicy.allows(url, LoginUrlPolicy.GOOGLE)) loadUrl(url)
            }
        },
        onRelease = { it.stopLoading(); it.clearHistory(); it.clearCache(true); it.destroy() },
    )
}
