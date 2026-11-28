package io.github.enricof64.eri.chatui.composer

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.clickable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.intl.Locale
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.ui.Composer
import io.github.enricof64.eri.chat.ui.LocalComposerPlatform
import io.github.enricof64.eri.chat.ui.chatOrbLink
import io.github.enricof64.eri.chat.ui.chatOrbMode
import io.github.enricof64.eri.chat.ui.moneyText
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.NoticeLine
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_attach_camera_denied
import io.github.enricof64.eri.chatui.resources.chat_attach_failed
import io.github.enricof64.eri.chatui.resources.chat_attach_too_big
import io.github.enricof64.eri.chatui.resources.chat_attach_too_many
import io.github.enricof64.eri.chatui.resources.chat_cancel
import io.github.enricof64.eri.chatui.resources.chat_folders_failed
import io.github.enricof64.eri.chatui.resources.chat_paid_ok
import io.github.enricof64.eri.chatui.resources.chat_paid_text
import io.github.enricof64.eri.chatui.resources.chat_paid_title
import io.github.enricof64.eri.chatui.resources.chat_reply_assistant
import io.github.enricof64.eri.chatui.resources.model_chat_total
import io.github.enricof64.eri.chatui.resources.offline_attach_blocked
import io.github.enricof64.eri.chatui.resources.offline_composer_hint
import io.github.enricof64.eri.chatui.resources.offline_composer_queue
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import org.jetbrains.compose.resources.stringResource

/**
 * The composer of ERI Chat on iOS (SPEC 611): the shared [Composer] of Android over the [ChatHost]. The host only hands
 * it the state (what to show, what is sent) and a [ComposerPlatform] for what only iOS can do (pickers, camera, dictation);
 * the field, the «+» menu, the model / reasoning / Deep Search / second-opinion chips, the dictation mic and the send, stop and
 * voice button are Android's. The lines iOS keeps for itself: the linked folders, the context ring, the paid-model question.
 */
@Composable
fun ComposerHost(controller: ChatHost, s: ConversationState, handBack: String?) {
    val running = ConversationReducer.running(s)
    // SPEC §404.4: focus mode keeps only the field and its buttons
    val focusOn = controller.focus?.on?.collectAsState()?.value == true
    // online = the server can answer this chat now (files, dictation and voice need it); canSend also holds for the offline copy, where a message waits in the queue
    val online = s.canSend && !s.loading
    val canSend = (s.canSend || controller.canQueue(s)) && !s.loading
    val tools = controller.tools
    val mc by controller.modelChoice.collectAsState()
    val thinking by controller.thinkingUi.collectAsState()
    val deep by controller.deepSearch.collectAsState()
    val imageMode by controller.conv.imageMode.collectAsState()
    val condenseFailure by controller.condenseFailure.collectAsState()
    val attachments by controller.attachments.collectAsState()
    val editing by controller.drafts.editing.collectAsState()
    val reply by controller.drafts.reply.collectAsState()
    val comma = Locale.current.language == "it"
    val spend = mc.total?.let { ComposerRules.money(it, comma) }

    // a short line over the field: a pick that did not go through, a dictation error
    var notice by remember { mutableStateOf<String?>(null) }
    val tooMany = stringResource(Res.string.chat_attach_too_many)
    val tooBig = stringResource(Res.string.chat_attach_too_big)
    val cameraDenied = stringResource(Res.string.chat_attach_camera_denied)
    val failed = stringResource(Res.string.chat_attach_failed)
    val foldersFailed = stringResource(Res.string.chat_folders_failed)
    val offlineFiles = stringResource(Res.string.offline_attach_blocked)
    LaunchedEffect(controller) {
        controller.attachmentNotices.collect { n ->
            notice = when (n) {
                AttachmentNotice.TOO_MANY -> tooMany
                AttachmentNotice.TOO_BIG -> tooBig
                AttachmentNotice.CAMERA_DENIED -> cameraDenied
                AttachmentNotice.FAILED -> failed
                AttachmentNotice.FOLDERS_FAILED -> foldersFailed
                AttachmentNotice.OFFLINE -> offlineFiles
            }
        }
    }
    LaunchedEffect(notice) { if (notice != null) { delay(5000); notice = null } }

    val platform = remember(controller) { IosComposerPlatform(controller) }
    // SPEC §712: focus mode shows no chips, so the image mode cannot stay on out of sight
    LaunchedEffect(focusOn) { if (focusOn) controller.conv.setImageMode(false) }
    Column {
        notice?.let { NoticeLine(it, onDismiss = { notice = null }) }
        condenseFailure?.let { f ->
            Text(
                stringResource(condenseFailureText(f)),
                style = BrainType.bodySmall.copy(fontSize = 12.sp), color = BrainTheme.colors.rose,
                modifier = Modifier.clickable(onClick = { controller.dismissCondenseFailure() }).padding(horizontal = 16.dp),
            )
        }
        if (tools != null) {
            val pendingFolders by controller.newChatFolders.collectAsState()
            val linked = s.conversation?.knowledgeFolders ?: pendingFolders
            LinkedFolderChips(linked) { f -> controller.setFolders(linked.filterNot { it == f }) }
            FolderPickerSheet(controller.folderLink)
        }
        if (canSend) CompositionLocalProvider(LocalComposerPlatform provides platform) {
            Composer(
                assistantName = stringResource(Res.string.chat_reply_assistant),
                busy = running,
                attachments = attachments,
                editing = editing,
                reasoningOptions = thinking.options,
                reasoningOption = thinking.option,
                reasoningLocked = thinking.locked,
                onReasoningOption = { controller.conv.setReasoningOption(it) },
                onAttach = {},
                onRemoveAttachment = controller::removeAttachment,
                onCancelEdit = controller.drafts::cancelEdit,
                onSend = controller::send,
                onStop = controller::stop,
                onNotice = { notice = it },
                offlineLabel = if (online) null else stringResource(Res.string.offline_composer_queue),
                draft = handBack,
                onDraftConsumed = controller::handBackConsumed,
                onLinkFolder = if (tools != null && online) controller::openFolderPicker else null,
                models = mc.models,
                selectedModel = mc.selected,
                onSelectModel = { controller.conv.selectModel(it) },
                onSecondOpinion = { id: String -> controller.askSecondOpinion(id) }.takeIf { controller.secondOpinionModels().isNotEmpty() },
                defaultModel = mc.defaultModel,
                chatTotal = mc.total?.let { t -> stringResource(Res.string.model_chat_total, moneyText(t.amount, t.currency)) },
                onVoiceChat = controller.voice?.takeIf { online && !running }?.let { v -> { v.start(s.conversation?.id) } },
                deepSearch = deep,
                onDeepSearch = { controller.conv.setDeepSearch(it) },
                imageMode = if (online && !focusOn) imageMode else io.github.enricof64.eri.chat.conversation.ImageModeUi(),
                onImageMode = { controller.conv.setImageMode(it) },
                onImageModel = { controller.conv.selectImageModel(it) },
                contextRing = s.context?.let { ctx ->
                    @Composable { ContextRing(ctx, s.condensing, spend, canCondense = !running && s.canSend && s.conversation != null, onCondense = controller::condense) }
                },
                orbMode = chatOrbMode(s),
                orbLink = chatOrbLink(s, online),
                hint = if (online) null else stringResource(Res.string.offline_composer_hint),
                showDeepSearch = controller.composerEnabled,
                reply = reply?.quote,
                replyWhatsApp = ReplyQuote.isWhatsApp(s.conversation),
                onCancelReply = controller.drafts::cancelReply,
                attachPhotos = tools?.canPickPhotos == true,
                attachCamera = tools?.canTakePhoto == true,
                attachFiles = tools?.canPickFiles == true,
                showDictation = controller.dictation != null,
                capitalizeSentences = true,
                compact = focusOn,
            )
        }
    }
    // a paid model is about to answer for the first time in this chat: the person says yes first
    mc.confirm?.let { ask ->
        AlertDialog(
            onDismissRequest = { controller.dismissPaid() },
            title = { Text(stringResource(Res.string.chat_paid_title)) },
            text = { Text(stringResource(Res.string.chat_paid_text, ask.model.label.ifBlank { ask.model.id })) },
            confirmButton = { TextButton(onClick = { controller.confirmPaid() }) { Text(stringResource(Res.string.chat_paid_ok)) } },
            dismissButton = { TextButton(onClick = { controller.dismissPaid() }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}
