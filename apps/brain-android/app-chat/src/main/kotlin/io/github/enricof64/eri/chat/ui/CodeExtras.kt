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

/**
 * What a Code session plugs into the chat's [ConversationPane]: the session
 * header (status, mode, project · model, «Modifiche»), QuERI's banner, the
 * approvals and the end of the session, how each turn ended, the live status
 * line and the terminal, the permission chip and the ring in the composer.
 * [o] null = the session is not open (gone, or not loaded yet).
 */
@Composable
internal fun codeExtras(o: OpenSession?, vm: CodeViewModel, onOpenCode: () -> Unit, onRetry: () -> Unit): ConversationExtras {
    val name = stringResource(Res.string.code_chat_name)
    if (o == null) {
        val gone = stringResource(Res.string.code_chat_gone)
        return ConversationExtras(name = name, onName = onOpenCode, canSend = false, closedBar = { NoticeBar(gone) })
    }
    val closedText = when {
        o.loading -> stringResource(Res.string.code_chat_loading)
        o.loadFailed -> stringResource(Res.string.code_chat_load_failed)
        o.status == CodeStatus.PENDING_APPROVAL -> stringResource(Res.string.code_direct_waiting)
        else -> stringResource(Res.string.code_chat_closed)
    }
    val retry = stringResource(Res.string.retry)
    val hint = stringResource(when {
        o.session.awaitingFirstMessage -> Res.string.code_first_message_hint
        o.active -> Res.string.code_steer_hint
        else -> Res.string.code_message_hint
    })
    val tabPanel: (@Composable (Modifier) -> Unit)? = when (o.tab) {
        CodeTab.CHANGES -> { m -> Box(m) { ChangesPane(o, vm) } }
        CodeTab.PLAN -> if (o.hasPlan) { m -> Box(m) { PlanPane(o, vm) } } else null
        CodeTab.FILES -> { m -> Box(m) { CodeFilesPane(o, vm) } }
        CodeTab.ACTIVITY -> null
    }
    val fold = rememberCodeFold(o.session.id)
    return ConversationExtras(
        header = { CodeHeader(o, vm, fold) },
        listHead = { codeListHead(o, vm) },
        listTail = { codeListTail(o, vm) },
        messageFooter = { m -> io.github.enricof64.eri.chat.code.CodeChat.turnOf(m.id)?.let { i -> o.live.turns.getOrNull(i)?.let { t ->
            Column {
                OutcomeLine(t)
                RiskySummary(t.risky)
            }
        } } },
        aboveComposer = { CodeAboveComposer(o, vm, fold) },
        canSend = io.github.enricof64.eri.chat.code.CodeChat.canSend(o),
        closedBar = { NoticeBar(closedText, action = if (o.loadFailed) retry else null, onAction = onRetry) },
        composerChips = { CodeModeChip(o, vm); CodeModelChips(o, vm) },
        composerHint = hint,
        sendWhileBusy = true,
        contextRing = { CodeContextRing(o, vm) },
        panel = tabPanel,
        // Foldable inner screen / tablet: the changes (or the plan) next to the conversation
        sidePanel = { m ->
            LaunchedEffect(o.session.id) { if (o.diff == null) vm.loadDiff() }
            Box(m) {
                when {
                    o.tab == CodeTab.PLAN && o.hasPlan -> PlanPane(o, vm)
                    o.tab == CodeTab.FILES -> CodeFilesPane(o, vm)
                    else -> ChangesPane(o, vm)
                }
            }
        },
        name = name,
        onName = onOpenCode,
    )
}

/** The fold of one session: narrow window or keyboard open = folded (rules in [CodeFold]). */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun rememberCodeFold(sessionId: String): CodeFoldUi {
    val narrow = io.github.enricof64.eri.chat.code.CodeFold.narrow(androidx.compose.ui.platform.LocalConfiguration.current.screenWidthDp)
    val ime = androidx.compose.foundation.layout.WindowInsets.isImeVisible
    var details by remember(sessionId) { mutableStateOf(io.github.enricof64.eri.chat.code.CodeFold.State()) }
    var live by remember(sessionId) { mutableStateOf(io.github.enricof64.eri.chat.code.CodeFold.State()) }
    LaunchedEffect(ime) {
        if (!ime) {
            details = io.github.enricof64.eri.chat.code.CodeFold.imeClosed(details)
            live = io.github.enricof64.eri.chat.code.CodeFold.imeClosed(live)
        }
    }
    return CodeFoldUi(
        details = details.open(narrow, ime),
        live = live.open(narrow, ime),
        onDetails = { details = io.github.enricof64.eri.chat.code.CodeFold.toggle(details, narrow, ime) },
        onLive = { live = io.github.enricof64.eri.chat.code.CodeFold.toggle(live, narrow, ime) },
    )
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

/** «File» of a session (SPEC §147): its workspace, read-only, with «Scarica» into the phone's Downloads. */
@Composable
private fun CodeFilesPane(o: OpenSession, vm: CodeViewModel) {
    val src = io.github.enricof64.eri.shared.history.CodeFiles.session(o.session.id, o.session.spaceId) ?: return
    val context = LocalContext.current
    val locked = stringResource(Res.string.code_files_locked)
    val tooLarge = stringResource(Res.string.code_files_too_large)
    val binary = stringResource(Res.string.code_files_binary)
    val saved = stringResource(Res.string.code_files_saved, "\u0001")
    val labels = io.github.enricof64.eri.ui.components.FileBrowserLabels(
        root = stringResource(Res.string.code_files_root),
        up = stringResource(Res.string.code_files_up),
        empty = stringResource(Res.string.code_files_empty),
        loading = stringResource(Res.string.code_chat_loading),
        noFolder = stringResource(Res.string.code_files_empty),
        truncated = stringResource(Res.string.code_files_truncated),
        locked = stringResource(Res.string.code_files_locked),
        ignored = stringResource(Res.string.code_files_ignored),
        download = stringResource(Res.string.code_files_download),
        downloading = stringResource(Res.string.code_files_downloading),
        close = stringResource(Res.string.code_files_close),
        tooLarge = stringResource(Res.string.code_files_too_large),
        hint = stringResource(Res.string.code_files_hint),
        textCut = stringResource(Res.string.code_files_text_cut),
        markdown = io.github.enricof64.eri.ui.components.ChatMarkdownLabels(
            stringResource(Res.string.copy_code), stringResource(Res.string.copied), stringResource(Res.string.code)),
    )
    io.github.enricof64.eri.ui.components.FileBrowser(
        key = src.id,
        rootName = o.session.path.orEmpty(),
        labels = labels,
        load = { path, _ -> vm.browseFiles(src, path) },
        preview = { e, _ -> vm.previewFile(src, e.path) },
        download = { e, _ ->
            try {
                val uri = vm.downloadFile(src, e.path) { w ->
                    io.github.enricof64.eri.ui.components.FileDownloads.save(context, e.name, e.mime, w)
                }
                Toast.makeText(context, saved.replace("\u0001", io.github.enricof64.eri.shared.history.CodeFiles.safeName(e.name)), Toast.LENGTH_SHORT).show()
                io.github.enricof64.eri.ui.components.FileDownloads.open(context, e.name, e.mime, uri)
            } catch (x: kotlinx.coroutines.CancellationException) {
                throw x
            } catch (x: Throwable) {
                Toast.makeText(context, codeFileError(x, locked, tooLarge, binary) ?: vm.describeError(x), Toast.LENGTH_LONG).show()
            }
        },
        errorText = { codeFileError(it, locked, tooLarge, binary) ?: vm.describeError(it) },
    )
}

private fun codeFileError(e: Throwable, locked: String, tooLarge: String, binary: String): String? {
    val api = e as? io.github.enricof64.eri.shared.net.BrainApiException ?: return null
    return when {
        api.code == "browse.locked" -> locked
        api.code == "browse.too_large" || api.status == 413 -> tooLarge
        api.code == "browse.binary" || api.status == 415 -> binary
        else -> null
    }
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
