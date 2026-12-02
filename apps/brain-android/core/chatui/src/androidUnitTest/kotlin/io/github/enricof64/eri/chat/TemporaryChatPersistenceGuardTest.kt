// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * Guard for the temporary chat's completeness plan (docs: `chat-temporanea-completa`, block B0, SPEC §713).
 *
 * The temporary chat will run in `ConversationViewModel` with every persistence cut. That only holds if nobody adds a store, a
 * saved-state call or a global without deciding what a temporary chat does with it. These tests fail on the day someone does:
 * the fix is to add the new item to the table below WITH its decision (and its `NoSave*` in the temporary mode), not to silence it.
 * Reads the sources, so it runs on the JVM only (androidUnitTest).
 */
class TemporaryChatPersistenceGuardTest {
    private val root = File("src/commonMain/kotlin")

    /** Every constructor parameter of `ConversationViewModel` and what a TEMPORARY chat does with it (plan §1, P1-P18). */
    private val decisions = mapOf(
        "source" to "P1 EphemeralSource: archive methods throw, no conversation is ever created",
        "cache" to "P2 NoSaveChatCache",
        "bus" to "P6 private bus, no listener outside",
        "connect" to "B2 ephemeral transport: hello.ephemeral, ready.ephemeral required, resume of the RAM session",
        "hello" to "B2 ephemeral hello: no conversation/session/space/device tools unless the server audit allows (S2)",
        "readAttachment" to "P13 bytes in RAM, sent over the socket, no disk cache",
        "reasoningModel" to "none: not a store",
        "texts" to "none: strings",
        "describe" to "none: error text",
        "offline" to "P4 null: no phone model, no offline queue in a temporary chat",
        "reasoningStore" to "P5 private MemoryReasoningStore, never shared",
        "models" to "reads only (the picker); cloud models allowed, no warning (decision 2026-11-28)",
        "decideApproval" to "P12/S1 replaced by the ephemeral approval card (RAM on the server, same socket)",
        "approvalImageSource" to "P12 not used (no stored approvals)",
        "decideBatch" to "P12 not used",
        "phoneTimer" to "P16 explicit user action towards the Clock, with confirmation, never saved",
        "clockHost" to "P16 same",
        "chatPrefsStore" to "P5 read-only: the value is inherited, nothing is written",
        "phoneLocation" to "P16 only after the server audit S2",
        "outboxStore" to "P3 NoSaveOutbox (SPEC 714): a message that cannot be sent goes back to the field",
        "nowMs" to "none: clock",
        "describeWhat" to "none: error text",
        "offlineQueue" to "P4 null",
        "scope" to "none: coroutine scope",
        "createRequest" to "P1 never called: no conversation is created",
        "hostActions" to "P16 only after S2",
        "newTurnId" to "none: ids",
        "releaseAttachments" to "P13 releases RAM/URIs",
        "choiceStore" to "P5 private in-memory choice, never shared",
        "temporaryMode" to "B1 the mode itself: true requires EphemeralSource/NoSave* (requireTemporaryDeps), ChatFocus not touched",
    )

    @Test fun everyViewModelConstructorParameterHasATemporaryChatDecision() {
        val text = File(root, "io/github/enricof64/eri/chat/conversation/ConversationViewModel.kt").readText()
        val head = text.substringAfter("class ConversationViewModel(").substringBefore("\n) : ViewModel")
        // parameters sit at four spaces of indent: `internal val name: Type` / `private val name` / `name: Type`
        val names = head.lines().filter { it.startsWith("    ") && !it.startsWith("     ") && !it.trim().startsWith("/") && !it.trim().startsWith("*") }
            .mapNotNull { Regex("""^\s{4}(?:internal |private )?(?:val )?(\w+)\s*:""").find(it)?.groupValues?.get(1) }
        assertTrue(names.size > 20, "the parser found only $names")
        val missing = names.filter { it !in decisions }
        assertTrue(missing.isEmpty(), "ConversationViewModel has new parameter(s) $missing: decide what a temporary chat does with them " +
            "(add to `decisions`, and a NoSave* in the temporary mode if it is a store)")
        val stale = decisions.keys.filter { it !in names }
        assertTrue(stale.isEmpty(), "the table names parameters that no longer exist: $stale")
    }

    /** `rememberSaveable` writes to the state the system saves when the process is killed: a temporary chat must reach none. */
    private val saveable = mapOf(
        "io/github/enricof64/eri/chat/share/ShareSheet.kt" to 2,
        "io/github/enricof64/eri/chat/ui/AgentGalleryUi.kt" to 3,
        "io/github/enricof64/eri/chat/ui/ChatSettingsUi.kt" to 2,
        "io/github/enricof64/eri/chat/ui/CodeModesUi.kt" to 6,
        "io/github/enricof64/eri/chat/ui/CodeScreens.kt" to 4,
        "io/github/enricof64/eri/chat/ui/CodeTerminalUi.kt" to 2,
        "io/github/enricof64/eri/chat/ui/Composer.kt" to 2,
        "io/github/enricof64/eri/chat/ui/ConversationPane.kt" to 2,
        "io/github/enricof64/eri/chat/ui/Dialogs.kt" to 3,
        "io/github/enricof64/eri/chat/ui/FeedbackDialog.kt" to 2,
        "io/github/enricof64/eri/chat/ui/InlineApprovalCard.kt" to 2,
        "io/github/enricof64/eri/chat/ui/McpScreen.kt" to 13,
        "io/github/enricof64/eri/chat/ui/ProjectEditSheet.kt" to 8, // moved from Dialogs.kt: project management form, not reachable from a temporary chat
        "io/github/enricof64/eri/chat/ui/SchedulesScreen.kt" to 10,
        "io/github/enricof64/eri/chat/ui/StepTimelineView.kt" to 4,
        "io/github/enricof64/eri/chat/ui/WorkProjectUi.kt" to 2,
    )

    @Test fun rememberSaveableDoesNotSpreadWithoutADecision() {
        val found = root.walkTopDown().filter { it.extension == "kt" }
            .map { it.relativeTo(root).path to Regex("rememberSaveable").findAll(it.readText()).count() }
            .filter { it.second > 0 }.toMap()
        val grown = found.filter { (f, n) -> n > (saveable[f] ?: 0) }
        assertTrue(grown.isEmpty(), "new rememberSaveable in $grown: say what the temporary chat does (a `saveable=false` flag, or " +
            "prove the screen is unreachable from it) and update the baseline. Existing files: $saveable")
    }

    /** Global mutable state outside the view model (an `object` holding a flow) is shared with a temporary chat unless it is cut. */
    private val globals = setOf("ChatFocus", "ChatLaunchInbox")

    @Test fun globalFlowHoldersAreKnown() {
        val found = root.walkTopDown().filter { it.extension == "kt" }.flatMap { f ->
            Regex("""(?m)^(?:internal |private |public )?object (\w+)[^{\n]*\{""").findAll(f.readText()).mapNotNull { m ->
                val body = f.readText().substring(m.range.last + 1).substringBefore("\n}\n")
                m.groupValues[1].takeIf { "MutableStateFlow" in body || "MutableSharedFlow" in body }
            }
        }.toSet()
        assertEquals(globals, found, "an `object` that holds a flow is global state: ChatFocus is cut in a temporary chat (P7); decide for the new one")
    }
}
