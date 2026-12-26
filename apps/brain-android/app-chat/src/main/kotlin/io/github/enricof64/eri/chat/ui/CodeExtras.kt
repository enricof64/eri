// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.CancellationSignal
import android.widget.Toast
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.State
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.shared.model.ApprovalCard
import kotlinx.coroutines.flow.StateFlow
import io.github.enricof64.eri.chat.BuildConfig
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.code.CodeTab
import io.github.enricof64.eri.chat.code.downloadFile
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.shared.history.CodeStatus
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** Android's [codeConversationExtras]: this window's width and keyboard, and the «File» pane's download into Downloads. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
internal fun codeExtras(o: OpenSession?, vm: CodeViewModel, onOpenCode: () -> Unit, onRetry: () -> Unit): ConversationExtras {
    val width = androidx.compose.ui.platform.LocalConfiguration.current.screenWidthDp
    val ime = androidx.compose.foundation.layout.WindowInsets.isImeVisible
    return codeConversationExtras(o, vm, onOpenCode, onRetry, width, ime) { open, model -> AndroidCodeFiles(open, model) }
}

/** Approve only after the unlock (biometric or the screen lock), like Second Brain's approvals. */
internal fun unlockThen(context: Context, title: String, subtitle: String, onNoLock: () -> Unit, then: () -> Unit) {
    val auths = BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL
    val bm = context.getSystemService(BiometricManager::class.java)
    if (bm == null || bm.canAuthenticate(auths) != BiometricManager.BIOMETRIC_SUCCESS) {
        onNoLock()
        return
    }
    BiometricPrompt.Builder(context)
        .setTitle(title)
        .setSubtitle(subtitle)
        .setAllowedAuthenticators(auths)
        .setConfirmationRequired(true)
        .build()
        .authenticate(CancellationSignal(), context.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = then()
        })
}

/** The approver phone app (Second Brain) shows the request with its own Approve/Deny. */
internal fun openInSecondBrain(context: Context, approvalId: String, notInstalled: String) {
    val i = Intent(Intent.ACTION_VIEW, android.net.Uri.parse("brain://approvals/$approvalId"))
        .setPackage(BuildConfig.SECOND_BRAIN_PACKAGE)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
        context.startActivity(i)
    } catch (_: ActivityNotFoundException) {
        Toast.makeText(context, notInstalled, Toast.LENGTH_LONG).show()
    }
}

@Composable
private fun AndroidCodeFiles(o: OpenSession, vm: CodeViewModel) {
    val context = LocalContext.current
    val saved = stringResource(Res.string.code_files_saved, "\u0001")
    CodeFilesPane(
        o, vm,
        toast = { Toast.makeText(context, it, Toast.LENGTH_LONG).show() },
        download = { e, src ->
            val uri = vm.downloadFile(src, e.path) { w ->
                io.github.enricof64.eri.ui.components.FileDownloads.save(context, e.name, e.mime, w)
            }
            Toast.makeText(context, saved.replace("\u0001", io.github.enricof64.eri.shared.history.CodeFiles.safeName(e.name)), Toast.LENGTH_SHORT).show()
            io.github.enricof64.eri.ui.components.FileDownloads.open(context, e.name, e.mime, uri)
        },
    )
}

/** What the shared ERI Code screens ask of Android (see [CodeHost]): toasts, clipboard, links, the unlock, back, the lifecycle. */
internal class AndroidCodeHost(private val context: Context, private val noSecondBrain: String) : CodeHost {
    override fun toast(text: String, long: Boolean) {
        Toast.makeText(context, text, if (long) Toast.LENGTH_LONG else Toast.LENGTH_SHORT).show()
    }

    override fun openUrl(url: String, newTask: Boolean) {
        runCatching {
            val i = Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))
            context.startActivity(if (newTask) i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) else i)
        }
    }

    override fun openHttps(url: String) = context.openHttps(url)
    override fun copyText(label: String, text: String) = copyToClipboard(context, label, text)
    override fun copySecret(label: String, text: String) = copySecretToClipboard(context, label, text)
    override fun unlockThen(title: String, subtitle: String, onNoLock: () -> Unit, then: () -> Unit) =
        unlockThen(context, title, subtitle, onNoLock, then)

    override fun openApprovalInSecondBrain(approvalId: String) = openInSecondBrain(context, approvalId, noSecondBrain)

    @Composable override fun BackHandler(enabled: Boolean, onBack: () -> Unit) {
        androidx.activity.compose.BackHandler(enabled = enabled, onBack = onBack)
    }

    @Composable override fun <T> collect(flow: StateFlow<T>): State<T> = flow.collectAsStateWithLifecycle()

    @Composable override fun WhileStarted(key: Any?, attach: () -> Unit, detach: () -> Unit) {
        LifecycleStartEffect(key) {
            attach()
            onStopOrDispose { detach() }
        }
    }

    @Composable override fun InlineApproval(card: ApprovalCard, sending: Boolean, error: String?, onDecide: ((Boolean, Boolean) -> Unit)?) {
        InlineApprovalCard(card, sending, error, onDecide)
    }
}

/** Gives the shared Code screens below it Android's [CodeHost]. */
@Composable
internal fun ProvideAndroidCodeHost(content: @Composable () -> Unit) {
    val context = LocalContext.current
    val noSecondBrain = stringResource(Res.string.code_approval_no_sb)
    val host = remember(context, noSecondBrain) { AndroidCodeHost(context, noSecondBrain) }
    CompositionLocalProvider(LocalCodeHost provides host, content = content)
}
