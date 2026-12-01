// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

// The household's shopping list from Mealie (SPEC §36.10), through
// `/v1/tasks/shopping/*`: brain-assist → ERI Chef → Mealie, always with the
// person's OWN Mealie token. The phone keeps the last list it saw and the
// actions done offline (queue), like the tasks.

@Serializable
data class ShopLabel(val id: String, val name: String = "", val color: String? = null, val position: Int = 1000)

/** The recipe an item came from («da ricetta»), with its Mealie link. */
@Serializable
data class ShopRecipe(val id: String, val name: String = "", val slug: String = "", val url: String = "")

@Serializable
data class ShopItem(
    val id: String,
    val text: String = "",
    val quantity: Double = 0.0,
    val unit: String? = null,
    val food: String? = null,
    val note: String = "",
    val checked: Boolean = false,
    val position: Int = 0,
    /** Mealie's label of the food (the aisle: «Frutta e verdura»); null = not linked to a food. */
    val label: ShopLabel? = null,
    val recipes: List<ShopRecipe> = emptyList(),
) {
    /** Added on this phone, not on the server yet. */
    val local: Boolean get() = id.startsWith(TMP)

    companion object {
        const val TMP = "tmp:"
    }
}

@Serializable
data class ShopListRef(val id: String, val name: String = "", val unchecked: Int? = null)

/** `GET /v1/tasks/shopping` and the answer of every write: the whole list. */
@Serializable
data class ShopList(val list: ShopListRef? = null, val items: List<ShopItem> = emptyList(), val unchecked: Int = 0)

@Serializable
data class ShopLists(
    val lists: List<ShopListRef> = emptyList(),
    @SerialName("default_id") val defaultId: String? = null,
    @SerialName("default_name") val defaultName: String? = null,
)

@Serializable
data class ShopStatus(val available: Boolean = false, val reason: String? = null)

/** What the screen needs from the server (TasksApi; a fake in the tests). */
interface ShoppingRemote {
    suspend fun shoppingStatus(): ShopStatus
    suspend fun shoppingLists(): ShopLists
    suspend fun shopping(listId: String?): ShopList
    suspend fun shoppingAdd(listId: String?, texts: List<String>): ShopList
    suspend fun shoppingCheck(listId: String, ids: List<String>, checked: Boolean): ShopList
    suspend fun shoppingDelete(listId: String, ids: List<String>): ShopList
    suspend fun shoppingClearChecked(listId: String): ShopList
}

/** One action done on the phone, sent in order when the server is reachable. */
@Serializable
sealed interface ShopAction {
    val listId: String?

    @Serializable @SerialName("add")
    data class Add(val tmpId: String, override val listId: String?, val text: String) : ShopAction

    @Serializable @SerialName("check")
    data class Check(override val listId: String?, val id: String, val checked: Boolean) : ShopAction

    @Serializable @SerialName("delete")
    data class Delete(override val listId: String?, val id: String) : ShopAction

    @Serializable @SerialName("clear")
    data class ClearChecked(override val listId: String?) : ShopAction
}

/**
 * Everything the phone remembers of the shopping list (one JSON in the
 * profile's task database, `meta`): whether the person has it at all, their
 * lists, the one shown, the last server copy of it and the queue.
 */
@Serializable
data class ShoppingState(
    /** null = never asked the server. */
    val available: Boolean? = null,
    val lists: List<ShopListRef> = emptyList(),
    val defaultId: String? = null,
    /** The list picked by the person; null = the default. */
    val selectedId: String? = null,
    /** Last server copy of the list on screen. */
    val server: ShopList? = null,
    val queue: List<ShopAction> = emptyList(),
    val fetchedAt: Long? = null,
) {
    /** The list on screen: [selectedId], else the server's default, else the one we last saw. */
    val listId: String? get() = selectedId ?: defaultId ?: server?.list?.id

    /** What to show: the server copy with the queued actions applied on top. */
    fun shown(): List<ShopItem> = Shopping.apply(server?.items.orEmpty(), queue.filter { it.listId == null || it.listId == listId })

    val toBuy: Int get() = shown().count { !it.checked }

    fun encode(): String = Shopping.json.encodeToString(serializer(), this)

    companion object {
        const val META_KEY = "shopping.state"
        fun decode(s: String?): ShoppingState? =
            s?.let { runCatching { Shopping.json.decodeFromString(serializer(), it) }.getOrNull() }
    }
}

/** A section of the screen: one aisle (Mealie label), the unlabelled items, or what is already in the cart. */
data class ShopGroup(val key: String, val name: String?, val color: String?, val checked: Boolean, val items: List<ShopItem>)

object Shopping {
    val json = Json { ignoreUnknownKeys = true; encodeDefaults = true; classDiscriminator = "type" }

    const val NO_LABEL = "_none"
    const val CHECKED = "_checked"

    /** The queue applied to a server copy (optimistic view; offline edits included). */
    fun apply(items: List<ShopItem>, queue: List<ShopAction>): List<ShopItem> {
        var out = items
        for (a in queue) {
            out = when (a) {
                is ShopAction.Add -> out + ShopItem(a.tmpId, text = a.text, position = Int.MAX_VALUE)
                is ShopAction.Check -> out.map { if (it.id == a.id) it.copy(checked = a.checked) else it }
                is ShopAction.Delete -> out.filter { it.id != a.id }
                is ShopAction.ClearChecked -> out.filter { !it.checked }
            }
        }
        return out
    }

    /**
     * Grouped as Mealie shows it: items to buy by label in the list's label
     * order (Mealie's `labelSettings`), unlabelled ones after them, then the
     * checked items in one last group.
     */
    fun group(items: List<ShopItem>): List<ShopGroup> {
        val order = compareBy<ShopItem>({ it.position }, { it.text.lowercase() })
        val open = items.filter { !it.checked }
        val labelled = open.filter { it.label != null }.groupBy { it.label!!.id }
            .values.sortedWith(compareBy({ it.first().label!!.position }, { it.first().label!!.name.lowercase() }))
            .map { g -> g.first().label!!.let { ShopGroup(it.id, it.name, it.color, false, g.sortedWith(order)) } }
        val plain = open.filter { it.label == null }
        val done = items.filter { it.checked }
        return labelled +
            (if (plain.isNotEmpty()) listOf(ShopGroup(NO_LABEL, null, null, false, plain.sortedWith(order))) else emptyList()) +
            (if (done.isNotEmpty()) listOf(ShopGroup(CHECKED, null, null, true, done.sortedBy { it.text.lowercase() })) else emptyList())
    }

    /**
     * Grouped by aisle for the tiles of the redesign: every item stays in its
     * aisle (Mealie label, in the list's label order; unlabelled ones last)
     * whether picked or not, so ticking one does not move it under the
     * finger; the picked ones are drawn faded and struck through.
     */
    fun aisles(items: List<ShopItem>): List<ShopGroup> {
        val order = compareBy<ShopItem>({ it.position }, { it.text.lowercase() })
        val labelled = items.filter { it.label != null }.groupBy { it.label!!.id }
            .values.sortedWith(compareBy({ it.first().label!!.position }, { it.first().label!!.name.lowercase() }))
            .map { g -> g.first().label!!.let { ShopGroup(it.id, it.name, it.color, false, g.sortedWith(order)) } }
        val plain = items.filter { it.label == null }
        return labelled + (if (plain.isNotEmpty()) listOf(ShopGroup(NO_LABEL, null, null, false, plain.sortedWith(order))) else emptyList())
    }

    /**
     * After an Add reached the server: the server's id of the item it made
     * (the one id that was not there before), to point the later queued
     * actions on [Add.tmpId] at it. null when Mealie merged it into an
     * existing item (or added several): those actions are dropped.
     */
    fun createdId(before: List<ShopItem>, after: List<ShopItem>): String? {
        val had = before.map { it.id }.toSet()
        return after.map { it.id }.filter { it !in had }.singleOrNull()
    }
}
