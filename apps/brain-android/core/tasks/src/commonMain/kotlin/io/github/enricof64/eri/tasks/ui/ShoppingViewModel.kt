// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.ShopAction
import io.github.enricof64.eri.tasks.data.ShopGroup
import io.github.enricof64.eri.tasks.data.ShopItem
import io.github.enricof64.eri.tasks.data.ShopList
import io.github.enricof64.eri.tasks.data.ShopListRef
import io.github.enricof64.eri.tasks.data.Shopping
import io.github.enricof64.eri.tasks.data.ShoppingRemote
import io.github.enricof64.eri.tasks.data.ShoppingState
import io.github.enricof64.eri.tasks.data.TaskStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

data class ShoppingUi(
    /** null = not known yet (never asked the server): the drawer entry stays hidden. */
    val available: Boolean? = null,
    val lists: List<ShopListRef> = emptyList(),
    val listId: String? = null,
    val listName: String? = null,
    val groups: List<ShopGroup> = emptyList(),
    /** The same items by aisle, picked ones in place (the tiles of the redesign). */
    val aisles: List<ShopGroup> = emptyList(),
    val toBuy: Int = 0,
    val checkedCount: Int = 0,
    /** Actions done on the phone and not on the server yet. */
    val pending: Int = 0,
    val refreshing: Boolean = false,
    /** Last problem with the server (code or message); null = fine. */
    val error: String? = null,
    val loaded: Boolean = false,
)

/**
 * «🛒 Spesa»: the Mealie shopping list of the person's household. Offline
 * first: every action changes the phone's copy at once and goes into a queue
 * (persisted with the tasks, `ShoppingState`), sent in order as soon as the
 * server answers; each answer is the whole list, which replaces the copy.
 * Pure logic over [TaskStore] + [ShoppingRemote]: tested on the JVM.
 */
class ShoppingViewModel(
    private val store: TaskStore,
    /** The API of the profile that owns [store]; null = no token or profile gone. */
    private val remote: suspend () -> ShoppingRemote?,
    private val newId: () -> String,
    private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
) : ViewModel() {
    private val _ui = MutableStateFlow(ShoppingUi())
    val ui: StateFlow<ShoppingUi> = _ui.asStateFlow()
    private val lock = Mutex()

    init {
        viewModelScope.launch { publish(load()) }
    }

    private suspend fun load(): ShoppingState = ShoppingState.decode(store.meta(ShoppingState.META_KEY)) ?: ShoppingState()

    private suspend fun save(s: ShoppingState) {
        store.setMeta(ShoppingState.META_KEY, s.encode())
        publish(s)
    }

    private fun publish(s: ShoppingState, refreshing: Boolean = _ui.value.refreshing, error: String? = _ui.value.error) {
        val shown = s.shown()
        _ui.value = ShoppingUi(
            available = s.available, lists = s.lists, listId = s.listId,
            listName = s.lists.firstOrNull { it.id == s.listId }?.name ?: s.server?.list?.name,
            groups = Shopping.group(shown), aisles = Shopping.aisles(shown), toBuy = shown.count { !it.checked }, checkedCount = shown.count { it.checked },
            pending = s.queue.size, refreshing = refreshing, error = error, loaded = true,
        )
    }

    // ── whether the person has it ───────────────────────────────────────────

    /** Asks the server whether «Spesa» applies (ERI Chef + the person's own Mealie). Offline: keeps what it knew. */
    fun checkAvailable() {
        viewModelScope.launch {
            val r = remote() ?: return@launch
            val st = try { r.shoppingStatus() } catch (e: CancellationException) { throw e } catch (_: Exception) { return@launch }
            lock.withLock { save(load().copy(available = st.available)) }
        }
    }

    // ── actions (phone first, then the server) ──────────────────────────────

    fun add(text: String) {
        val t = text.trim().replace(Regex("\\s+"), " ")
        if (t.isEmpty()) return
        enqueue { ShopAction.Add(ShopItem.TMP + newId(), it.listId, t.take(200)) }
    }

    fun toggle(item: ShopItem) = enqueue { ShopAction.Check(it.listId, item.id, !item.checked) }

    fun delete(item: ShopItem) = enqueue { ShopAction.Delete(it.listId, item.id) }

    fun clearChecked() = enqueue { ShopAction.ClearChecked(it.listId) }

    private fun enqueue(make: (ShoppingState) -> ShopAction) {
        viewModelScope.launch {
            lock.withLock {
                val s = load()
                save(s.copy(queue = s.queue + make(s)))
            }
            flush()
        }
    }

    /** Another list of the household (Mealie can have several: «Spesa», «Brico»…). */
    fun select(listId: String) {
        viewModelScope.launch {
            lock.withLock {
                val s = load()
                if (s.listId == listId) return@withLock
                // the queue is sent first: its actions belong to the list they were made in
                save(s.copy(selectedId = listId, server = if (s.server?.list?.id == listId) s.server else null))
            }
            refresh()
        }
    }

    /** Pull to refresh (and on open): the queue first, then the lists and the list on screen. */
    fun refresh() {
        viewModelScope.launch { refreshNow() }
    }

    suspend fun refreshNow() {
        publish(load(), refreshing = true)
        if (!flushNow()) { publish(load(), refreshing = false); return }
        val r = remote() ?: run { publish(load(), refreshing = false); return }
        try {
            val ls = r.shoppingLists()
            lock.withLock {
                val s0 = load()
                val selected = s0.selectedId?.takeIf { id -> ls.lists.any { it.id == id } }
                val target = selected ?: ls.defaultId
                val list = r.shopping(target)
                save(load().copy(available = true, lists = ls.lists, defaultId = ls.defaultId, selectedId = selected,
                    server = list, fetchedAt = now()))
            }
            publish(load(), refreshing = false, error = null)
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            if (e.code == "shopping.not_linked" || e.code == "shopping.unavailable" && e.status == 501) {
                lock.withLock { save(load().copy(available = false)) }
            }
            publish(load(), refreshing = false, error = e.code.takeIf { it != "network" } ?: OFFLINE)
        }
    }

    private fun flush() { viewModelScope.launch { flushNow() } }

    /**
     * Sends the queue in order. A dead network, a server error or a refusal
     * that passes by itself (401/403 until the token is fixed, 408 timeout,
     * 425/429 rate limit) stops it (kept for later); an action the server
     * refuses for good (other 4xx: the item or the list is gone) is dropped.
     * Returns whether the queue is empty.
     */
    suspend fun flushNow(): Boolean = lock.withLock {
        var s = load()
        if (s.queue.isEmpty()) return@withLock true
        val r = remote() ?: return@withLock false
        while (s.queue.isNotEmpty()) {
            val a = s.queue.first()
            val lid = a.listId ?: s.listId
            val res: ShopList? = try {
                when (a) {
                    is ShopAction.Add -> r.shoppingAdd(lid, listOf(a.text))
                    is ShopAction.Check -> if (lid == null || a.id.startsWith(ShopItem.TMP)) null else r.shoppingCheck(lid, listOf(a.id), a.checked)
                    is ShopAction.Delete -> if (lid == null || a.id.startsWith(ShopItem.TMP)) null else r.shoppingDelete(lid, listOf(a.id))
                    is ShopAction.ClearChecked -> if (lid == null) null else r.shoppingClearChecked(lid)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                if (e.status == 0 || e.status >= 500 || e.status in TRANSIENT || e.code == "shopping.not_linked") {
                    publish(s, error = if (e.status == 0) OFFLINE else e.code)
                    return@withLock false
                }
                null                                             // refused for good: drop it
            }
            var rest = s.queue.drop(1)
            if (a is ShopAction.Add) {
                val made = res?.let { Shopping.createdId(s.server?.items.orEmpty(), it.items) }
                rest = rest.mapNotNull { x -> retarget(x, a.tmpId, made) }
                val newList = res?.list?.id
                if (newList != null && a.listId == null) rest = rest.map { x -> withList(x, newList) }
            }
            val sameList = res?.list?.id != null && (res.list!!.id == s.listId || s.listId == null)
            s = s.copy(queue = rest, server = if (sameList) res else s.server,
                defaultId = s.defaultId ?: res?.list?.id?.takeIf { s.selectedId == null })
            save(s)
        }
        publish(s, error = null)
        true
    }

    private fun retarget(x: ShopAction, tmp: String, made: String?): ShopAction? = when {
        x is ShopAction.Check && x.id == tmp -> made?.let { x.copy(id = it) }
        x is ShopAction.Delete && x.id == tmp -> made?.let { x.copy(id = it) }
        else -> x
    }

    private fun withList(x: ShopAction, id: String): ShopAction = when (x) {
        is ShopAction.Add -> if (x.listId == null) x.copy(listId = id) else x
        is ShopAction.Check -> if (x.listId == null) x.copy(listId = id) else x
        is ShopAction.Delete -> if (x.listId == null) x.copy(listId = id) else x
        is ShopAction.ClearChecked -> if (x.listId == null) x.copy(listId = id) else x
    }

    companion object {
        const val OFFLINE = "offline"

        /** Refusals that are not about the action: the queue waits for them to pass. */
        private val TRANSIENT = setOf(401, 403, 408, 425, 429)
    }
}
