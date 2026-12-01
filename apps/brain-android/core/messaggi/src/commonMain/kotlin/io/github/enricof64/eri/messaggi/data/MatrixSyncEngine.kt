// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MessagingAccount
import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.ReplyTarget
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.domain.muteExpiryAtMillis
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

sealed interface SignInState {
    data object SignedOut : SignInState
    data object SignedIn : SignInState
    /** The stored token stopped working (`M_UNKNOWN_TOKEN`): back to the login screen, no crash. */
    data object Expired : SignInState
}

/** How [MatrixSyncEngine.startChat] ended — see that function's doc for how [Opened] is found. */
sealed interface StartChatResult {
    /** The bridge bot's reply named a room (new or pre-existing) — ready to open. */
    data class Opened(val roomId: String) : StartChatResult
    /** The bot replied, but with no room link in it — almost always a real error
     * ("Failed to resolve identifier: ..."), shown to the owner as-is. */
    data class Message(val text: String) : StartChatResult
    /** No reply from the bot within the poll window; the sync loop will still pick one up
     * whenever it arrives, the new chat just will not be auto-opened for this attempt. */
    data object Timeout : StartChatResult
}

/**
 * Owns the Matrix session and the continuous `/sync` long-poll loop that
 * keeps [rooms] and [messages] current while the app is in the foreground
 * (SPEC for this phase: no background sync — see [start]/[stop]). A real
 * push notification for a message that arrives while the app is backgrounded
 * is a separate path, registered on the homeserver itself
 * (`push/MessaggiPushManager.kt`) and answered with two targeted REST calls,
 * never this loop — see that module's doc.
 */
class MatrixSyncEngine(
    private val api: MatrixApi,
    private val session: MatrixSession,
    private val scope: CoroutineScope,
    /** Looks up an Android contact's name for a phone-shaped string — passed straight through to
     * every [RoomAccumulator] this engine creates. `{ null }` (no contact resolution) by default
     * so tests/other callers don't need an Android context; `MessaggiContainer` wires in the real
     * one (`AndroidContactNameResolver`). */
    private val resolveContact: (String) -> String? = { null },
    /** The on-device cache (`MessaggiLocalStore`/`MessaggiDatabase`) — `null` by default so this
     * class, like [resolveContact], needs no Android context in a plain unit test; `MessaggiContainer`
     * wires in the real one. `null` degrades gracefully to the pre-persistence behaviour (always a
     * full sync on a cold accumulator, nothing written to disk), never a crash. */
    private val localStore: MessaggiLocalStore? = null,
    /** Device-local per-room metadata (the "Canali" manual override, a timed mute's own expiry —
     * see [RoomLocalPrefs]'s own doc). Same `null`-by-default reasoning as [localStore]/
     * [resolveContact]: no Android context needed in a plain unit test; `MessaggiContainer` wires
     * in the real one. `null` degrades [setMuted]'s timed options to the push-rule alone, with no
     * local expiry remembered — effectively "per sempre" until manually unmuted — never a crash. */
    private val roomPrefs: RoomLocalPrefs? = null,
) {
    private var loop: Job? = null

    // `accumulator` is written from the ViewModel's scope (login/logout, normally
    // Dispatchers.Main) and read+mutated both from there (loadOlder/markRead) and from the sync
    // loop's own coroutine (`scope`, Dispatchers.Default) — @kotlin.concurrent.Volatile for cross-thread visibility
    // of the reference itself, and every *compound* read-then-mutate on the accumulator's
    // contents goes through [accLock] below. Network calls (api.sync/olderMessages/...) are
    // always made outside the lock.
    @kotlin.concurrent.Volatile private var accumulator: RoomAccumulator? = null
    private val accLock = PlatformLock()

    /** The last `/sync` `next_batch` this engine knows about — the in-memory mirror of what
     * [localStore] has on disk (see [persist]), seeded from the cache on a cold accumulator (see
     * [buildAccumulator]) and otherwise kept purely in RAM across `start`/`stop` cycles within the
     * same process (replacing the old `MatrixSession.since()`/`saveSince()` prefs pair — see that
     * class's doc for why living there, written separately from the room state it resumes, was
     * the wrong place). `null` only ever means "no cache, no sync has completed yet" — a true cold
     * start with nothing to resume from. */
    @kotlin.concurrent.Volatile private var currentSince: String? = null

    /** Serializes every "drain [accumulator]'s dirty rooms, then write them to [localStore]"
     * sequence — the sync loop's own tick, [loadOlder], [markRead], [setPinned] — so persisted
     * writes commit in the same order their underlying drains happened. Without this, a slow
     * [loadOlder] page fetched before a newer sync tick could still drain/write AFTER it, clobbering
     * that tick's fresher room state with an older one on disk (see the module's own design notes
     * on this point). */
    private val persistMutex = Mutex()

    private val _signIn = MutableStateFlow<SignInState>(if (session.current() != null) SignInState.SignedIn else SignInState.SignedOut)
    val signIn: StateFlow<SignInState> = _signIn.asStateFlow()

    private val _rooms = MutableStateFlow<List<ChatRoom>>(emptyList())
    val rooms: StateFlow<List<ChatRoom>> = _rooms.asStateFlow()

    private val _categories = MutableStateFlow<List<ChatCategory>>(emptyList())
    val categories: StateFlow<List<ChatCategory>> = _categories.asStateFlow()

    /** One entry per bridge login the "new chat" flow can offer (see [RoomAccumulator.accounts]):
     * naturally empty for a bridge the homeserver hasn't synced a space for yet (e.g. gmessages
     * mid-pairing) — no special-casing needed here, the account just isn't offered. */
    private val _accounts = MutableStateFlow<List<MessagingAccount>>(emptyList())
    val accounts: StateFlow<List<MessagingAccount>> = _accounts.asStateFlow()

    private val _messages = MutableStateFlow<Map<String, List<ChatMessage>>>(emptyMap())
    val messages: StateFlow<Map<String, List<ChatMessage>>> = _messages.asStateFlow()

    private val _syncError = MutableStateFlow<String?>(null)
    val syncError: StateFlow<String?> = _syncError.asStateFlow()

    private val _typingRooms = MutableStateFlow<Set<String>>(emptySet())
    /** Rooms where the other party is typing (`m.typing`, only when the bridge forwards it), SPEC §684. */
    val typingRooms: StateFlow<Set<String>> = _typingRooms.asStateFlow()

    /** False until the first `/sync` reply of this sign-in has landed — lets the chat list tell
     * "still syncing" apart from "genuinely no chats" instead of flashing the empty state first. */
    private val _hasSyncedOnce = MutableStateFlow(false)
    val hasSyncedOnce: StateFlow<Boolean> = _hasSyncedOnce.asStateFlow()

    suspend fun login(homeserverUrl: String, username: String, password: String) {
        val login = api.login(homeserverUrl, username, password)
        session.save(homeserverUrl, login)
        val acc = buildAccumulator(login.userId)
        accumulator = acc
        _signIn.value = SignInState.SignedIn
        // A cache for THIS SAME account (e.g. re-logging in after an Expired token, see
        // `session.current()`'s doc) shows its content immediately, same as a cold app start — see
        // `buildAccumulator`'s doc. A genuinely fresh login (no cache yet, or a different account —
        // `MessaggiLocalStore.load` already wiped a mismatched one) starts empty, exactly as before.
        publish(acc)
        _hasSyncedOnce.value = currentSince != null
    }

    suspend fun logout() {
        stop()
        val account = session.current()
        val token = session.accessToken()
        if (account != null && token != null) runCatching { api.logout(account.homeserverUrl, token) }
        session.clear()
        // A signed-out device must not keep another session's cached message content around —
        // see MessaggiDatabase.clear's doc. Same for the per-room local-only facts in [roomPrefs]
        // (a stale "Canali" override or mute-expiry timestamp surviving into someone else's
        // session on a shared device).
        withContext(ioDispatcher) { localStore?.clear() }
        roomPrefs?.clear()
        accumulator = null
        currentSince = null
        _rooms.value = emptyList()
        _categories.value = emptyList()
        _accounts.value = emptyList()
        _messages.value = emptyMap()
        _hasSyncedOnce.value = false
        _signIn.value = SignInState.SignedOut
    }

    /** Builds a fresh [RoomAccumulator] for [userId], restored from [localStore] when there is a
     * matching cache (point 1 of the persistence round: the chat list shows cached content
     * immediately, no empty "Sincronizzazione…" screen, before a single network call is made —
     * see `ChatListScreen`'s `!hasSyncedOnce -> SyncingState()`) and seeds [currentSince] from it
     * so the next `/sync` is incremental, not a full resync of every room. No cache (brand-new
     * install, or a different account — see `MessaggiLocalStore.load`'s doc) leaves [currentSince]
     * `null`: the next `/sync` is a full one, exactly today's behaviour, and populates the cache
     * as it goes (point 4: migration from a version with no cache needs nothing special). */
    private suspend fun buildAccumulator(userId: String): RoomAccumulator {
        val acc = RoomAccumulator(userId, resolveContact)
        val cached = localStore?.let { store -> withContext(ioDispatcher) { store.load(userId) } }
        if (cached != null) {
            acc.restore(cached.rooms)
            currentSince = cached.nextBatch
        } else {
            currentSince = null
        }
        return acc
    }

    /** Pushes every derived flow from [acc]'s CURRENT state — used both right after
     * [buildAccumulator] (cached content, before any network call) and after every live `/sync`
     * batch. Takes [accLock] itself: unlike the sync loop's own call site, [buildAccumulator]'s
     * caller has not already taken it (there is no concurrent writer yet for a `acc` nobody else
     * has a reference to), but locking unconditionally here is simpler than two call shapes. */
    private fun publish(acc: RoomAccumulator) {
        val rooms = accLock.withLock { acc.rooms() }
        _rooms.value = rooms
        _categories.value = acc.categories()
        _accounts.value = acc.accounts()
        _messages.value = rooms.associate { it.roomId to acc.messagesFor(it.roomId) }
    }

    /** Drains [acc]'s dirty rooms and writes them to [localStore] together with [nextBatch] — see
     * [persistMutex]'s doc for why this whole sequence, not just the disk write, is serialized.
     * A no-op without [localStore] (tests, or any future caller that never wired one in). */
    private suspend fun persist(acc: RoomAccumulator, nextBatch: String) {
        val store = localStore ?: return
        val account = session.current() ?: return
        persistMutex.withLock {
            val dirty = accLock.withLock { acc.drainDirty() }
            withContext(ioDispatcher) { store.writeBatch(account.userId, nextBatch, dirty) }
        }
    }

    /** Called from `onStart`: resumes (or starts) the long-poll loop. A no-op if already running. */
    fun start() {
        if (loop?.isActive == true) return
        val account = session.current() ?: return
        // `accumulator` is in-memory only; a process restart loses it. Whenever that happened
        // (`isFreshAccumulator`), [buildAccumulator] is what tries to resume from [localStore]
        // instead of forcing a full resync — see its own doc. Resuming `start()` within the SAME
        // process (app backgrounded then foregrounded) skips straight to the loop: `accumulator`
        // and [currentSince] are both already right where the last iteration left them.
        val isFreshAccumulator = accumulator == null
        loop = scope.launch {
            val acc = if (isFreshAccumulator) {
                buildAccumulator(account.userId).also {
                    accumulator = it
                    publish(it)
                    _hasSyncedOnce.value = currentSince != null
                }
            } else {
                accumulator!!
            }
            while (true) {
                val token = session.accessToken() ?: break
                try {
                    val sync = api.sync(account.homeserverUrl, token, currentSince, timeoutMs = 25_000)
                    accLock.withLock {
                        acc.applySync(sync)
                        val rooms = acc.rooms()
                        _rooms.value = rooms
                        _categories.value = acc.categories()
                        _accounts.value = acc.accounts()
                        _messages.value = rooms.associate { it.roomId to acc.messagesFor(it.roomId) }
                        _typingRooms.value = acc.typingRoomIds()
                    }
                    currentSince = sync.nextBatch
                    // Written before the next `/sync` call, never just fired-and-forgotten: a
                    // crash or kill right after this line loses nothing already received (point 3
                    // of the persistence round).
                    persist(acc, sync.nextBatch)
                    _syncError.value = null
                    _hasSyncedOnce.value = true
                    // Timed mute expiry (8h/1d/1w — feature request, see MuteDuration's own doc):
                    // checked on every live sync tick, i.e. only while the app is in the
                    // foreground (class doc: "no background sync" is this engine's own stated
                    // design, not new for this feature) — an honest, stated simplification: a
                    // mute set for 8h while the app then stays killed/backgrounded for days keeps
                    // silencing push notifications past that window until it is next opened, see
                    // [checkExpiredMutes]'s own doc.
                    checkExpiredMutes()
                } catch (e: CancellationException) {
                    // Normal lifecycle teardown (app backgrounded, scope torn down by onStop/a
                    // config change) — not a sync problem, so it must never reach _syncError.
                    // Rethrowing lets the coroutine actually finish cancelling; `start()` will
                    // launch a fresh loop next time it is called (see the `loop?.isActive` guard).
                    throw e
                } catch (e: MatrixApiException) {
                    if (e.errcode == "M_UNKNOWN_TOKEN" || e.status == 401) {
                        session.clear()
                        _signIn.value = SignInState.Expired
                        break
                    }
                    _syncError.value = e.message
                    delay(5_000)
                } catch (e: Exception) {
                    _syncError.value = e.message
                    delay(5_000)
                }
            }
        }
    }

    fun stop() {
        loop?.cancel()
        loop = null
    }

    /** «Riprova» on the sync-error banner (SPEC §684): drops the 5 s wait and polls again now. */
    fun retryNow() {
        stop()
        start()
    }

    /** [mentions] empty keeps today's EXACT plain-text behaviour ([MatrixApi.sendText], the
     * generic `SendMessageRequest(body)` path) — never changes the payload shape for an ordinary
     * message. One or more "@" mentions (feature request — see [RoomAccumulator.membersFor]'s
     * own doc on where the composer gets them from) switches to [MatrixApi.sendContent] with
     * [mentionMessageContent]'s own `m.mentions` + matrix.to pill content instead; the literal
     * text matched for each pill is `"@${it.displayName}"` — exactly what the composer inserted
     * into [body] for that selection (see [io.github.enricof64.eri.messaggi.ui.ConversationScreen]'s
     * own doc), which is also exactly the invariant [RoomMention]'s own doc states
     * [io.github.enricof64.eri.messaggi.domain.ChatMessage.mentions] relies on later for
     * highlighting this very message once it echoes back through `/sync`. */
    suspend fun send(roomId: String, body: String, mentions: List<RoomMention> = emptyList(), replyTo: ReplyTarget? = null) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        if (replyTo != null) {
            // A real Matrix reply: see [withReplyTo]'s doc (no body fallback, on purpose).
            val base = mentionMessageContent(body, mentions.map { it.userId to "@${it.displayName}" })
            api.sendContent(account.homeserverUrl, token, roomId, withReplyTo(base, replyTo))
        } else if (mentions.isEmpty()) {
            api.sendText(account.homeserverUrl, token, roomId, body)
        } else {
            val content = mentionMessageContent(body, mentions.map { it.userId to "@${it.displayName}" })
            api.sendContent(account.homeserverUrl, token, roomId, content)
        }
        // The sync loop's own long-poll will pick the echo up (own messages are not
        // optimistically inserted: it keeps the single source of truth in one place).
    }

    /** Current joined members of [roomId] eligible for the composer's "@" mention autocomplete
     * (see [RoomAccumulator.membersFor]'s own doc) — a synchronous read under [accLock], same
     * shape as [markRead]/other plain reads, no network call: the member list is already in the
     * live accumulator from `/sync` (lazy-loaded). Empty for a room this engine has not built an
     * accumulator for yet (not signed in, or nothing synced). */
    fun membersFor(roomId: String): List<RoomMention> {
        val acc = accumulator ?: return emptyList()
        return accLock.withLock { acc.membersFor(roomId) }
    }

    /** Best-effort phone candidate for one member of [roomId] (feature request: "Partecipanti"
     * screen — tap a group member to open their contact card, the same mechanism a 1:1's title
     * tap already uses via [io.github.enricof64.eri.messaggi.domain.ChatRoom.contactPhoneCandidate])
     * — see [RoomAccumulator.memberPhoneCandidate]'s own doc. Same synchronous-read shape as
     * [membersFor] right above it, no network call. `null` for a room this engine has not built
     * an accumulator for yet, same as that call. */
    fun memberPhoneCandidate(roomId: String, userId: String): String? {
        val acc = accumulator ?: return null
        return accLock.withLock { acc.memberPhoneCandidate(roomId, userId) }
    }

    @kotlin.concurrent.Volatile private var cachedMaxUploadSize: Long? = null

    /** Synapse's `m.upload.size` (see [MatrixApi.mediaConfig]'s doc), fetched once and cached for
     * the life of this engine — called before reading a picked file's bytes into memory, so a
     * file that is obviously too large is rejected without ever touching it. Falls back to the
     * value verified live on this homeserver (50 MiB) if the config call itself fails (e.g. the
     * network blip that would make the actual upload fail anyway a moment later) — a cap that is
     * occasionally slightly wrong beats blocking every send on a working connection. */
    suspend fun maxUploadSizeBytes(): Long {
        cachedMaxUploadSize?.let { return it }
        val account = session.current() ?: return DEFAULT_MAX_UPLOAD_SIZE
        val token = session.accessToken() ?: return DEFAULT_MAX_UPLOAD_SIZE
        return runCatching { api.mediaConfig(account.homeserverUrl, token) }
            .getOrDefault(DEFAULT_MAX_UPLOAD_SIZE)
            .also { cachedMaxUploadSize = it }
    }

    private suspend fun uploadAndSend(
        roomId: String, bytes: ByteArray, filename: String, mimeType: String, msgtype: String,
        widthPx: Int? = null, heightPx: Int? = null, durationMillis: Long? = null, isVoice: Boolean = false,
        replyTo: ReplyTarget? = null, isGif: Boolean = false,
    ) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val mxcUrl = api.uploadMedia(account.homeserverUrl, token, bytes, filename, mimeType)
        val content = mediaMessageContent(msgtype, mxcUrl, filename, mimeType, bytes.size.toLong(), widthPx, heightPx, durationMillis, isVoice, isGif)
        api.sendContent(account.homeserverUrl, token, roomId, withReplyTo(content, replyTo))
    }

    /** Uploads then sends an `m.image` (P1 point 4: send photo from the gallery). [bytes] is
     * already read fully into memory and already checked against [maxUploadSizeBytes] by the
     * caller ([io.github.enricof64.eri.messaggi.ui.ConversationViewModel]) — this is purely the
     * upload+send step, same division of labour as [send]. */
    suspend fun sendImage(roomId: String, bytes: ByteArray, filename: String, mimeType: String, widthPx: Int?, heightPx: Int?, replyTo: ReplyTarget? = null) =
        uploadAndSend(roomId, bytes, filename, mimeType, "m.image", widthPx = widthPx, heightPx = heightPx, replyTo = replyTo)

    /** Uploads then sends an `m.video` (P1 point 4). Verified live, 2026-11-09: neither bridge's
     * own capabilities declare a `thumbnail_url`/auto-thumbnail step for an outgoing video (nor
     * does Synapse thumbnail a video itself) — the receiving side of this app already renders
     * every video bubble as a static placeholder+play icon for exactly that reason (see
     * [io.github.enricof64.eri.messaggi.ui.VideoBubble]), so no separate thumbnail upload is
     * attempted here either. */
    suspend fun sendVideo(roomId: String, bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, widthPx: Int?, heightPx: Int?, replyTo: ReplyTarget? = null, isGif: Boolean = false) =
        uploadAndSend(roomId, bytes, filename, mimeType, "m.video", widthPx = widthPx, heightPx = heightPx, durationMillis = durationMillis, replyTo = replyTo, isGif = isGif)

    /** Uploads then sends an `m.audio` (P1 points 2/5: a picked audio file, or a just-recorded
     * voice note). [isVoice] adds `org.matrix.msc3245.voice` — marks a recorded note rather than
     * a plain audio attachment. Verified live in each bridge's own advertised
     * `com.beeper.room_features` (2026-11-09): mautrix-whatsapp only fully supports that voice
     * capability (level 2) for `audio/ogg; codecs=opus` — plain `audio/ogg` with no codec
     * annotation is level 0 there — while mautrix-gmessages (SMS/RCS) accepts ogg for voice too,
     * but only at level 1 (partial); its own preferred mimetype is `audio/mp4`. Recording a
     * single universal container/codec (ogg/opus) rather than branching per bridge was the
     * chosen trade-off — see [io.github.enricof64.eri.messaggi.ui.VoiceRecorder]'s doc. */
    suspend fun sendAudio(roomId: String, bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, isVoice: Boolean, replyTo: ReplyTarget? = null) =
        uploadAndSend(roomId, bytes, filename, mimeType, "m.audio", durationMillis = durationMillis, isVoice = isVoice, replyTo = replyTo)

    /** Uploads then sends an `m.file` (restyle stage 3, Part B: generic file/PDF attachment — the
     * same "WhatsApp-like" send the owner asked for). [mediaMessageContent] already builds this
     * generically (it is not hardcoded to image/video/audio), so this is the same one-liner as
     * [sendImage]/[sendVideo]/[sendAudio]; the receiving side already parses `m.file` too (see
     * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.addOrEditMessage], which reads
     * `msgtype`/`url`/`info` generically for every message, not just the three kinds this module
     * used to render). The caller ([io.github.enricof64.eri.messaggi.ui.ConversationScreen]) only
     * offers this on a WhatsApp room (see [io.github.enricof64.eri.messaggi.ui.ConversationScreen]'s
     * own `fileSupported` doc) — mautrix-gmessages' own `com.beeper.room_features` was not
     * re-checked for `m.file` this round, so SMS/RCS stays gated the same honest way
     * [sendLocation] already is, rather than guessed open. */
    suspend fun sendFile(roomId: String, bytes: ByteArray, filename: String, mimeType: String, replyTo: ReplyTarget? = null) =
        uploadAndSend(roomId, bytes, filename, mimeType, "m.file", replyTo = replyTo)

    /** Sends an `m.location` (P1 point 6). mautrix-whatsapp fully supports this on the way out
     * (`location_message: 2` in its own advertised capabilities, verified live 2026-11-09);
     * mautrix-gmessages (SMS/RCS) advertises NO `location_message` capability at all, for either
     * SMS or RCS. This call still succeeds either way — Synapse itself accepts any well-formed
     * `m.location` event regardless of what the bridge on the other end does with it — but on an
     * SMS/RCS room there is simply no bridge-side delivery: the event sits in the Matrix room
     * with nothing ever sent to the other party, which looks from their side exactly like the
     * message vanished. The caller gates the location button on
     * [io.github.enricof64.eri.messaggi.domain.RoomSource.WHATSAPP] for exactly this reason; this
     * method itself does not refuse an SMS/RCS room, so a future bridge version that adds the
     * capability needs no change here. [latitude]/[longitude] must already be formatted with
     * [java.util.Locale.ROOT] by the caller (see [locationMessageContent]'s doc). */
    suspend fun sendLocation(roomId: String, latitude: String, longitude: String, replyTo: ReplyTarget? = null) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        api.sendContent(account.homeserverUrl, token, roomId, withReplyTo(locationMessageContent(latitude, longitude), replyTo))
    }

    /** Edits an already-sent message (P3 feedback point 4). The caller (see
     * `ConversationViewModel`/`ConversationScreen`) is responsible for only ever offering this on
     * a message that is truly the owner's own (`sender == account.userId`, never the display-only
     * [io.github.enricof64.eri.messaggi.domain.ChatMessage.mine]), on a WhatsApp room, and inside
     * the bridge's own edit window — this just sends the event, same division of labour as
     * [send]; the edited echo arrives through the normal sync loop like any other event. */
    suspend fun edit(roomId: String, eventId: String, newBody: String) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        api.editText(account.homeserverUrl, token, roomId, eventId, newBody)
    }

    /**
     * Uploads a sticker image and sends it: as an `m.sticker` event when [asStickerEvent] (WhatsApp chats, whose
     * bridge turns it into a WhatsApp sticker), otherwise as a plain `m.image` (SMS/RCS has no stickers; the
     * picture is simply sent).
     */
    suspend fun sendSticker(roomId: String, bytes: ByteArray, filename: String, body: String, mimeType: String, sizePx: Int, asStickerEvent: Boolean) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val mxcUrl = api.uploadMedia(account.homeserverUrl, token, bytes, filename, mimeType)
        if (asStickerEvent) {
            api.sendContent(account.homeserverUrl, token, roomId, stickerContent(mxcUrl, body, mimeType, bytes.size.toLong(), sizePx, sizePx), "m.sticker")
        } else {
            api.sendContent(account.homeserverUrl, token, roomId, mediaMessageContent("m.image", mxcUrl, filename, mimeType, bytes.size.toLong(), sizePx, sizePx))
        }
    }

    /** Sends ready-made message [content] (a forwarded attachment: same `mxc://`, nothing uploaded). */
    suspend fun sendForwardedContent(roomId: String, content: kotlinx.serialization.json.JsonObject, replyTo: ReplyTarget? = null) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        api.sendContent(account.homeserverUrl, token, roomId, withReplyTo(content, replyTo))
    }

    /** Deletes one of this account's own messages: a plain Matrix redaction. The bridge decides what
     * it means on the other side (WhatsApp: delete for everyone); the message leaves the timeline when
     * the redaction echoes back on `/sync`, exactly like a retracted reaction. */
    suspend fun redactMessage(roomId: String, eventId: String) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        api.redactEvent(account.homeserverUrl, token, roomId, eventId)
    }

    /** Toggles THIS account's own reaction with [key] on [targetEventId] in [roomId] (feature
     * request: `m.reaction` support). Reads [RoomAccumulator.myReactionEventId] first to decide
     * which of the two opposite Matrix operations a single tap means: redact the existing
     * reaction event if this account already holds [key] on this message, otherwise send a new
     * one — never both, and never a guess based on [MessageReaction.mine] alone (that aggregated
     * flag says WHETHER, not WHICH EVENT, and retracting a reaction means redacting the exact
     * event id the ORIGINAL `m.reaction` was sent as, see
     * [io.github.enricof64.eri.messaggi.domain.MessageReaction]'s own doc).
     *
     * Same "network call, then flip local state, then persist" shape [setPinned]/[setArchived]
     * right below already use, and for the same race reason their own doc gives: without the local
     * optimistic flip, a second tap landing before this very send/redact echoes back on `/sync`
     * would read a stale [RoomAccumulator] state and could fire a DUPLICATE send (Synapse's own
     * `M_DUPLICATE_ANNOTATION`) or a pointless second redact. Published through [_messages] (not
     * just [_rooms], which [setPinned] updates instead) because a reaction lives on one message
     * inside a room's timeline, not on the room's own summary fields. */
    suspend fun toggleReaction(roomId: String, targetEventId: String, key: String) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val acc = accumulator ?: return
        val existing = accLock.withLock { acc.myReactionEventId(roomId, targetEventId, key) }
        if (existing != null) {
            api.redactEvent(account.homeserverUrl, token, roomId, existing)
            accLock.withLock {
                acc.removeReactionLocally(roomId, targetEventId, key, account.userId)
                _messages.update { it + (roomId to acc.messagesFor(roomId)) }
            }
        } else {
            val response = api.sendReaction(account.homeserverUrl, token, roomId, targetEventId, key)
            accLock.withLock {
                acc.addReactionLocally(roomId, targetEventId, key, account.userId, response.eventId)
                _messages.update { it + (roomId to acc.messagesFor(roomId)) }
            }
        }
        currentSince?.let { persist(acc, it) }
    }

    /** Pins/unpins a chat (P3 feedback point 2) via the plain Matrix `m.favourite` room tag — then
     * flips [RoomAccumulator.setPinned] locally so the list re-sorts immediately, instead of
     * waiting for this same change to echo back as account data on the next `/sync`. */
    suspend fun setPinned(roomId: String, pinned: Boolean) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val acc = accumulator ?: return
        api.setFavouriteTag(account.homeserverUrl, token, account.userId, roomId, pinned)
        accLock.withLock {
            acc.setPinned(roomId, pinned)
            _rooms.value = acc.rooms()
        }
        currentSince?.let { persist(acc, it) }
    }

    /** Archives/unarchives a chat (feature request: "metterla in archivio") via the `u.eri.archived`
     * room tag — same shape as [setPinned] right above it, see [MatrixApi.setArchivedTag]'s doc. */
    suspend fun setArchived(roomId: String, archived: Boolean) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val acc = accumulator ?: return
        api.setArchivedTag(account.homeserverUrl, token, account.userId, roomId, archived)
        accLock.withLock {
            acc.setArchived(roomId, archived)
            _rooms.value = acc.rooms()
        }
        currentSince?.let { persist(acc, it) }
    }

    /** Swipe-RIGHT action (feature request: "come su whatsapp... rimettere la chat come da
     * leggere") via the stable `m.marked_unread` room account-data event — same shape as
     * [setPinned]/[setArchived] right above it: the network call first, then the local optimistic
     * flip ([RoomAccumulator.setManuallyUnread]) so the list's unread styling updates immediately
     * instead of waiting for this to echo back on the next `/sync`. See
     * [MatrixApi.setMarkedUnread]'s own doc for why this is the spec-correct mechanism (not a
     * locally-faked [RoomAccumulator] unread count, which [RoomAccumulator.applySync]'s real
     * `unread_notifications.notification_count` would just overwrite on the very next sync — the
     * same class of bug [markRead] below exists to fix, in reverse). */
    suspend fun setManuallyUnread(roomId: String, unread: Boolean) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val acc = accumulator ?: return
        api.setMarkedUnread(account.homeserverUrl, token, account.userId, roomId, unread)
        accLock.withLock {
            acc.setManuallyUnread(roomId, unread)
            _rooms.value = acc.rooms()
        }
        currentSince?.let { persist(acc, it) }
    }

    /** Mutes/unmutes a chat (feature request: "posso silenziare la chat... per sempre, o per tipo
     * 8 ore, 1 giorno, 1 settimana") via the Matrix push-rule override (see
     * [MatrixApi.setRoomMuteRule]'s doc). [duration] `null` unmutes outright (also clearing any
     * pending timed expiry); otherwise the rule is always set the same way, and — only for a
     * duration whose [MuteDuration.millis] is non-null (not [MuteDuration.FOREVER]) — a local
     * wake-up timestamp is ALSO remembered in [roomPrefs], consumed later by
     * [checkExpiredMutes]. */
    suspend fun setMuted(roomId: String, duration: MuteDuration?) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        val acc = accumulator ?: return
        val muted = duration != null
        api.setRoomMuteRule(account.homeserverUrl, token, roomId, muted)
        accLock.withLock {
            acc.setMutedLocally(roomId, muted)
            _rooms.value = acc.rooms()
        }
        currentSince?.let { persist(acc, it) }
        val expiryAt = duration?.let { muteExpiryAtMillis(it, kotlin.time.Clock.System.now().toEpochMilliseconds()) }
        roomPrefs?.setMuteExpiryAtFor(roomId, expiryAt)
    }

    /** Lifts every timed mute (8h/1d/1w) whose [RoomLocalPrefs] expiry has passed — see
     * [setMuted]'s own doc on what gets remembered there, and this class's own doc / [setMuted]'s
     * own call site in [start] for the honest "foreground-only" limitation: this only ever runs
     * on a live sync tick, so a mute that should have lifted while the app was killed/backgrounded
     * stays in effect (push notifications stay suppressed) until the app is next opened and
     * completes a sync. A no-op without [roomPrefs] (tests, or a caller that never wired one in)
     * or with nothing currently due. */
    private suspend fun checkExpiredMutes() {
        val prefs = roomPrefs ?: return
        val acc = accumulator ?: return
        val now = kotlin.time.Clock.System.now().toEpochMilliseconds()
        val mutedNow = accLock.withLock { acc.mutedRoomIds() }
        val due = prefs.allMuteExpiries().filterKeys { it in mutedNow }.filterValues { it <= now }
        for (roomId in due.keys) {
            setMuted(roomId, null)
        }
    }

    /** Sends a bridge bot command to start a new chat (P3 punch list point 2) — plain text in the
     * bridge's management room, exactly the syntax confirmed live against the real bot's own
     * `help` output: `start-chat [loginId] <identifier>`. [loginId] is omitted when the bridge
     * has a single login (optional in that case). [identifier] must already be in E.164 form
     * (the ViewModel is the one place allowed to normalize a typed number — see
     * `MessaggiViewModel.normalizedInternationalNumber`'s doc for why guessing a country code
     * here would be the wrong layer for that call).
     *
     * Then waits for the bridge bot's own reply in the management room and tries to open the
     * room it names. Verified live, 2026-11-09, with a real (and harmless: the owner's own second
     * number messaging his first, an already-existing chat) `start-chat`: the bot's reply reads
     * `"You already have a direct chat with ... at ... (https://matrix.to/#/!roomid:server)"` —
     * [ROOM_LINK_REGEX] below pulls the room id straight out of that `matrix.to` link. A brand
     * new chat was never exercised live (to avoid actually starting one with a real contact just
     * to see the wording), but mautrix's own command-reply helper is what both messages go
     * through, so the same link format is the reasonable bet; if a future bridge version replies
     * differently with no room link in it, this falls back to [StartChatResult.Message] showing
     * whatever the bot actually said, never silently swallowing an error. */
    suspend fun startChat(managementRoomId: String, loginId: String?, identifier: String): StartChatResult {
        val account = session.current() ?: return StartChatResult.Timeout
        val token = session.accessToken() ?: return StartChatResult.Timeout
        val acc = accumulator ?: return StartChatResult.Timeout
        val knownEventIds = accLock.withLock { acc.messagesFor(managementRoomId).mapTo(mutableSetOf()) { it.eventId } }
        val command = if (loginId != null) "start-chat $loginId $identifier" else "start-chat $identifier"
        api.sendText(account.homeserverUrl, token, managementRoomId, command)
        repeat(STARTCHAT_POLL_ATTEMPTS) {
            delay(STARTCHAT_POLL_INTERVAL_MS)
            val reply = accLock.withLock {
                acc.messagesFor(managementRoomId).lastOrNull { !it.mine && it.eventId !in knownEventIds }
            }
            if (reply != null) {
                val roomId = extractRoomId(reply.body)
                return if (roomId != null) StartChatResult.Opened(roomId) else StartChatResult.Message(reply.body)
            }
        }
        return StartChatResult.Timeout
    }

    /** Backfills older pages for an open conversation until it gains at least one message or runs
     * out of history. A single `/messages` page can be *entirely* state events (member changes,
     * etc.) with zero `m.room.message` in it — verified live on a group with thousands of real
     * messages, where that is exactly why a first attempt could look like "nothing more to load"
     * when there plainly was. `false` = genuinely nothing more to show / not signed in. */
    suspend fun loadOlder(roomId: String): Boolean {
        val account = session.current() ?: return false
        val token = session.accessToken() ?: return false
        val acc = accumulator ?: return false
        var gained = false
        repeat(MAX_BACKFILL_ATTEMPTS) {
            // Token and generation are read together, under the same lock, because the network
            // call right after releases that lock for as long as it takes — if a `limited` sync
            // resets this room while this page is in flight (verified to actually happen live:
            // gmessages re-pairing right now backfills up to 2000 messages per room while the owner
            // can simultaneously be reading an old conversation), the page this fetch is about to
            // bring back belongs to a message list that no longer exists. `expectedGeneration`
            // below is what lets `prependHistory` recognize and drop exactly that stale page,
            // instead of re-opening the gap the reset just closed.
            val (from, expectedGeneration) = accLock.withLock {
                (acc.backfillToken(roomId) ?: return gained) to acc.generationOf(roomId)
            }
            val before = accLock.withLock { acc.messagesFor(roomId).size }
            val page = api.olderMessages(account.homeserverUrl, token, roomId, from, limit = BACKFILL_PAGE_SIZE)
            if (page.chunk.isEmpty()) {
                accLock.withLock { acc.prependHistory(roomId, emptyList(), nextToken = null, expectedGeneration) }
                currentSince?.let { persist(acc, it) }
                return gained
            }
            // `dir=b` returns the chunk newest-first; replay oldest-first so an edit/redaction in
            // the page is applied after the message it targets already exists (see
            // RoomAccumulator.prependHistory's doc).
            val after = accLock.withLock {
                acc.prependHistory(roomId, page.chunk.asReversed(), page.end, expectedGeneration)
                _messages.update { it + (roomId to acc.messagesFor(roomId)) }
                acc.messagesFor(roomId).size
            }
            currentSince?.let { persist(acc, it) }
            if (after > before) {
                gained = true
                return gained
            }
            // Else: that whole page was state events with no new message — loop and fetch the
            // next one, as long as there is still a token.
        }
        return gained
    }

    /** Zeroes [roomId]'s unread badge immediately (local optimistic update, same reasoning as
     * [setPinned]/[setArchived]/[setMuted]: instant UI feedback, nobody should wait on a network
     * round trip just to see a badge clear) AND sends a real Matrix read receipt (`m.read`,
     * [MatrixApi.sendReadReceipt]) for the room's own latest known event, fire-and-forget like the
     * local persist below.
     *
     * The receipt is not optional cosmetics — it is what this method used to get wrong. Before
     * this fix, nothing here ever told the homeserver the owner had read anything: this was a purely
     * local flag, and [RoomAccumulator.applySync] unconditionally overwrote [ChatRoom.unreadCount]
     * from the server's own `unread_notifications.notification_count` on EVERY `/sync` response.
     * Since the server computes that count from real read receipts it had never received, the
     * very next sync tick after opening a chat reported the same stale pre-read count again and
     * silently clobbered the local "0" right back — a chat the owner had just opened and read came
     * back marked unread on (almost) every sync poll, exactly the bug reported live. Sending the
     * receipt here is what keeps the server's own count honest going forward, so that overwrite
     * stops happening.
     *
     * The receipt is not instantaneous, though (network latency, or an already in-flight 25s
     * long-poll the homeserver started computing before it arrives) — [RoomAccumulator.markRead]
     * also sets [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own short local
     * `readUpToEventId` guard (see that field's doc), which is what covers THAT narrower window
     * (and a receipt that fails to send at all, below) without waiting on this call to land.
     *
     * A failed send (offline, homeserver hiccup) is swallowed, never surfaced as a UI error — this
     * is best-effort, not a critical operation, and self-corrects the next time [markRead] succeeds
     * for the same room (e.g. next time the owner opens it); only logged for debuggability, same
     * convention as [io.github.enricof64.eri.messaggi.push.MessaggiPushManager].
     *
     * Also auto-clears a manual "mark as unread" (feature request: swipe-right — see
     * [setManuallyUnread]'s own doc) the SAME way, fired alongside the read receipt: opening a
     * room is "I've now seen this" regardless of which signal (a real unread count, or the owner's
     * own manual flag) said it was unread, same as every other client that implements
     * `m.marked_unread` (WhatsApp included) auto-clears its own equivalent on open. Only fired when
     * [RoomAccumulator.markRead]'s return says the room actually HAD the flag set — no point PUTting
     * `{"unread": false}` for a room that was never manually marked. */
    fun markRead(roomId: String) {
        val acc = accumulator ?: return
        val (lastEventId, wasManuallyUnread) = accLock.withLock {
            val wasManuallyUnread = acc.markRead(roomId)
            _rooms.value = acc.rooms()
            acc.lastEventIdFor(roomId) to wasManuallyUnread
        }
        currentSince?.let { since -> scope.launch { persist(acc, since) } }
        val account = session.current()
        val token = session.accessToken()
        if (account != null && token != null && lastEventId != null) {
            scope.launch {
                runCatching { api.sendReadReceipt(account.homeserverUrl, token, roomId, lastEventId) }
                    .onFailure { logWarning(TAG, "read receipt for $roomId: ${it.message}") }
            }
        }
        if (account != null && token != null && wasManuallyUnread) {
            scope.launch {
                runCatching { api.setMarkedUnread(account.homeserverUrl, token, account.userId, roomId, false) }
                    .onFailure { logWarning(TAG, "clear marked-unread for $roomId: ${it.message}") }
            }
        }
    }

    /** Pulls a room id out of a `matrix.to` link in one of the bridge bot's own replies, e.g.
     * "...at Alice (https://matrix.to/#/!roomid:example.org)" — verified against that exact live
     * reply shape for an *existing* chat (see [startChat]'s doc); a brand-new chat's reply was
     * never exercised live, so this is deliberately lenient about the link's own punctuation
     * (`%21` as well as a literal `!`, stops at `?`/`]`/`>` too — a `matrix.to` link can carry a
     * `?via=...` query the bare-`!` cut would otherwise swallow into the room id and silently
     * never match anything) but strict about the *shape* of what it extracts: anything that
     * doesn't end up looking like `!opaque-id:server.tld` is treated as no link at all, falling
     * back to [StartChatResult.Message] rather than trying to open a room id that was never
     * actually there. */
    private fun extractRoomId(body: String): String? {
        val match = ROOM_LINK_REGEX.find(body)?.groupValues?.get(1) ?: return null
        return "!$match".takeIf { VALID_ROOM_ID.matches(it) }
    }

    private companion object {
        /** [markRead]'s own `Log.w` tag for a failed read-receipt send — see its doc. */
        const val TAG = "MatrixSyncEngine"

        /** Fallback for [maxUploadSizeBytes] — the real `m.upload.size` verified live on this
         * homeserver, 2026-11-09 (50 MiB), used only when the `/media/config` call itself fails. */
        const val DEFAULT_MAX_UPLOAD_SIZE = 50L * 1024 * 1024

        /** Bound on how many empty (state-only) pages [loadOlder] will skip past in one call —
         * cheap insurance against a pathological run of member-only pages, not expected to ever
         * actually hit on a real room. */
        const val MAX_BACKFILL_ATTEMPTS = 5
        const val BACKFILL_PAGE_SIZE = 50

        /** [startChat] polls for the bot's reply for up to 20s (1s steps) — comfortably above
         * what a healthy sync loop takes to pick up a reply that just landed server-side
         * (Synapse's own long-poll returns as soon as new data exists, not at its own timeout). */
        const val STARTCHAT_POLL_ATTEMPTS = 20
        const val STARTCHAT_POLL_INTERVAL_MS = 1_000L

        /** See [extractRoomId]'s doc. */
        val ROOM_LINK_REGEX = Regex("""matrix\.to/#/(?:!|%21)([^\s)?\]>]+)""")
        val VALID_ROOM_ID = Regex("""^![^:]+:[A-Za-z0-9.-]+$""")
    }
}
