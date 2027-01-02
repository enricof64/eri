// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.onboarding

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.zIndex
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.ContentPaste
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Key
import androidx.compose.material.icons.automirrored.rounded.Login
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_or_token
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_confirm_body
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_confirm_no
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_confirm_title
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_confirm_yes
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_sign_in_account
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_checking
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_none
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_unreachable
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_needs_server
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_needs_https
import io.github.enricof64.eri.ui.ProvidersStatus
import io.github.enricof64.eri.core.onboarding.generated.resources.oidc_sign_in_with
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_back
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_connect
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_legacy_qr
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_new_profile
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_new_profile_hint
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_paste
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_profile_name
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_profile_name_example
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_save_anyway
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_scan_qr
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_server
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_server_hint
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_show_hide
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_token
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_verifying
import io.github.enricof64.eri.ui.oidc.OidcRedirects
import io.github.enricof64.eri.shared.profile.SharedLoginHub
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_use_other_app
import androidx.compose.material3.FilledTonalButton
import io.github.enricof64.eri.ui.oidc.rememberOidcPlatform
import io.github.enricof64.eri.ui.platform.nowMillis
import io.github.enricof64.eri.ui.platform.rememberClipboardReader
import io.github.enricof64.eri.ui.platform.tokenStorageNoteRes
import org.jetbrains.compose.resources.stringResource
import kotlinx.coroutines.delay
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.shared.profile.ProfileInvites
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.account.LegalLinksRow

/**
 * Aggiunta di un profilo: server + token. Il token si verifica subito con
 * `GET /v1/me`; se il server non risponde (rete) si può salvare comunque.
 */
@Composable
fun OnboardingScreen(
    vm: OnboardingViewModel,
    isFirstProfile: Boolean,
    onDone: () -> Unit,
    onBack: (() -> Unit)?,
    onScanQr: () -> Unit,
    /** Invito letto da un QR o da un link `brain://add-profile`: riempie i campi e collega subito. */
    invite: ProfileInvite? = null,
    // Branding: each app passes its own (the core has no app name or host baked in).
    /** Title and subtitle shown when adding the FIRST profile. */
    firstProfileTitle: String,
    firstProfileSubtitle: String,
    /** Pre-filled server address ("" = the user types it or scans a QR). */
    defaultServerUrl: String,
    /** Optional extra action under the QR button (e.g. "use the Second Brain profile"). */
    extraAction: (@Composable () -> Unit)? = null,
    /** Shorter header (small orb, tight spacing) for an app whose sign-in screen has several ways in; the default layout is unchanged. */
    compact: Boolean = false,
    /** An action shown right under the subtitle, above the form (e.g. "Try with demo data", so it needs no scrolling). */
    headerAction: (@Composable () -> Unit)? = null,
    /**
     * «Accedi con <provider>» (SPEC §94.6): this app's id in its redirect
     * `eri://oauth/callback/<app>` (`brain`, `chat`, `notes`, `tasks`). Null =
     * no provider buttons. The providers come from the server.
     */
    oidcApp: String? = null,
    /**
     * True when [invite] came from a link another app or a web page can fire (`brain://add-profile`):
     * nothing is contacted and no profile becomes active until the person confirms the server host.
     * False for the in-app QR scanner, where the person pointed the camera on purpose.
     */
    confirmInvite: Boolean = false,
    /** The person refused a link invite; defaults to [onBack]. */
    onInviteRejected: (() -> Unit)? = onBack,
) {
    val ui by vm.state.collectAsStateWithLifecycle()
    var name by rememberSaveable { mutableStateOf("") }
    var server by rememberSaveable { mutableStateOf(defaultServerUrl) }
    var token by rememberSaveable { mutableStateOf("") }
    var showToken by rememberSaveable { mutableStateOf(false) }
    val readClipboard = rememberClipboardReader()
    val scope = rememberCoroutineScope()

    LaunchedEffect(ui.done) { if (ui.done) { vm.consumeDone(); onDone() } }
    var legacyNotice by rememberSaveable { mutableStateOf(false) }
    // The token in the field was handed over by ERI Brain (never revoked on sign-out); any other way of filling the field clears it.
    var tokenShared by rememberSaveable { mutableStateOf(false) }

    // New QR: one-time code → token (the token never was in the QR). Old QR: token inside, still accepted.
    fun accept(i: ProfileInvite) {
        if (name.isBlank()) name = i.name.orEmpty()
        server = i.server
        val code = i.pairingCode
        if (code != null) {
            legacyNotice = false; token = ""; tokenShared = false
            vm.pair(name, server, code) { token = it }
        } else {
            token = i.token
            legacyNotice = i.legacyQr
            tokenShared = i.shared
            vm.connect(name, server, token, i.shared)
        }
    }

    // A link invite waits for an explicit yes (host shown); a scanned QR connects as before.
    var pendingConfirm by remember(invite) { mutableStateOf(if (confirmInvite) invite else null) }
    LaunchedEffect(invite) {
        if (!confirmInvite) invite?.let { name = it.name.orEmpty(); accept(it) }
    }
    pendingConfirm?.let { inv ->
        AlertDialog(
            onDismissRequest = { pendingConfirm = null; onInviteRejected?.invoke() },
            title = { Text(stringResource(Res.string.onboarding_confirm_title)) },
            text = { Text(stringResource(Res.string.onboarding_confirm_body, inv.serverHost(), inv.name ?: "-")) },
            confirmButton = {
                TextButton(onClick = { pendingConfirm = null; name = inv.name.orEmpty(); accept(inv) }) {
                    Text(stringResource(Res.string.onboarding_confirm_yes))
                }
            },
            dismissButton = {
                TextButton(onClick = { pendingConfirm = null; onInviteRejected?.invoke() }) {
                    Text(stringResource(Res.string.onboarding_confirm_no))
                }
            },
        )
    }

    // «Accedi con <provider>»: which providers this server offers (after typing settles).
    val oidc = rememberOidcPlatform()
    val providers by vm.providers.collectAsStateWithLifecycle()
    val browserUrl by vm.browser.collectAsStateWithLifecycle()
    val redirect by OidcRedirects.pending.collectAsStateWithLifecycle()
    if (oidcApp != null) {
        LaunchedEffect(server) { delay(400); vm.loadProviders(server) }
    }
    LaunchedEffect(browserUrl) {
        browserUrl?.let { if (oidc.openSignInPage(it, onCancelled = vm::signInCancelled)) vm.browserOpened() else vm.browserFailed() }
    }
    LaunchedEffect(redirect) {
        val r = redirect ?: return@LaunchedEffect
        OidcRedirects.consume(r)
        legacyNotice = false; tokenShared = false
        vm.finishSignIn(r, oidc.pendingStore, oidc.deviceName, ::nowMillis,
            onServer = { server = it }, onToken = { token = it })
    }

    // Incollare il contenuto di un QR (JSON o link brain://) nel campo token
    // riempie anche server e nome: è il ripiego quando la fotocamera non c'è.
    fun acceptTokenField(raw: String) {
        val t = raw.trim()
        if (t.startsWith("{") || t.startsWith("brain://", ignoreCase = true)) {
            val p = ProfileInvites.parse(t)
            if (p is InviteParse.Ok) {
                if (p.invite.pairingCode != null) { accept(p.invite); return }
                token = p.invite.token; server = p.invite.server; tokenShared = false
                if (name.isBlank()) name = p.invite.name.orEmpty()
                legacyNotice = p.invite.legacyQr
                return
            }
        }
        token = t; tokenShared = false
    }

    Box(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
        if (onBack != null) {
            // zIndex: the scrolling column below spans the whole width and would otherwise sit on top of the arrow and swallow its taps
            IconButton(onClick = onBack, modifier = Modifier.zIndex(1f).padding(Space.sm)) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.onboarding_back))
            }
        }
        Column(
            Modifier
                .align(Alignment.TopCenter)
                .widthIn(max = 520.dp)
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = Space.xl, vertical = if (compact) Space.lg else Space.xxl),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Spacer(Modifier.height(if (compact) Space.sm else Space.xl))
            EriOrb(size = if (compact) 64.dp else 112.dp, active = ui.verifying)
            Spacer(Modifier.height(if (compact) Space.md else Space.xl))
            Text(
                if (isFirstProfile) firstProfileTitle else stringResource(Res.string.onboarding_new_profile),
                style = if (compact) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.displaySmall,
            )
            Spacer(Modifier.height(Space.sm))
            Text(
                if (isFirstProfile) firstProfileSubtitle
                else stringResource(Res.string.onboarding_new_profile_hint),
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
            if (headerAction != null) {
                Spacer(Modifier.height(Space.md))
                headerAction()
            }
            Spacer(Modifier.height(if (compact) Space.lg else Space.xxl))

            val fieldColors = OutlinedTextFieldDefaults.colors(
                unfocusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                focusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                unfocusedBorderColor = MaterialTheme.colorScheme.outlineVariant,
            )
            OutlinedTextField(
                value = server, onValueChange = { server = it },
                label = { Text(stringResource(Res.string.onboarding_server)) },
                leadingIcon = { Icon(Icons.Rounded.Dns, null) },
                supportingText = { Text(stringResource(Res.string.onboarding_server_hint)) },
                singleLine = true, shape = MaterialTheme.shapes.medium, colors = fieldColors,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(Space.md))
            // optional: left empty it is taken from the server's answer (the person's own name), see `BrainRepository.addProfile`
            OutlinedTextField(
                value = name, onValueChange = { name = it },
                label = { Text(stringResource(Res.string.onboarding_profile_name)) }, placeholder = { Text(stringResource(Res.string.onboarding_profile_name_example)) },
                leadingIcon = { Icon(Icons.Rounded.Person, null) },
                singleLine = true, shape = MaterialTheme.shapes.medium, colors = fieldColors,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth(),
            )
            if (oidcApp != null && providers.isEmpty()) {
                // Sign-in with the account is always visible, so it can be found: it opens once the server is known
                val status by vm.providersStatus.collectAsStateWithLifecycle()
                Spacer(Modifier.height(Space.md))
                Button(
                    onClick = {}, enabled = false, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(54.dp).padding(bottom = Space.xs),
                ) {
                    Icon(Icons.AutoMirrored.Rounded.Login, null, Modifier.size(20.dp))
                    Spacer(Modifier.size(Space.sm))
                    Text(stringResource(Res.string.oidc_sign_in_account), style = MaterialTheme.typography.titleMedium)
                }
                val retry = status == ProvidersStatus.UNREACHABLE
                val plainHttp = status == ProvidersStatus.WAITING && server.trim().startsWith("http://", ignoreCase = true)
                Text(
                    stringResource(when {
                        plainHttp -> Res.string.oidc_needs_https
                        status == ProvidersStatus.LOADING -> Res.string.oidc_checking
                        status == ProvidersStatus.NONE -> Res.string.oidc_none
                        retry -> Res.string.oidc_unreachable
                        else -> Res.string.oidc_needs_server
                    }),
                    style = MaterialTheme.typography.bodySmall,
                    // the retry line is a button: coloured and underlined so it reads as one, not as grey help text
                    color = if (retry) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                    textDecoration = if (retry) TextDecoration.Underline else null,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth()
                        .then(if (retry) Modifier.heightIn(min = 48.dp).clickable(role = Role.Button) { vm.loadProviders(server, force = true) } else Modifier)
                        .padding(vertical = Space.sm),
                )
            }
            if (oidcApp != null && providers.isNotEmpty()) {
                Spacer(Modifier.height(Space.md))
                providers.forEach { p ->
                    Button(
                        onClick = {
                            vm.startSignIn(p, server, oidcApp, name, oidc.pendingStore, ::nowMillis)
                        },
                        enabled = !ui.verifying,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier.fillMaxWidth().height(54.dp).padding(bottom = Space.xs),
                    ) {
                        Icon(Icons.AutoMirrored.Rounded.Login, null, Modifier.size(20.dp))
                        Spacer(Modifier.size(Space.sm))
                        Text(stringResource(Res.string.oidc_sign_in_with, p.label), style = MaterialTheme.typography.titleMedium)
                    }
                }
                Text(
                    stringResource(Res.string.oidc_or_token),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(vertical = Space.sm),
                )
            }
            Spacer(Modifier.height(Space.xs))
            OutlinedTextField(
                value = token, onValueChange = { acceptTokenField(it) },
                label = { Text(stringResource(Res.string.onboarding_token)) }, placeholder = { Text(TOKEN_PLACEHOLDER) },
                leadingIcon = { Icon(Icons.Rounded.Key, null) },
                trailingIcon = {
                    Row {
                        if (token.isEmpty()) {
                            IconButton(onClick = {
                                scope.launch { readClipboard()?.let { acceptTokenField(it) } }
                            }) {
                                Icon(Icons.Rounded.ContentPaste, stringResource(Res.string.onboarding_paste))
                            }
                        } else {
                            IconButton(onClick = { showToken = !showToken }) {
                                Icon(if (showToken) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility, stringResource(Res.string.onboarding_show_hide))
                            }
                        }
                    }
                },
                visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
                singleLine = true, shape = MaterialTheme.shapes.medium, colors = fieldColors,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                modifier = Modifier.fillMaxWidth(),
            )

            if (legacyNotice) {
                Text(
                    stringResource(Res.string.onboarding_legacy_qr), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.fillMaxWidth().padding(top = Space.md),
                )
            }

            AnimatedVisibility(
                visible = ui.error != null,
                enter = fadeIn() + expandVertically(), exit = fadeOut() + shrinkVertically(),
            ) {
                Surface(
                    color = MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.55f),
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().padding(top = Space.lg),
                ) {
                    Column(Modifier.padding(Space.lg)) {
                        Row(verticalAlignment = Alignment.Top) {
                            Icon(Icons.Rounded.WarningAmber, null, tint = MaterialTheme.colorScheme.error, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.size(Space.md))
                            Text(ui.error.orEmpty(), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onErrorContainer)
                        }
                        if (ui.canSaveAnyway) {
                            TextButton(onClick = { vm.saveAnyway(name, server, token, tokenShared) }, modifier = Modifier.align(Alignment.End)) {
                                Text(stringResource(Res.string.onboarding_save_anyway))
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(Space.xl))
            Button(
                onClick = { vm.connect(name, server, token, tokenShared) },
                enabled = !ui.verifying && token.isNotBlank(),
                shape = MaterialTheme.shapes.medium,
                modifier = Modifier.fillMaxWidth().height(54.dp),
            ) {
                if (ui.verifying) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    Spacer(Modifier.size(Space.md))
                    Text(stringResource(Res.string.onboarding_verifying))
                } else Text(stringResource(Res.string.onboarding_connect), style = MaterialTheme.typography.titleMedium)
            }
            Spacer(Modifier.height(Space.md))
            OutlinedButton(
                onClick = onScanQr,
                shape = MaterialTheme.shapes.medium,
                modifier = Modifier.fillMaxWidth().height(50.dp),
            ) {
                Icon(Icons.Rounded.QrCodeScanner, null, Modifier.size(20.dp))
                Spacer(Modifier.size(Space.sm))
                Text(stringResource(Res.string.onboarding_scan_qr))
            }
            // SPEC 770: another ERI app on this iPhone is already signed in (its login sits in the shared Keychain group)
            val offer = remember { if (isFirstProfile) runCatching { SharedLoginHub.offers?.read() }.getOrNull() else null }
            if (offer != null) {
                Spacer(Modifier.height(Space.md))
                FilledTonalButton(
                    onClick = { vm.connect(offer.name, offer.serverUrl, offer.token) },
                    enabled = !ui.verifying,
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(50.dp),
                ) { Text(stringResource(Res.string.onboarding_use_other_app, offer.fromLabel)) }
            }
            if (extraAction != null) {
                Spacer(Modifier.height(Space.md))
                extraAction()
            }
            Spacer(Modifier.height(Space.lg))
            Row(horizontalArrangement = Arrangement.Center, modifier = Modifier.fillMaxWidth()) {
                Text(
                    stringResource(tokenStorageNoteRes),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
            }
            LegalLinksRow(Modifier.padding(top = Space.sm))
        }
    }
}

/** The token placeholder is a format, not a sentence: it is not translated. */
private const val TOKEN_PLACEHOLDER = "sbmcp_…"
