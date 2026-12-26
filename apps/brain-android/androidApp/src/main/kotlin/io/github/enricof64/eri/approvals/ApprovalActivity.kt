// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.approvals

import io.github.enricof64.eri.container
import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Bundle
import android.os.CancellationSignal
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.lifecycleScope
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.R
import io.github.enricof64.eri.security.ApprovalAuth
import io.github.enricof64.eri.shared.model.ApprovalSummary
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Dettaglio di una richiesta di approvazione (verbo, bersaglio, chi la chiede,
 * conto alla rovescia) con «Approva» / «Nega».
 *
 * «Approva» chiede SEMPRE lo sblocco (BiometricPrompt di sistema, biometria
 * forte o PIN/sequenza/password) e solo dopo chiama il server. La biometria
 * vale solo finché è quella confermata col PIN del proprietario: vedi
 * [ApprovalAuth] (e i suoi limiti). Aperta dal
 * tasto «Approva» della notifica ([EXTRA_AUTO_APPROVE]) chiede lo sblocco
 * subito; dal corpo della notifica, da «Notifiche» o da `brain://approvals/<id>`
 * mostra il dettaglio e aspetta.
 *
 * Usa l'API di sistema (`android.hardware.biometrics`, minSdk 31) e non
 * androidx.biometric: niente dipendenza nuova e niente FragmentActivity.
 */
class ApprovalActivity : ComponentActivity() {

    private sealed interface Ui {
        data object Loading : Ui
        data class Ready(val r: ApprovalRequest?, val nonce: String?, val busy: Boolean = false, val message: String? = null) : Ui
        data class Done(val title: String, val body: String) : Ui
    }

    private var ui by mutableStateOf<Ui>(Ui.Loading)
    private var id: String = ""
    private var profileId: String? = null
    private var pushNonce: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        id = intent.getStringExtra(EXTRA_ID)?.takeIf { ApprovalLogic.validId(it) } ?: run { finish(); return }
        profileId = intent.getStringExtra(EXTRA_PROFILE)
        pushNonce = intent.getStringExtra(EXTRA_NONCE)?.takeIf { ApprovalLogic.validNonce(it) }
        val auto = intent.getBooleanExtra(EXTRA_AUTO_APPROVE, false) && savedInstanceState == null
        setContent { BrainAppTheme(systemBars = false) { Screen() } }
        load(autoApprove = auto)
    }

    private fun load(autoApprove: Boolean) {
        lifecycleScope.launch {
            val r = try {
                ApprovalsCore.api(this@ApprovalActivity, profileId)?.approval(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                null
            }
            // Il nonce del server vale per le richieste ancora in attesa; senza
            // rete resta quello arrivato nella notifica.
            val nonce = r?.nonce ?: pushNonce
            ui = Ui.Ready(r, nonce, message = if (r != null && r.status == "pending" && nonce == null)
                getString(R.string.approval_no_nonce) else null)
            // Only a request that was fetched and is still pending is prompted by itself; otherwise the detail
            // screen (with Retry) is shown and nothing is approved on the strength of the push alone.
            if (ApprovalLogic.autoPrompt(autoApprove, r?.status)) approve()
        }
    }

    private fun approve() {
        val st = ui as? Ui.Ready ?: return
        // Approving needs the request as the server returned it: never the push nonce alone.
        val req = st.r
        if (req == null || !ApprovalLogic.canApprove(true, req.status)) {
            ui = st.copy(message = getString(R.string.approval_unreadable))
            return
        }
        val nonce = req.nonce ?: run { ui = st.copy(message = getString(R.string.approval_missing_data)); return }
        // Biometrics only while they are the set the owner confirmed with the PIN (ApprovalAuth).
        val mode = ApprovalAuth.mode(profileId)
        val auths = if (mode == ApprovalAuth.Mode.BIOMETRIC_OR_CREDENTIAL) {
            BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL
        } else {
            BiometricManager.Authenticators.DEVICE_CREDENTIAL
        }
        val bm = getSystemService(BiometricManager::class.java)
        if (bm == null || bm.canAuthenticate(auths) != BiometricManager.BIOMETRIC_SUCCESS) {
            // Senza un blocco schermo non c'è modo di sapere che a premere sia
            // il proprietario: si rifiuta, invece di approvare senza verifica.
            ui = st.copy(message = getString(R.string.approval_need_lock))
            return
        }
        val what = req.text.ifBlank { "${req.verb} ${req.arg}" }
        BiometricPrompt.Builder(this)
            .setTitle(getString(R.string.approval_prompt_title))
            // the full text goes in the description, which is not cut short like the title
            .setDescription(what)
            .setSubtitle(
                if (mode == ApprovalAuth.Mode.BIOMETRIC_OR_CREDENTIAL) getString(R.string.approval_prompt_sub, container.profiles.assistantSentenceName())
                else getString(R.string.approval_prompt_sub_pin),
            )
            .setAllowedAuthenticators(auths)
            .setConfirmationRequired(true)
            .build()
            .authenticate(CancellationSignal(), mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    // The PIN confirmed the biometrics enrolled now: from the next approval they count.
                    if (mode == ApprovalAuth.Mode.CREDENTIAL_ONLY &&
                        result.authenticationType == BiometricPrompt.AUTHENTICATION_RESULT_TYPE_DEVICE_CREDENTIAL
                    ) ApprovalAuth.arm(profileId)
                    decide(ApprovalDecision.APPROVE, nonce)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    (ui as? Ui.Ready)?.let { ui = it.copy(message = getString(R.string.approval_not_approved, errString)) }
                }
            })
    }

    private fun decide(decision: String, nonce: String) {
        val st = ui as? Ui.Ready ?: return
        ui = st.copy(busy = true, message = null)
        lifecycleScope.launch {
            ui = try {
                val api = ApprovalsCore.api(this@ApprovalActivity, profileId) ?: error(getString(R.string.approval_profile_missing))
                val r = api.decideApproval(id, decision, nonce)
                val what = r.text.ifBlank { "${r.verb} ${r.arg}" }
                val (t, b) = if (decision == ApprovalDecision.APPROVE) {
                    getString(R.string.approval_approved_title, what) to getString(R.string.approval_approved_body)
                } else {
                    getString(R.string.approval_denied_title, what) to getString(R.string.approval_denied_body)
                }
                ApprovalsCore.showOutcome(applicationContext, id, t, b, profileId)
                Ui.Done(t, b)
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                st.copy(busy = false, message = ApprovalLogic.errorLabel(e.status, e.code))
            } catch (e: Exception) {
                st.copy(busy = false, message = getString(R.string.approval_error, e.message ?: getString(R.string.approval_unknown)))
            }
        }
    }

    @Composable
    private fun Screen() {
        Box(Modifier.fillMaxSize().padding(Space.gutter), contentAlignment = Alignment.Center) {
            Surface(
                shape = MaterialTheme.shapes.extraLarge,
                tonalElevation = 6.dp,
                shadowElevation = 12.dp,
                modifier = Modifier.widthIn(max = 520.dp).fillMaxWidth().navigationBarsPadding(),
            ) {
                Column(Modifier.padding(Space.xl), verticalArrangement = Arrangement.spacedBy(Space.md)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Dns, null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(28.dp))
                        Spacer(Modifier.size(Space.sm))
                        Text(stringResource(R.string.approval_title, assistantLabel()), style = MaterialTheme.typography.titleMedium)
                    }
                    when (val s = ui) {
                        Ui.Loading -> Box(Modifier.fillMaxWidth().height(120.dp), contentAlignment = Alignment.Center) {
                            CircularProgressIndicator()
                        }
                        is Ui.Ready -> Ready(s)
                        is Ui.Done -> {
                            Text(s.title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
                            Text(s.body, style = MaterialTheme.typography.bodyMedium)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                                TextButton(onClick = { finish() }) { Text(stringResource(R.string.approval_close)) }
                            }
                        }
                    }
                }
            }
        }
    }

    @Composable
    private fun Ready(s: Ui.Ready) {
        val r = s.r
        var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
        LaunchedEffect(r?.id) { while (true) { delay(1000); now = System.currentTimeMillis() } }
        if (r == null) {
            Text(stringResource(R.string.approval_unreadable), style = MaterialTheme.typography.bodyMedium)
        } else {
            Text(r.text.replaceFirstChar { it.uppercase() } + "?", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.SemiBold)
            Detail(stringResource(R.string.approval_label_command), "${r.verb} ${r.arg}", mono = true)
            Detail(stringResource(R.string.approval_label_requested_by), r.requester)
            val open = ApprovalLogic.canDecide(r.status, r.expiresMillis, now)
            Detail(
                stringResource(R.string.approval_label_status),
                if (open) stringResource(R.string.approval_pending_expires, ApprovalLogic.countdown(r.expiresMillis, now))
                else ApprovalLogic.decidedLabel(r.status, r.decidedAt?.let { (it * 1000).toLong() },
                    r.expiresMillis, now, ::hhmm) ?: ApprovalLogic.statusLabel(r.status),
            )
            if (!open) {
                r.humanResult?.let { Detail(stringResource(R.string.approval_label_outcome), it) }
                ApprovalSummary.details(r.result)?.let { TechDetails(it) }
            }
            Text(
                stringResource(R.string.approval_only_if_you),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        s.message?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
        val pending = r == null || ApprovalLogic.canDecide(r.status, r.expiresMillis, now)
        val canAct = s.nonce != null && !s.busy && pending
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Space.sm, Alignment.End)) {
            TextButton(onClick = { finish() }) { Text(stringResource(R.string.approval_close)) }
            if (!s.busy && pending && (r == null || s.nonce == null)) {
                // could not read the request (or its nonce): try again instead of a dead end
                OutlinedButton(onClick = { ui = Ui.Loading; load(autoApprove = false) }) { Text(stringResource(R.string.approval_retry)) }
            }
            if (canAct) {
                OutlinedButton(onClick = { s.nonce?.let { decide(ApprovalDecision.DENY, it) } }) { Text(stringResource(R.string.approval_deny)) }
                if (ApprovalLogic.canApprove(r != null, r?.status)) {
                    Button(onClick = { approve() }) { Text(stringResource(R.string.approval_approve)) }
                }
            } else if (s.busy) {
                CircularProgressIndicator(Modifier.size(28.dp))
            }
        }
    }

    private fun hhmm(millis: Long): String = SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(millis))

    /** Raw outcome (often JSON), folded by default. */
    @Composable
    private fun TechDetails(raw: String) {
        var open by remember { mutableStateOf(false) }
        Column {
            TextButton(onClick = { open = !open }, contentPadding = PaddingValues(0.dp)) {
                Text(stringResource(if (open) R.string.approval_tech_hide else R.string.approval_tech_show))
            }
            if (open) {
                Text(raw.take(4000), style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.heightIn(max = 220.dp).verticalScroll(rememberScrollState()))
            }
        }
    }

    @Composable
    private fun Detail(label: String, value: String, mono: Boolean = false) {
        Column {
            Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(value, style = MaterialTheme.typography.bodyLarge, fontFamily = if (mono) FontFamily.Monospace else null)
        }
    }

    companion object {
        const val EXTRA_ID = "io.github.enricof64.eri.approval.id"
        const val EXTRA_PROFILE = "io.github.enricof64.eri.approval.profile"
        const val EXTRA_NONCE = "io.github.enricof64.eri.approval.nonce"
        const val EXTRA_AUTO_APPROVE = "io.github.enricof64.eri.approval.auto"
    }
}
