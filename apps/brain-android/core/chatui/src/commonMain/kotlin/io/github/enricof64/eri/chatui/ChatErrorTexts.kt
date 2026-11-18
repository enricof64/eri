package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.net.ChatErrorInfo
import io.github.enricof64.eri.shared.net.ChatErrorKind
import io.github.enricof64.eri.shared.net.ChatErrorKinds
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/**
 * The shared chat's errors in words (iOS Chat and the Brain shell): what failed, the most likely cause and what to
 * do, then the code to quote. The classification is [ChatErrorKinds]; this class only holds the localised sentences,
 * resolved once in composition. Never the exception's own text.
 */
class ChatErrorTexts(
    private val cause: Map<ChatErrorKind, String>,
    private val what: Map<ChatErrorWhat, String>,
    private val lead: String,
    private val code: String,
) {
    /** The sentence for [e]; [at] says what was being done (blank = only the cause). */
    fun text(e: Throwable, at: ChatErrorWhat? = null): String = sentence(ChatErrorKinds.of(e), at)

    /** A turn's error frame ([code] as the server sent it), or null when nobody has a sentence for it. */
    fun frame(code: String, at: ChatErrorWhat? = ChatErrorWhat.SEND): String? {
        val info = ChatErrorKinds.ofFrame(code)
        return if (info.kind == ChatErrorKind.UNKNOWN) null else sentence(info, at)
    }

    /** The sentence for a stored failure ([kind] is a [ChatErrorKind] name, [code] what to quote); null = nothing stored. [at] null = only the cause. */
    fun stored(kind: String?, code: String, at: ChatErrorWhat? = ChatErrorWhat.SEND): String? {
        val k = ChatErrorKind.entries.firstOrNull { it.name == kind } ?: return null
        return sentence(ChatErrorInfo(k, code, retry = false, relogin = false), at)
    }

    private fun sentence(info: ChatErrorInfo, at: ChatErrorWhat?): String {
        val c = cause[info.kind].orEmpty()
        val body = if (at == null) c
        else lead.replace("%1\$s", what[at].orEmpty()).replace("%2\$s", c.replaceFirstChar { it.lowercaseChar() })
        return if (info.code.isBlank()) body else body + "\n" + code.replace("%1\$s", info.code)
    }
}

private fun causeRes(k: ChatErrorKind): StringResource = when (k) {
    ChatErrorKind.NETWORK -> Res.string.chat_err_c_network
    ChatErrorKind.NETWORK_VPN -> Res.string.chat_err_c_network_vpn
    ChatErrorKind.DNS -> Res.string.chat_err_c_dns
    ChatErrorKind.TLS -> Res.string.chat_err_c_tls
    ChatErrorKind.TIMEOUT -> Res.string.chat_err_c_timeout
    ChatErrorKind.AUTH -> Res.string.chat_err_c_auth
    ChatErrorKind.FORBIDDEN -> Res.string.chat_err_c_forbidden
    ChatErrorKind.BUDGET -> Res.string.chat_err_c_budget
    ChatErrorKind.MODEL_UNAVAILABLE -> Res.string.chat_err_c_model_unavailable
    ChatErrorKind.NOT_FOUND -> Res.string.chat_err_c_not_found
    ChatErrorKind.CONFLICT -> Res.string.chat_err_c_conflict
    ChatErrorKind.READ_ONLY -> Res.string.chat_err_c_read_only
    ChatErrorKind.TOO_LARGE -> Res.string.chat_err_c_too_large
    ChatErrorKind.TOO_MANY_FILES -> Res.string.chat_err_c_too_many_files
    ChatErrorKind.FILE_EMPTY -> Res.string.chat_err_c_file_empty
    ChatErrorKind.FILE_UNSUPPORTED -> Res.string.chat_err_c_file_unsupported
    ChatErrorKind.FILE_NOT_CONFIGURED -> Res.string.chat_err_c_file_not_configured
    ChatErrorKind.FILE_INCOMPLETE -> Res.string.chat_err_c_file_incomplete
    ChatErrorKind.FILE_REJECTED -> Res.string.chat_err_c_file_rejected
    ChatErrorKind.RATE -> Res.string.chat_err_c_rate
    ChatErrorKind.BUSY -> Res.string.chat_err_c_busy
    ChatErrorKind.CONTEXT_FULL -> Res.string.chat_err_c_context_full
    ChatErrorKind.UNAVAILABLE -> Res.string.chat_err_c_unavailable
    ChatErrorKind.SERVER_DOWN -> Res.string.chat_err_c_server_down
    ChatErrorKind.RESTARTING -> Res.string.chat_err_c_restarting
    ChatErrorKind.SERVER -> Res.string.chat_err_c_server
    ChatErrorKind.BAD_REQUEST -> Res.string.chat_err_c_bad_request
    ChatErrorKind.UNKNOWN -> Res.string.chat_err_c_unknown
}

private fun whatRes(w: ChatErrorWhat): StringResource = when (w) {
    ChatErrorWhat.SEND -> Res.string.chat_err_what_send
    ChatErrorWhat.REGENERATE -> Res.string.chat_err_what_regenerate
    ChatErrorWhat.LOAD -> Res.string.chat_err_what_load
    ChatErrorWhat.OPEN -> Res.string.chat_err_what_open
    ChatErrorWhat.UPLOAD -> Res.string.chat_err_what_upload
    ChatErrorWhat.LOGIN -> Res.string.chat_err_what_login
    ChatErrorWhat.SAVE -> Res.string.chat_err_what_save
    ChatErrorWhat.SHARE -> Res.string.chat_err_what_share
}

@Composable
fun rememberChatErrorTexts(): ChatErrorTexts {
    val cause = ChatErrorKind.entries.associateWith { stringResource(causeRes(it)) }
    val what = ChatErrorWhat.entries.associateWith { stringResource(whatRes(it)) }
    val lead = stringResource(Res.string.chat_err_lead)
    val code = stringResource(Res.string.chat_err_code)
    return remember(cause, what, lead, code) { ChatErrorTexts(cause, what, lead, code) }
}
