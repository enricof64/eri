package io.github.enricof64.eri.ui.onboarding

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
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
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.core.onboarding.R
import io.github.enricof64.eri.ui.oidc.OidcRedirects
import io.github.enricof64.eri.ui.oidc.PrefsOidcPendingStore
import io.github.enricof64.eri.ui.oidc.oidcDeviceName
import io.github.enricof64.eri.ui.oidc.openSignInPage
import kotlinx.coroutines.delay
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
    /**
     * «Accedi con <provider>» (SPEC §94.6): this app's id in its redirect
     * `eri://oauth/callback/<app>` (`brain`, `chat`, `notes`, `tasks`). Null =
     * no provider buttons. The providers come from the server.
     */
    oidcApp: String? = null,
) {
    val ui by vm.state.collectAsStateWithLifecycle()
    var name by rememberSaveable { mutableStateOf("") }
    var server by rememberSaveable { mutableStateOf(defaultServerUrl) }
    var token by rememberSaveable { mutableStateOf("") }
    var showToken by rememberSaveable { mutableStateOf(false) }
    val clipboard = LocalClipboard.current
    val scope = rememberCoroutineScope()

    LaunchedEffect(ui.done) { if (ui.done) { vm.consumeDone(); onDone() } }
    var notice by rememberSaveable { mutableStateOf<String?>(null) }

    // New QR: one-time code → token (the token never was in the QR). Old QR: token inside, still accepted.
    fun accept(i: ProfileInvite) {
        if (name.isBlank()) name = i.name.orEmpty()
        server = i.server
        val code = i.pairingCode
        if (code != null) {
            notice = null; token = ""
            vm.pair(name, server, code) { token = it }
        } else {
            token = i.token
            notice = if (i.legacyQr) LEGACY_QR_NOTICE else null
            vm.connect(name, server, token)
        }
    }

    LaunchedEffect(invite) {
        invite?.let { name = it.name.orEmpty(); accept(it) }
    }

    // «Accedi con <provider>»: which providers this server offers (after typing settles).
    val context = LocalContext.current
    val providers by vm.providers.collectAsStateWithLifecycle()
    val browserUrl by vm.browser.collectAsStateWithLifecycle()
    val redirect by OidcRedirects.pending.collectAsStateWithLifecycle()
    if (oidcApp != null) {
        LaunchedEffect(server) { delay(400); vm.loadProviders(server) }
    }
    LaunchedEffect(browserUrl) {
        browserUrl?.let { if (openSignInPage(context, it)) vm.browserOpened() else vm.browserFailed() }
    }
    LaunchedEffect(redirect) {
        val r = redirect ?: return@LaunchedEffect
        OidcRedirects.consume(r)
        notice = null
        vm.finishSignIn(r, PrefsOidcPendingStore(context), oidcDeviceName(context), System::currentTimeMillis,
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
                token = p.invite.token; server = p.invite.server
                if (name.isBlank()) name = p.invite.name.orEmpty()
                notice = if (p.invite.legacyQr) LEGACY_QR_NOTICE else null
                return
            }
        }
        token = t
    }

    Box(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
        if (onBack != null) {
            IconButton(onClick = onBack, modifier = Modifier.padding(Space.sm)) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Indietro")
            }
        }
        Column(
            Modifier
                .align(Alignment.TopCenter)
                .widthIn(max = 520.dp)
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = Space.xl, vertical = Space.xxl),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Spacer(Modifier.height(Space.xl))
            EriOrb(size = 112.dp, active = ui.verifying)
            Spacer(Modifier.height(Space.xl))
            Text(
                if (isFirstProfile) firstProfileTitle else "Nuovo profilo",
                style = MaterialTheme.typography.displaySmall,
            )
            Spacer(Modifier.height(Space.sm))
            Text(
                if (isFirstProfile) firstProfileSubtitle
                else "Un profilo è un token di ERI Brain con il suo scope.",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
            Spacer(Modifier.height(Space.xxl))

            val fieldColors = OutlinedTextFieldDefaults.colors(
                unfocusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                focusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                unfocusedBorderColor = MaterialTheme.colorScheme.outlineVariant,
            )
            OutlinedTextField(
                value = name, onValueChange = { name = it },
                label = { Text("Nome del profilo") }, placeholder = { Text("es. Anna") },
                leadingIcon = { Icon(Icons.Rounded.Person, null) },
                singleLine = true, shape = MaterialTheme.shapes.medium, colors = fieldColors,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(Space.md))
            OutlinedTextField(
                value = server, onValueChange = { server = it },
                label = { Text("Server") },
                leadingIcon = { Icon(Icons.Rounded.Dns, null) },
                supportingText = { Text("Solo LAN o Tailscale") },
                singleLine = true, shape = MaterialTheme.shapes.medium, colors = fieldColors,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth(),
            )
            if (oidcApp != null && providers.isNotEmpty()) {
                Spacer(Modifier.height(Space.md))
                providers.forEach { p ->
                    Button(
                        onClick = {
                            vm.startSignIn(p, server, oidcApp, name, PrefsOidcPendingStore(context), System::currentTimeMillis)
                        },
                        enabled = !ui.verifying,
                        shape = MaterialTheme.shapes.medium,
                        modifier = Modifier.fillMaxWidth().height(54.dp).padding(bottom = Space.xs),
                    ) {
                        Icon(Icons.AutoMirrored.Rounded.Login, null, Modifier.size(20.dp))
                        Spacer(Modifier.size(Space.sm))
                        Text(stringResource(R.string.oidc_sign_in_with, p.label), style = MaterialTheme.typography.titleMedium)
                    }
                }
                Text(
                    stringResource(R.string.oidc_or_token),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(vertical = Space.sm),
                )
            }
            Spacer(Modifier.height(Space.xs))
            OutlinedTextField(
                value = token, onValueChange = { acceptTokenField(it) },
                label = { Text("Token") }, placeholder = { Text("sbmcp_…") },
                leadingIcon = { Icon(Icons.Rounded.Key, null) },
                trailingIcon = {
                    Row {
                        if (token.isEmpty()) {
                            IconButton(onClick = {
                                scope.launch {
                                    clipboard.getClipEntry()?.clipData?.takeIf { it.itemCount > 0 }
                                        ?.getItemAt(0)?.text?.let { acceptTokenField(it.toString()) }
                                }
                            }) {
                                Icon(Icons.Rounded.ContentPaste, "Incolla")
                            }
                        } else {
                            IconButton(onClick = { showToken = !showToken }) {
                                Icon(if (showToken) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility, "Mostra/nascondi")
                            }
                        }
                    }
                },
                visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
                singleLine = true, shape = MaterialTheme.shapes.medium, colors = fieldColors,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                modifier = Modifier.fillMaxWidth(),
            )

            notice?.let {
                Text(
                    it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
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
                            TextButton(onClick = { vm.saveAnyway(name, server, token) }, modifier = Modifier.align(Alignment.End)) {
                                Text("Salva comunque")
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(Space.xl))
            Button(
                onClick = { vm.connect(name, server, token) },
                enabled = !ui.verifying && token.isNotBlank(),
                shape = MaterialTheme.shapes.medium,
                modifier = Modifier.fillMaxWidth().height(54.dp),
            ) {
                if (ui.verifying) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    Spacer(Modifier.size(Space.md))
                    Text("Verifico…")
                } else Text("Collega", style = MaterialTheme.typography.titleMedium)
            }
            Spacer(Modifier.height(Space.md))
            OutlinedButton(
                onClick = onScanQr,
                shape = MaterialTheme.shapes.medium,
                modifier = Modifier.fillMaxWidth().height(50.dp),
            ) {
                Icon(Icons.Rounded.QrCodeScanner, null, Modifier.size(20.dp))
                Spacer(Modifier.size(Space.sm))
                Text("Scansiona un QR")
            }
            if (extraAction != null) {
                Spacer(Modifier.height(Space.md))
                extraAction()
            }
            Spacer(Modifier.height(Space.lg))
            Row(horizontalArrangement = Arrangement.Center, modifier = Modifier.fillMaxWidth()) {
                Text(
                    "Il token resta sul telefono, cifrato con l'Android Keystore.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
            }
        }
    }
}

/** An old «Collega l'app» QR (raw token inside): it still works during the transition. */
private const val LEGACY_QR_NOTICE =
    "QR nel formato vecchio (contiene il token, valido un anno): funziona ancora, ma è deprecato. " +
        "Rigeneralo dalla dashboard: i QR nuovi valgono 5 minuti e una volta sola."
