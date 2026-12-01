// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.ShopAction
import io.github.enricof64.eri.tasks.data.ShopItem
import io.github.enricof64.eri.tasks.data.ShopLabel
import io.github.enricof64.eri.tasks.data.ShopList
import io.github.enricof64.eri.tasks.data.ShopListRef
import io.github.enricof64.eri.tasks.data.ShopLists
import io.github.enricof64.eri.tasks.data.ShopRecipe
import io.github.enricof64.eri.tasks.data.ShopStatus
import io.github.enricof64.eri.tasks.data.Shopping
import io.github.enricof64.eri.tasks.data.ShoppingRemote
import io.github.enricof64.eri.tasks.data.ShoppingState
import io.github.enricof64.eri.tasks.ui.ShoppingViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** `/v1/tasks/shopping` in memory, with Mealie's rules (a write answers with the whole list). */
class FakeShoppingServer : ShoppingRemote {
    val lists = linkedMapOf("S" to "Spesa", "B" to "Brico")
    val items = linkedMapOf<String, MutableList<ShopItem>>("S" to mutableListOf(), "B" to mutableListOf())
    var offline = false
    var available = true
    /** A transient refusal (rate limit, timeout, expired token) for every call. */
    var failWith: BrainApiException? = null
    var ids = 0
    val calls = mutableListOf<String>()
    private val labels = mapOf("patate" to ShopLabel("frutta", "Frutta e verdura", "#43A047", 1),
        "latte" to ShopLabel("latte", "Latticini", null, 0))

    /** Only the calls that reached the server are recorded. */
    private fun check(what: String) {
        if (offline) throw BrainApiException(0, "network", "down")
        failWith?.let { throw it }
        if (!available) throw BrainApiException(409, "shopping.not_linked", "no Mealie")
        calls += what
    }

    private fun out(id: String) = ShopList(ShopListRef(id, lists.getValue(id)), items.getValue(id).toList(),
        items.getValue(id).count { !it.checked })

    private fun list(id: String) = items[id] ?: throw BrainApiException(404, "shopping.not_found", "gone")

    override suspend fun shoppingStatus(): ShopStatus { calls += "status"; return ShopStatus(available, if (available) null else "shopping.not_linked") }
    override suspend fun shoppingLists(): ShopLists { check("lists"); return ShopLists(lists.map { ShopListRef(it.key, it.value) }, "S", "Spesa") }
    override suspend fun shopping(listId: String?): ShopList { check("get ${listId ?: "-"}"); return out(listId ?: "S") }

    override suspend fun shoppingAdd(listId: String?, texts: List<String>): ShopList {
        check("add ${listId ?: "-"} ${texts.joinToString()}")
        val id = listId ?: "S"
        texts.forEach { t ->
            val food = labels.keys.firstOrNull { t.endsWith(it) }
            list(id) += ShopItem("i${++ids}", t, label = food?.let { labels[it] })
        }
        return out(id)
    }

    override suspend fun shoppingCheck(listId: String, ids: List<String>, checked: Boolean): ShopList {
        check("check $listId ${ids.joinToString()} $checked")
        val l = list(listId)
        for (i in l.indices) if (l[i].id in ids) l[i] = l[i].copy(checked = checked)
        return out(listId)
    }

    override suspend fun shoppingDelete(listId: String, ids: List<String>): ShopList {
        check("delete $listId ${ids.joinToString()}")
        list(listId).removeAll { it.id in ids }
        return out(listId)
    }

    override suspend fun shoppingClearChecked(listId: String): ShopList {
        check("clear $listId")
        list(listId).removeAll { it.checked }
        return out(listId)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ShoppingTest {
    private val dispatcher = StandardTestDispatcher()
    private val store = InMemoryTaskStore()
    private val server = FakeShoppingServer()
    private var n = 0

    @BeforeTest fun setUp() { Dispatchers.setMain(dispatcher) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = ShoppingViewModel(store, remote = { server }, newId = { "n${++n}" }, now = { 1L })

    private suspend fun state() = ShoppingState.decode(store.meta(ShoppingState.META_KEY))!!

    // ── grouping ────────────────────────────────────────────────────────────

    @Test fun groupsByLabelOrderThenOtherThenCart() {
        val frutta = ShopLabel("f", "Frutta e verdura", position = 2)
        val latte = ShopLabel("l", "Latticini", position = 0)
        val g = Shopping.group(listOf(
            ShopItem("1", "zucchine", label = frutta, position = 2),
            ShopItem("2", "sale", position = 0),
            ShopItem("3", "patate", label = frutta, position = 1),
            ShopItem("4", "latte", label = latte),
            ShopItem("5", "burro", label = latte, checked = true),
            ShopItem("6", "aceto", checked = true),
        ))
        assertEquals(listOf("Latticini", "Frutta e verdura", null, null), g.map { it.name })
        assertEquals(listOf(false, false, false, true), g.map { it.checked })
        assertEquals(listOf("patate", "zucchine"), g[1].items.map { it.text })
        assertEquals(listOf(Shopping.NO_LABEL, Shopping.CHECKED), g.drop(2).map { it.key })
        assertEquals(listOf("aceto", "burro"), g[3].items.map { it.text })
        assertTrue(Shopping.group(emptyList()).isEmpty())
    }

    @Test fun queueAppliedOnTheServerCopy() {
        val base = listOf(ShopItem("a", "latte"), ShopItem("b", "pane", checked = true))
        val shown = Shopping.apply(base, listOf(
            ShopAction.Add("tmp:1", "S", "uova"), ShopAction.Check("S", "a", true),
            ShopAction.ClearChecked("S"),
        ))
        assertEquals(listOf("uova"), shown.map { it.text })
        assertTrue(shown.single().local)
        assertEquals("x", Shopping.createdId(base, base + ShopItem("x", "uova")))
        assertNull(Shopping.createdId(base, base))
    }

    @Test fun stateSurvivesAsJson() {
        val s = ShoppingState(available = true, queue = listOf(ShopAction.Add("tmp:1", null, "pane"), ShopAction.Check("S", "a", false),
            ShopAction.Delete("S", "b"), ShopAction.ClearChecked("S")),
            server = ShopList(ShopListRef("S", "Spesa"), listOf(ShopItem("a", "latte", recipes = listOf(ShopRecipe("r", "Gnocchi"))))))
        assertEquals(s, ShoppingState.decode(s.encode()))
        assertNull(ShoppingState.decode("{not json"))
    }

    // ── the view model ──────────────────────────────────────────────────────

    @Test fun refreshShowsTheDefaultListGrouped() = runTest(dispatcher) {
        server.items.getValue("S") += listOf(ShopItem("x", "2 kg patate", label = ShopLabel("f", "Frutta e verdura")), ShopItem("y", "sale"))
        val vm = vm()
        vm.refreshNow()
        advanceUntilIdle()
        val ui = vm.ui.value
        assertEquals(true, ui.available)
        assertEquals("S", ui.listId)
        assertEquals("Spesa", ui.listName)
        assertEquals(listOf("Frutta e verdura", null), ui.groups.map { it.name })
        assertEquals(2, ui.toBuy)
        assertEquals(listOf("Spesa", "Brico"), ui.lists.map { it.name })
    }

    @Test fun offlineActionsAreQueuedThenSentInOrder() = runTest(dispatcher) {
        server.items.getValue("S") += ShopItem("a", "latte")
        val vm = vm()
        vm.refreshNow()
        server.offline = true
        vm.add("  2 kg   patate ")
        vm.toggle(ShopItem("a", "latte"))
        advanceUntilIdle()
        // shown at once, kept on the phone
        var ui = vm.ui.value
        assertEquals(2, ui.pending)
        assertEquals(listOf("2 kg patate"), ui.groups.first { !it.checked }.items.map { it.text })
        assertEquals(listOf("latte"), ui.groups.first { it.checked }.items.map { it.text })
        assertEquals(2, state().queue.size)
        // the new item is checked and deleted before it ever reached the server
        val tmp = ui.groups.first { !it.checked }.items.single()
        assertTrue(tmp.local)
        vm.toggle(tmp)
        advanceUntilIdle()
        assertEquals(3, vm.ui.value.pending)
        // back online: same order, the temporary id points at the server's item
        server.offline = false
        assertTrue(vm.flushNow())
        assertEquals(listOf("add S 2 kg patate", "check S a true", "check S i1 true"), server.calls.filter { it.startsWith("add") || it.startsWith("check") })
        ui = vm.ui.value
        assertEquals(0, ui.pending)
        assertEquals(0, ui.toBuy)
        assertTrue(state().queue.isEmpty())
        assertEquals(setOf("a", "i1"), state().server!!.items.map { it.id }.toSet())
    }

    @Test fun refusedActionIsDroppedNetworkErrorKeepsTheQueue() = runTest(dispatcher) {
        val vm = vm()
        vm.refreshNow()
        store.setMeta(ShoppingState.META_KEY, state().copy(queue = listOf(
            ShopAction.Delete("GONE", "z"), ShopAction.Add("tmp:9", "S", "pane"))).encode())
        assertTrue(vm.flushNow())                    // 404 on a list that is gone: dropped, the rest goes
        assertEquals(listOf("pane"), state().server!!.items.map { it.text })
        server.offline = true
        vm.clearChecked()
        advanceUntilIdle()
        assertFalse(vm.flushNow())
        assertEquals(1, state().queue.size)
        assertEquals(ShoppingViewModel.OFFLINE, vm.ui.value.error)
    }

    @Test fun transientRefusalsKeepTheQueue() = runTest(dispatcher) {
        val vm = vm()
        vm.refreshNow()
        val queued = listOf(ShopAction.Add("tmp:1", "S", "pane"), ShopAction.Check("S", "tmp:1", true))
        for ((status, code) in listOf(429 to "rate_limited", 408 to "timeout", 401 to "auth.invalid_token")) {
            store.setMeta(ShoppingState.META_KEY, state().copy(queue = queued).encode())
            server.failWith = BrainApiException(status, code, "try later")
            assertFalse(vm.flushNow(), "$status must not empty the queue")
            assertEquals(queued, state().queue, "$status: the offline actions are still there")
        }
        server.failWith = null
        assertTrue(vm.flushNow())
        assertEquals(listOf("pane"), state().server!!.items.filter { it.checked }.map { it.text })
    }

    @Test fun addWithoutAnyListCreatesTheDefault() = runTest(dispatcher) {
        val vm = vm()                                 // never synced: no list known
        vm.add("latte")
        advanceUntilIdle()
        assertEquals("add - latte", server.calls.first { it.startsWith("add") })
        assertEquals("S", state().server?.list?.id)
        assertEquals(1, vm.ui.value.toBuy)
    }

    @Test fun deleteAndClearChecked() = runTest(dispatcher) {
        server.items.getValue("S") += listOf(ShopItem("a", "latte", checked = true), ShopItem("b", "pane"), ShopItem("c", "uova"))
        val vm = vm()
        vm.refreshNow()
        vm.delete(ShopItem("c", "uova"))
        advanceUntilIdle()
        vm.clearChecked()
        advanceUntilIdle()
        assertEquals(listOf("b"), server.items.getValue("S").map { it.id })
        assertEquals(listOf("pane"), vm.ui.value.groups.flatMap { it.items }.map { it.text })
    }

    @Test fun pickAnotherList() = runTest(dispatcher) {
        server.items.getValue("B") += ShopItem("v", "viti")
        val vm = vm()
        vm.refreshNow()
        vm.select("B")
        advanceUntilIdle()
        assertEquals("Brico", vm.ui.value.listName)
        assertEquals(listOf("viti"), vm.ui.value.groups.flatMap { it.items }.map { it.text })
        vm.add("chiodi")
        advanceUntilIdle()
        assertTrue("add B chiodi" in server.calls)
        // a list removed in Mealie: back to the default
        server.lists.remove("B")
        vm.refreshNow()
        assertEquals("S", vm.ui.value.listId)
    }

    @Test fun notLinkedHidesTheEntry() = runTest(dispatcher) {
        server.available = false
        val vm = vm()
        vm.checkAvailable()
        advanceUntilIdle()
        assertEquals(false, vm.ui.value.available)
        server.available = true
        vm.checkAvailable()
        advanceUntilIdle()
        assertEquals(true, vm.ui.value.available)
        server.available = false
        vm.refreshNow()
        assertEquals(false, vm.ui.value.available)
    }

    @Test fun aislesKeepPickedItemsInPlace() {
        val frigo = ShopLabel("f", "Frigo", position = 2)
        val frutta = ShopLabel("v", "Frutta e verdura", position = 1)
        val items = listOf(
            ShopItem("1", "Latte", label = frigo, position = 1), ShopItem("2", "Yogurt", label = frigo, checked = true, position = 0),
            ShopItem("3", "Mele", label = frutta), ShopItem("4", "Pile"),
        )
        val g = Shopping.aisles(items)
        assertEquals(listOf("Frutta e verdura", "Frigo", null), g.map { it.name })
        assertEquals(listOf("Yogurt", "Latte"), g[1].items.map { it.text })
        assertEquals(Shopping.NO_LABEL, g[2].key)
    }
}
