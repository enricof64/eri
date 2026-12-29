// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.sms.DeviceRegion
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.sms.UnifiedRooms
import io.github.enricof64.eri.messaggi.domain.sms.isLocalRoomId
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.messaggi.push.MessaggiPushManager
import io.github.enricof64.eri.shared.model.BridgeInfo
import io.github.enricof64.eri.shared.model.BridgeStatus
import io.github.enricof64.eri.shared.model.PendingReply
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** [timedOut]: the homeserver did not answer within [LOGIN_TIMEOUT_MS]; the screen words it (the model holds no strings). */
data class LoginUi(val loading: Boolean = false, val error: String? = null, val timedOut: Boolean = false)

/** How long a sign-in waits for an unreachable homeserver before the form comes back with a message. */
internal const val LOGIN_TIMEOUT_MS = 20_000L

/** Roadmap item 7 ("who you haven't replied to") Lista card state — see
 * [MessaggiViewModel.pendingReplies]'s own doc. [Hidden] covers every case that should show
 * NOTHING (no card at all, not even a dismissible one): no ERI profile linked at all, 403
 * `scope.primary_only` on a secondary profile (SPEC: "not an error state to alarm the user with"),
 * a plain network failure, or anything else unexpected — all fail quiet, per the task's own hard
 * requirement. [Unavailable] is the ONE case the API contract calls out for a visible (but still
 * dismissible, still compact) generic notice: 503 `messaging.matrix_not_configured`/
 * `messaging.owner_not_configured`, a genuine server-side misconfiguration worth a line, not a
 * silent nothing. [Loaded] with an empty list also renders nothing — "legitimately nothing
 * pending" is not a notice-worthy state either. */
sealed interface PendingRepliesUi {
    data object Idle : PendingRepliesUi
    data object Loading : PendingRepliesUi
    data class Loaded(val entries: List<PendingReply>) : PendingRepliesUi
    data object Unavailable : PendingRepliesUi
    data object Hidden : PendingRepliesUi
}

/** Auth + the unified chat list; the sync loop itself lives in [MessaggiContainer.engine]
 * so it keeps running across configuration changes and is the single source of truth.
 *
 * "Nuovo messaggio" (Obj 1) and the router hand-off (Obj 3) now live in [ComposerViewModel] /
 * `MessaggiApp`'s own routing `LaunchedEffect` — this class only exposes the raw
 * [MessaggiContainer.pendingLaunch] signal and lets `MessaggiApp` clear it once acted on. */
class MessaggiViewModel(private val app: MessaggiContainer) : ViewModel() {
    val signInState = app.engine.signIn
    private val smsCategory = ChatCategory(RoomAccumulator.SMS_RCS_CATEGORY_ID, RoomAccumulator.SMS_RCS_LABEL, RoomSource.SMS_RCS)
    private val mmsPlaceholder = app.appContext.getString(R.string.sms_mms_placeholder)

    /** The bridge's rooms with, when «Read SMS from this phone» is on, this phone's SMS merged in:
     * ONE conversation per correspondent, a message present in both sources once (see
     * [UnifiedRooms]). With the switch off (or no permission) this is exactly the engine's list. */
    val rooms: StateFlow<List<ChatRoom>> = combine(app.engine.rooms, app.engine.messages, app.localSms.state, app.localSmsRead.marks, app.statusPrefs.showFlow) { allRooms, messages, sms, _, showStatus ->
        val rooms = visibleRooms(allRooms, showStatus)
        if (!sms.active || sms.messages.isEmpty()) rooms
        else UnifiedRooms.merge(
            rooms = rooms, matrixMessages = messages, local = sms.messages, smsCategory = smsCategory,
            readUpTo = app.localSmsRead::readUpTo, nameFor = app.contactResolver::nameFor,
            regionCc = DeviceRegion.callingCode(app.appContext), mmsPlaceholder = mmsPlaceholder,
        )
    }.flowOn(Dispatchers.Default).stateIn(viewModelScope, SharingStarted.Eagerly, visibleRooms(app.engine.rooms.value, app.statusPrefs.showWhatsAppStatus))

    /** The «SMS/RCS» filter chip also exists when only the phone's SMS are available (no bridge space). */
    val categories: StateFlow<List<ChatCategory>> = combine(app.engine.categories, app.localSms.state) { cats, sms ->
        if (sms.active && cats.none { it.id == smsCategory.id }) cats + smsCategory else cats
    }.stateIn(viewModelScope, SharingStarted.Eagerly, app.engine.categories.value)
    val syncError = app.engine.syncError

    /** The bridge has no SMS/RCS account space (unpaired, or never set up): RCS-only chats are missing. */
    val bridgeSmsMissing: StateFlow<Boolean> = app.engine.categories.map { cats -> cats.none { it.id == smsCategory.id } }
        .stateIn(viewModelScope, SharingStarted.Eagerly, app.engine.categories.value.none { it.id == smsCategory.id })

    /** Whether the Matrix side has synced at least once (or restored its cache): what routing decisions need. */
    val matrixSyncedOnce: StateFlow<Boolean> = app.engine.hasSyncedOnce

    /** What the chat list shows instead of «Syncing…»: also true as soon as the phone's SMS are loaded,
     * so the list never waits on Matrix (no internet, bridge down). */
    val hasSyncedOnce: StateFlow<Boolean> = combine(app.engine.hasSyncedOnce, app.localSms.state) { synced, sms -> synced || (sms.active && sms.loaded) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, app.engine.hasSyncedOnce.value)
    val pendingLaunch: StateFlow<LaunchTarget?> = app.pendingLaunch

    private val _login = MutableStateFlow(LoginUi())
    val login: StateFlow<LoginUi> = _login.asStateFlow()

    /** The "Sposta in Canali"/"Togli da Canali" manual override (feature request: "posso farlo
     * anche a mano io stesso dai settings della chat") — roomId -> override, read once from
     * [io.github.enricof64.eri.messaggi.data.RoomLocalPrefs] at construction (see
     * [io.github.enricof64.eri.messaggi.data.RoomLocalPrefs.allForceChannelOverrides]'s own doc on
     * why that scan happens exactly once) and kept in memory from then on, updated incrementally
     * by [setChannelOverride] — never re-scanned. */
    private val _channelOverrides = MutableStateFlow(app.roomPrefs.allForceChannelOverrides())
    val channelOverrides: StateFlow<Map<String, Boolean>> = _channelOverrides.asStateFlow()

    // ── roadmap item 7: proactive "who you haven't replied to" (Lista card) ──

    private val _pendingReplies = MutableStateFlow<PendingRepliesUi>(PendingRepliesUi.Idle)

    /** Fetched here, in THIS screen-level ViewModel — never inside `ChatListScreen` itself: that
     * composable unmounts every time a chat opens and closes on the narrow layout (see its own
     * doc on [ChatListScreen.listState]/[ChatListScreen.unreadOnly] for the identical reason),
     * so a fetch/dismiss state kept inside it would silently re-nag (and re-fetch) on every single
     * chat open/close — exactly what the task's own "never nags" requirement forbids. */
    val pendingReplies: StateFlow<PendingRepliesUi> = _pendingReplies.asStateFlow()

    private val _pendingRepliesDismissed = MutableStateFlow(false)

    /** Session-only "hide for now" (see [dismissPendingReplies]'s own doc) — local state is
     * enough: the task only asks that it not persist server-side, and surviving the ViewModel's
     * own lifetime (this screen's lifetime) already satisfies "never nags with something that
     * can't be dismissed" without any extra storage. */
    val pendingRepliesDismissed: StateFlow<Boolean> = _pendingRepliesDismissed.asStateFlow()

    // ── Google Messages bridge health (banner + Settings row) ──

    private val _bridgeStatus = MutableStateFlow<BridgeStatus?>(null)

    /** `null` until fetched, and again whenever nothing trustworthy is known (no ERI profile, a
     * secondary profile's 403, a network error): [isBridgeDisconnected] is the only thing the UI
     * reads, and only a confirmed `disconnected` shows anything. */
    val bridgeStatus: StateFlow<BridgeStatus?> = _bridgeStatus.asStateFlow()
    private var bridgeJob: Job? = null

    private val _bridges = MutableStateFlow<List<BridgeInfo>>(emptyList())

    /** The bridges the server offers for linking from the app (SPEC §719): empty until fetched, and on any failure
     * other than a network blip (which keeps what was known). */
    val bridges: StateFlow<List<BridgeInfo>> = _bridges.asStateFlow()

    /** Unlinks [bridgeId] (the person already confirmed) and refreshes the list. */
    fun logoutBridge(bridgeId: String) {
        viewModelScope.launch {
            try { app.repository.api().bridgeLogout(bridgeId) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* the refresh below shows the truth */ }
            refreshBridgeStatus(force = true)
        }
    }

    // ── inbox-wide "Chiedi a ERI" (header orb panel, `InboxAssistSheet`) ─────
    // Declared ABOVE `init`: the init block below calls `resetInboxAsk()` synchronously (the
    // first `collect` of `app.profiles.state` runs inline on `Dispatchers.Main.immediate`, with
    // no suspension, since a MutableStateFlow always has a value ready) — a property declared
    // AFTER `init` would still be null (JVM field default) at that point and NPE.

    /** Reuses [ChatAssistState] (defined for [ConversationViewModel]'s own per-conversation
     * panel): same Idle/Loading/Done/Failed shape, just answering from server-gathered context
     * across several pending rooms instead of one open conversation's uploaded messages — no
     * reason for a second, parallel state type. */
    private val _inboxAsk = MutableStateFlow<ChatAssistState>(ChatAssistState.Idle)
    val inboxAsk: StateFlow<ChatAssistState> = _inboxAsk.asStateFlow()

    /** Guards [_inboxAsk] the same way [ConversationViewModel.chatAssistJob] guards its own
     * state — a second question asked while the first is still in flight cancels it, it does
     * NOT stack. Deliberately NOT cancelled when [InboxAssistSheet] is dismissed (see that
     * composable's own doc): the sheet can be reopened from the SAME orb at any time, and a
     * swipe-to-dismiss must not silently throw away a ~57s answer in flight. */
    private var inboxAskJob: Job? = null

    init {
        // Fetched once at Lista's own startup, and again whenever the ERI/brain-assist profile
        // actually changes (a fresh "Collega ERI", a profile switch, or a token refresh bumping
        // `tokenRevision`) — `distinctUntilChanged` means a profile STATE emission that changes
        // neither never re-fetches (e.g. a `rooms` collection elsewhere touching nothing here).
        // Re-dismissing on a genuine profile change is deliberate: a card hidden because the OLD
        // profile was a secondary account must not stay hidden forever once a DIFFERENT (possibly
        // primary) profile gets linked.
        viewModelScope.launch {
            app.profiles.state.map { it.activeId to it.tokenRevision }.distinctUntilChanged().collect {
                _pendingRepliesDismissed.value = false
                refreshPendingReplies()
                refreshBridgeStatus()
                // An inbox-ask answer (or one still in flight) was built from THIS profile's own
                // pending conversations — it must never survive onto a DIFFERENT profile's screen
                // (Carol's, say), even for one frame. Same reasoning as the re-dismiss right
                // above, just for `_inboxAsk` instead of `_pendingRepliesDismissed`.
                resetInboxAsk()
            }
        }
    }

    /** `GET /v1/messaging/pending-replies` — a no-op while already [PendingRepliesUi.Loading]
     * (debounce, same pattern every other in-flight guard in this app family uses), and skipped
     * entirely with no network call at all when no ERI profile is linked (ERI linking is optional
     * in this app, SPEC §0 — a guaranteed `no_profile` round trip would be pure waste). See
     * [PendingRepliesUi]'s own doc for how every HTTP outcome maps to a UI state. */
    fun refreshPendingReplies() {
        if (_pendingReplies.value is PendingRepliesUi.Loading) return
        if (app.profiles.state.value.active == null) {
            _pendingReplies.value = PendingRepliesUi.Hidden
            return
        }
        _pendingReplies.value = PendingRepliesUi.Loading
        viewModelScope.launch {
            _pendingReplies.value = try {
                PendingRepliesUi.Loaded(app.repository.api().pendingReplies())
            } catch (e: BrainApiException) {
                when {
                    e.status == 503 -> PendingRepliesUi.Unavailable
                    // `scope.primary_only` (secondary profile), `no_profile`/`no_token` (ERI not
                    // linked after all, or a stale link), a plain network failure, or anything
                    // else unexpected — all fail quiet, per the task's own hard requirement.
                    else -> PendingRepliesUi.Hidden
                }
            } catch (e: Exception) {
                PendingRepliesUi.Hidden
            }
        }
    }

    /** `GET /v1/messaging/bridge-status`, called at start (with the profile) and on every resume:
     * the whole point is that an expired link is noticed the next time the owner opens the app,
     * not weeks later. An in-flight call is never stacked; the server caches for ~45 s. */
    fun refreshBridgeStatus(force: Boolean = false) {
        if (app.profiles.state.value.active == null) {
            _bridgeStatus.value = null
            _bridges.value = emptyList()
            return
        }
        if (bridgeJob?.isActive == true) { if (!force) return else bridgeJob?.cancel() }
        bridgeJob = viewModelScope.launch {
            launch {
                _bridges.value = try {
                    app.repository.api().messagingBridges()
                } catch (e: CancellationException) {
                    throw e
                } catch (e: BrainApiException) {
                    if (e.isNetwork) _bridges.value else emptyList()
                } catch (e: Exception) {
                    _bridges.value
                }
            }
            _bridgeStatus.value = try {
                app.repository.api().messagingBridgeStatus()
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                // A network blip keeps what was known; any other answer (403 on a secondary
                // profile, 503, a stale link) means "nothing trustworthy": no banner.
                if (e.isNetwork) _bridgeStatus.value else null
            } catch (e: Exception) {
                _bridgeStatus.value
            }
        }
    }

    /** "Hide for now" (session-only, see [pendingRepliesDismissed]'s own doc) — the explicit
     * design requirement that this card must always be dismissible. */
    fun dismissPendingReplies() {
        _pendingRepliesDismissed.value = true
    }

    // ── inbox-wide "Chiedi a ERI" (header orb panel, `InboxAssistSheet`) ─────
    // `_inboxAsk`/`inboxAskJob` are declared above, before `init` — see the comment there.

    /** `POST /v1/messaging/inbox-ask` — the inbox-wide "Chiedi a ERI": [question] is the
     * free-form text typed in the panel, same 1-2000 char clip as [ConversationViewModel.askEri]
     * applies to its own per-conversation question. A no-op on a blank question (nothing to
     * send). 403 `scope.primary_only` on a secondary profile surfaces as [ChatAssistState.Failed]
     * here — visibly, unlike [refreshPendingReplies]'s own fail-quiet card: this action is one
     * the owner explicitly took by tapping "Chiedi", not a background nag. */
    fun askInboxEri(question: String) {
        val q = question.trim()
        if (q.isBlank()) return
        inboxAskJob?.cancel()
        _inboxAsk.value = ChatAssistState.Loading
        inboxAskJob = viewModelScope.launch {
            _inboxAsk.value = try {
                ChatAssistState.Done(app.repository.api().inboxAsk(q.take(2_000)))
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                ChatAssistState.Failed(e.code)
            } catch (e: Exception) {
                ChatAssistState.Failed("error")
            }
        }
    }

    /** Cancels whatever inbox-ask question is in flight and resets the panel back to
     * [ChatAssistState.Idle] — called whenever the active ERI profile changes (the [init]
     * profile-state collector above, same place [_pendingReplies] itself resets) and on
     * [disconnectEri]: an answer built from one profile's own pending conversations must never
     * survive onto a DIFFERENT profile's screen, even for one frame. Deliberately NOT called
     * from [InboxAssistSheet]'s own `onDismiss` — see [inboxAskJob]'s own doc. */
    fun resetInboxAsk() {
        inboxAskJob?.cancel()
        inboxAskJob = null
        _inboxAsk.value = ChatAssistState.Idle
    }

    fun signIn(homeserverUrl: String, username: String, password: String) {
        if (_login.value.loading) return
        _login.value = LoginUi(loading = true)
        viewModelScope.launch {
            try {
                kotlinx.coroutines.withTimeout(LOGIN_TIMEOUT_MS) { app.engine.login(homeserverUrl, username, password) }
                app.engine.start()
                // Real push notifications (SPEC): a no-op without a UnifiedPush distributor
                // already saved on this phone — see MessaggiPushManager's doc.
                MessaggiPushManager.registerAll(app.appContext)
                _login.value = LoginUi()
            } catch (e: kotlinx.coroutines.TimeoutCancellationException) {
                _login.value = LoginUi(timedOut = true)
            } catch (e: MatrixApiException) {
                _login.value = LoginUi(error = e.message)
            } catch (e: Exception) {
                _login.value = LoginUi(error = e.message)
            }
        }
    }

    fun signOut() {
        viewModelScope.launch {
            // Tells the homeserver first (still has a valid token), then logs out — see
            // MessaggiPushManager.forget's own doc on why the order matters.
            MessaggiPushManager.forget(app.appContext)
            app.engine.logout()
            // Transcripts/summaries of this account's voice notes go with the rest of its cached content.
            runCatching { io.github.enricof64.eri.messaggi.data.MessageAiStore(app.appContext).clear() }
        }
    }

    /** Roadmap item 4 ("Collega ERI" row in [SettingsScreen]): unlinks the ERI/brain-assist
     * profile — SEPARATE from [signOut] above, which only ever touches the Matrix session.
     * `app-phone`'s own Impostazioni has no equivalent row at all (connect-only); added here
     * because the task explicitly asks for a disconnect action and it is one call into
     * [io.github.enricof64.eri.shared.profile.ProfileStore.remove], already exercised by every
     * other app's "cambia profilo"/"rimuovi profilo" flow — not a new mechanism. */
    fun disconnectEri() {
        val id = app.profiles.state.value.active?.id ?: return
        // The pending-replies card is primary-profile-only AI data (roadmap item 7) — clear it
        // immediately rather than let it linger until the [init] profile-state collector's own
        // `distinctUntilChanged` catches up (it will, on the next emission, but there is no reason
        // to show stale data for even one frame). `resetInboxAsk()` for the identical reason.
        _pendingReplies.value = PendingRepliesUi.Hidden
        _bridgeStatus.value = null
        _bridges.value = emptyList()
        resetInboxAsk()
        viewModelScope.launch { app.accounts.logout(id) }
    }

    /** Clears the one-shot router target once `MessaggiApp`'s routing effect has acted on it
     * (opened a room, or opened the composer pre-filled) — see [LaunchTarget]'s doc. */
    fun clearPendingLaunch() {
        app.pendingLaunch.value = null
    }

    fun resumeSync() = app.engine.start()
    fun pauseSync() = app.engine.stop()

    /** P3 feedback point 2: long-press a chat row to pin/unpin it. */
    fun togglePin(room: ChatRoom) {
        if (isLocalRoomId(room.roomId)) return // phone-only conversation: no Matrix room behind it
        viewModelScope.launch { app.engine.setPinned(room.roomId, !room.pinned) }
    }

    /** Swipe-actions "Archivia"/"Dearchivia" (feature request: "metterla in archivio"). */
    fun toggleArchive(room: ChatRoom) {
        if (isLocalRoomId(room.roomId)) return
        viewModelScope.launch { app.engine.setArchived(room.roomId, !room.archived) }
    }

    /** Swipe-actions "Silenzia" (feature request: "per sempre, o per tipo 8 ore, 1 giorno, 1
     * settimana") — see [MatrixSyncEngine.setMuted]'s own doc. */
    fun muteRoom(room: ChatRoom, duration: MuteDuration) {
        if (isLocalRoomId(room.roomId)) return
        viewModelScope.launch { app.engine.setMuted(room.roomId, duration) }
    }

    /** Swipe-actions "Silenzia" toggle's off state — lifts whichever mute (forever or still-timed)
     * is currently active. */
    fun unmuteRoom(room: ChatRoom) {
        if (isLocalRoomId(room.roomId)) return
        viewModelScope.launch { app.engine.setMuted(room.roomId, null) }
    }

    /** Swipe-RIGHT action (feature request: "come su whatsapp... rimettere la chat come da
     * leggere") — forces [ChatRoom.manuallyMarkedUnread] on via the `m.marked_unread` account-data
     * event. The row's own toggle also calls this with `false` ("Segna come letto") when the room
     * is already showing unread — see [MessaggiViewModel.markRead]'s own doc on why that path
     * reuses the real mark-as-read flow instead of this one directly. */
    fun markRoomUnread(room: ChatRoom) {
        if (isLocalRoomId(room.roomId)) return
        viewModelScope.launch { app.engine.setManuallyUnread(room.roomId, true) }
    }

    /** The "Segna come letto" half of the same swipe-right toggle, for a room ALREADY showing
     * unread (really, manually, or both) — reuses [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.markRead]
     * (the exact same "I've opened this and read it" flow [ConversationViewModel] fires on open:
     * a real read receipt AND clearing `m.marked_unread`), rather than a second, narrower local
     * flip here that would only ever touch the manual flag and leave a genuinely unread chat's
     * real count untouched. */
    fun markRead(room: ChatRoom) {
        if (!isLocalRoomId(room.roomId)) app.engine.markRead(room.roomId)
        // The phone's own SMS: read state is kept by this app only (the provider's `read` flag is
        // Google Messages', and this app is not the default SMS app, so it never writes it).
        room.smsKey?.let { key ->
            val latest = app.localSms.state.value.messages.filter { it.key == key }.maxOfOrNull { it.timestampMillis } ?: return
            app.localSmsRead.markRead(key, latest)
        }
    }

    /** Swipe-actions "Sposta in Canali"/"Togli da Canali" manual override — purely local, see
     * [channelOverrides]'s own doc; `null` clears back to the automatic power-level detection. */
    fun setChannelOverride(room: ChatRoom, override: Boolean?) {
        app.roomPrefs.setForceChannelFor(room.roomId, override)
        _channelOverrides.update { current -> if (override == null) current - room.roomId else current + (room.roomId to override) }
    }
}

/** Hides the WhatsApp Status rooms unless «Show WhatsApp statuses» is on. */
internal fun visibleRooms(rooms: List<ChatRoom>, showStatus: Boolean): List<ChatRoom> =
    if (showStatus) rooms else rooms.filterNot { it.statusBroadcast }
