// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.view.WindowManager
import android.webkit.WebResourceRequest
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
import androidx.compose.foundation.text.KeyboardOptions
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.messaggi.resources.*
import io.github.enricof64.eri.shared.model.BridgeLoginField
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/**
 * Guided login of a bridge from inside the app (SPEC §721): Instagram today. Two plain lines say what the person is
 * agreeing to (unofficial, Meta may ask to verify), then a choice of method: the site's own sign-in in a WebView with
 * a fresh, isolated cookie jar (default), or username + password, with the 2FA code and any approval handled by the
 * steps the server hands over. Nothing typed or read here is stored, logged or shown again.
 */
@Composable
fun BridgeLoginScreen(vm: BridgeLoginViewModel, name: String, methods: List<String>, onClose: (linked: Boolean) -> Unit) {
    val c = BrainTheme.colors
    val ui by vm.ui.collectAsStateWithLifecycle()
    DisposableEffect(Unit) { onDispose { vm.leave() } }
    SecureWindow()
    BackHandler { onClose(ui is BridgeLoginUi.Done) }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
        Row(Modifier.heightIn(min = 56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { onClose(ui is BridgeLoginUi.Done) }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1, modifier = Modifier.size(22.dp))
            }
            Text(stringResource(Res.string.bridge_login_title), style = BrainType.screenTitle.copy(fontSize = 20.sp), color = c.t1, modifier = Modifier.semantics { heading() })
        }
        when (val s = ui) {
            BridgeLoginUi.Intro -> Intro(offeredLoginMethods(methods), onPick = vm::begin)
            BridgeLoginUi.Starting -> Busy(Res.string.bridge_login_starting)
            BridgeLoginUi.Sending -> Busy(Res.string.bridge_login_sending)
            is BridgeLoginUi.Input -> InputForm(s, onSubmit = vm::submit)
            is BridgeLoginUi.Cookies -> WebSignIn(s, onCookies = vm::submitCookies)
            is BridgeLoginUi.Waiting -> Centered {
                if (s.data.isNotBlank()) Text(s.data, fontSize = 96.sp, textAlign = TextAlign.Center, color = c.t1)
                Text(
                    s.instructions.ifBlank { stringResource(Res.string.bridge_login_waiting) }, color = c.t1, style = BrainType.body,
                    textAlign = TextAlign.Center, modifier = Modifier.padding(top = 12.dp),
                )
                Text(stringResource(Res.string.bridge_login_waiting_note), color = c.t3, style = BrainType.meta, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 10.dp))
            }
            BridgeLoginUi.Done -> Centered {
                Text(stringResource(Res.string.bridge_login_done), style = BrainType.screenTitle.copy(fontSize = 20.sp), color = c.t1, textAlign = TextAlign.Center)
                BrainButton(stringResource(Res.string.bridge_login_close), { onClose(true) }, modifier = Modifier.padding(top = 20.dp))
            }
            is BridgeLoginUi.Failed -> Centered {
                Text(stringResource(bridgeLoginProblemText(s.problem)), color = c.t1, style = BrainType.body, textAlign = TextAlign.Center)
                Row(Modifier.padding(top = 20.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BrainButton(stringResource(Res.string.bridge_login_retry), vm::leave)
                    BrainButton(stringResource(Res.string.bridge_login_close), { onClose(false) }, filled = false)
                }
            }
        }
    }
}

/** The login screen shows a password, a 2FA code or a signed-in page: no screenshot, no snapshot in the recents (audit 2026-11-29). */
@Composable
private fun SecureWindow() {
    val ctx = LocalContext.current
    DisposableEffect(ctx) {
        val window = ctx.findActivity()?.window
        window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        onDispose { window?.clearFlags(WindowManager.LayoutParams.FLAG_SECURE) }
    }
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

internal fun bridgeLoginProblemText(p: BridgeLoginProblem): StringResource = when (p) {
    BridgeLoginProblem.Network -> Res.string.bridge_login_err_network
    BridgeLoginProblem.Rejected -> Res.string.bridge_login_err_rejected
    BridgeLoginProblem.Expired -> Res.string.bridge_login_err_expired
    BridgeLoginProblem.BridgeUnavailable -> Res.string.bridge_login_err_bridge
    BridgeLoginProblem.FieldsMissing -> Res.string.bridge_login_err_fields
    BridgeLoginProblem.CookiesUnreadable -> Res.string.bridge_login_err_cookies_unreadable
    BridgeLoginProblem.Other -> Res.string.bridge_login_err_other
}

@Composable
private fun Centered(content: @Composable () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) { content() }
}

@Composable
private fun Busy(label: StringResource) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        CircularProgressIndicator(color = BrainTheme.colors.aqua)
        Text(stringResource(label), color = BrainTheme.colors.t2, modifier = Modifier.padding(top = 16.dp))
    }
}

@Composable
private fun Intro(methods: List<String>, onPick: (String) -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(stringResource(Res.string.bridge_login_risk), color = c.t2, style = BrainType.body)
        methods.forEachIndexed { i, m ->
            BrainButton(
                stringResource(if (m == "cookies") Res.string.bridge_login_method_web else Res.string.bridge_login_method_password),
                { onPick(m) }, filled = i == 0, modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun fieldLabel(f: BridgeLoginField): String = when {
    f.label.isNotBlank() -> f.label
    f.kind == "username" -> stringResource(Res.string.bridge_login_field_username)
    f.kind == "password" -> stringResource(Res.string.bridge_login_field_password)
    f.kind == "2fa_code" -> stringResource(Res.string.bridge_login_field_code)
    else -> stringResource(Res.string.bridge_login_field_other)
}

@Composable
private fun InputForm(s: BridgeLoginUi.Input, onSubmit: (Map<String, String>) -> Unit) {
    val c = BrainTheme.colors
    // `rememberSaveable` would write a typed password into the saved instance state: plain `remember`, lost on rotation on purpose.
    val values = remember(s) { mutableStateOf(emptyMap<String, String>()) }
    val ready = s.fields.filter { it.required }.all { values.value[it.id].orEmpty().isNotBlank() }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (s.instructions.isNotBlank()) Text(s.instructions, color = c.t2, style = BrainType.body)
        if (s.problem != null) Text(stringResource(bridgeLoginProblemText(s.problem)), color = c.rose, style = BrainType.meta)
        s.fields.forEach { f ->
            val secret = f.kind == "password"
            OutlinedTextField(
                value = values.value[f.id].orEmpty(), onValueChange = { v -> values.value = values.value + (f.id to v) },
                modifier = Modifier.fillMaxWidth(), singleLine = true, label = { Text(fieldLabel(f)) },
                visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
                keyboardOptions = KeyboardOptions(
                    keyboardType = when (f.kind) { "password" -> KeyboardType.Password; "2fa_code", "phone_number" -> KeyboardType.Number; "email" -> KeyboardType.Email; else -> KeyboardType.Text },
                    autoCorrectEnabled = false,
                ),
            )
        }
        Text(stringResource(Res.string.bridge_login_input_hint), color = c.t3, style = BrainType.meta)
        BrainButton(stringResource(Res.string.bridge_login_send), { onSubmit(values.value) }, enabled = ready)
    }
}

@Composable
private fun WebSignIn(s: BridgeLoginUi.Cookies, onCookies: (String) -> Unit) {
    val c = BrainTheme.colors
    var paste by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        Text(stringResource(Res.string.bridge_login_web_hint), color = c.t2, style = BrainType.meta, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
        if (s.problem != null) Text(stringResource(bridgeLoginProblemText(s.problem)), color = c.rose, style = BrainType.meta, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        if (paste) {
            PasteCookies(onSend = onCookies, onBack = { paste = false })
        } else {
            InstagramSignInWebView(s, onSignedIn = onCookies, modifier = Modifier.weight(1f).fillMaxWidth())
            BrainButton(stringResource(Res.string.bridge_login_paste_cta), { paste = true }, filled = false, modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp))
        }
    }
}

@Composable
private fun PasteCookies(onSend: (String) -> Unit, onBack: () -> Unit) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(Res.string.bridge_login_paste_hint), color = c.t2, style = BrainType.body)
        OutlinedTextField(
            value = text, onValueChange = { text = it }, modifier = Modifier.fillMaxWidth().height(180.dp),
            label = { Text(stringResource(Res.string.bridge_login_paste_label)) },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            BrainButton(stringResource(Res.string.bridge_login_send), { onSend(text) }, enabled = text.isNotBlank())
            BrainButton(stringResource(Res.string.bridge_login_use_web), onBack, filled = false)
        }
    }
}

private const val INSTAGRAM_COOKIE_URL = "https://www.instagram.com"

/**
 * The site's own sign-in with a fresh cookie jar. [CookieManager] is app-global, so it is emptied before the page loads, right
 * after the cookies are read and when the view goes away: a browser that kept the session would rotate the very cookies the
 * bridge now owns. The cookies are read only once every required name is present (HttpOnly ones included: `CookieManager`
 * returns them), after any page load or in-page navigation on instagram.com.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun InstagramSignInWebView(s: BridgeLoginUi.Cookies, onSignedIn: (String) -> Unit, modifier: Modifier) {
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
                // The bridge names the user agent its session is meant to come from; without one the WebView's own stays.
                if (s.userAgent.isNotBlank()) settings.userAgentString = s.userAgent
                cm.setAcceptCookie(true)
                cm.setAcceptThirdPartyCookies(this, true)
                fun check(url: String?) {
                    if (delivered || url == null || !url.startsWith("https://www.instagram.com/")) return
                    val header = cm.getCookie(INSTAGRAM_COOKIE_URL).orEmpty()
                    if (!hasRequiredCookies(header, s.required)) return
                    delivered = true
                    cm.removeAllCookies(null)
                    cm.flush()
                    onSignedIn(header)
                }
                webViewClient = object : WebViewClient() {
                    // Only Instagram's own pages (and Facebook for "Continue with Facebook") load in this view: no phishing page, no http.
                    override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean =
                        !LoginUrlPolicy.allows(request?.url?.toString(), LoginUrlPolicy.INSTAGRAM)
                    override fun onPageFinished(view: WebView?, finished: String?) = check(finished)
                    override fun doUpdateVisitedHistory(view: WebView?, url: String?, isReload: Boolean) = check(url)
                }
                loadUrl(s.loginUrl.takeIf { LoginUrlPolicy.allows(it, LoginUrlPolicy.INSTAGRAM) } ?: "$INSTAGRAM_COOKIE_URL/accounts/login/")
            }
        },
        onRelease = { it.stopLoading(); it.clearHistory(); it.clearCache(true); it.destroy() },
    )
}
