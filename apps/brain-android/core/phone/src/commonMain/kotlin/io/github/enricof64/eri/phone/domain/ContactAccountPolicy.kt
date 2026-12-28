// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * Which raw contacts and accounts the editor may write to. Pure, so it is unit-tested.
 *
 * The provider's `RAW_CONTACT_IS_READ_ONLY` column is NOT requested anywhere: some devices reject it
 * ("Invalid column"), which used to fail every load. Read-only is decided here from the account type,
 * from the optional per-row `Data.IS_READ_ONLY` (probed on its own) and, last, from the write itself
 * (a write that touched 0 rows is a failure).
 */
object ContactAccountPolicy {
    /** Accounts owned by other apps: their contacts cannot be edited from here. */
    private val READ_ONLY_TYPES = setOf(
        "com.whatsapp", "com.whatsapp.w4b", "org.telegram.messenger", "org.thoughtcrime.securesms",
        "com.google.android.apps.meetings", "com.google.android.apps.tachyon",
    )
    private val READ_ONLY_PREFIXES = listOf("com.whatsapp")

    fun isReadOnlyType(type: String?): Boolean =
        type != null && (type in READ_ONLY_TYPES || READ_ONLY_PREFIXES.any { type.startsWith(it) })

    /** `type|name`: the stable key a chosen account is stored under. */
    fun key(a: ContactAccount) = "${a.type.orEmpty()}|${a.name.orEmpty()}"

    /**
     * The columns to request: [base] must be safe everywhere; each of [optional] is kept only when
     * [probe] says the provider accepts it together with [base], so one bad column never breaks the query.
     */
    fun tolerantProjection(base: List<String>, optional: List<String>, probe: (List<String>) -> Boolean): List<String> =
        base + optional.filter { probe(base + it) }

    /** One raw contact of the contact being edited. [dataReadOnly]: every data row says it is read-only (null = unknown). */
    data class RawInfo(val id: Long, val account: ContactAccount, val dataReadOnly: Boolean? = null)

    sealed interface Pick {
        data class Editable(val raw: RawInfo) : Pick
        /** Only app accounts (WhatsApp, Telegram, Signal…): nothing to edit. */
        data object OnlyAppAccounts : Pick
        /** A DAVx⁵ address book whose rows are flagged read-only (DAVx⁵ marks a read-only book so). */
        data object ReadOnlyBook : Pick
    }

    /** One line for the log: each raw contact's account type, name and decision. No personal data beyond account names. */
    fun logLine(raws: List<RawInfo>, pick: Pick): String =
        raws.joinToString("; ", "raw contacts: ") { "${it.account.type}/${it.account.name}=" + decision(it) } + " -> " + pick::class.simpleName

    private fun decision(r: RawInfo) = when {
        isReadOnlyType(r.account.type) -> "app-account"
        r.dataReadOnly == true -> "read-only"
        else -> "editable"
    }

    /** The raw contact to edit: prefer one in a listed [writable] account, then a DAVx⁵ book, then any editable one. */
    fun pick(raws: List<RawInfo>, writable: Set<ContactAccount>): Pick {
        val editable = raws.filter { !isReadOnlyType(it.account.type) && it.dataReadOnly != true && it.account.type !in CONTAINERS }
        editable.firstOrNull { it.account in writable }?.let { return Pick.Editable(it) }
        editable.firstOrNull { ContactAccounts.isDavx(it.account.type) }?.let { return Pick.Editable(it) }
        editable.firstOrNull()?.let { return Pick.Editable(it) }
        return if (raws.any { ContactAccounts.isDavx(it.account.type) && it.dataReadOnly == true }) Pick.ReadOnlyBook else Pick.OnlyAppAccounts
    }

    private val CONTAINERS = setOf("bitfire.at.davdroid", "at.bitfire.davdroid")

    /**
     * The accounts the «Save in» list shows. [chosen] = the keys the person picked in Settings (null = default).
     * Default: the DAVx⁵ address books only; with none, every writable account (people without DAVx⁵).
     */
    fun chooser(writable: List<ContactAccount>, chosen: Set<String>?): List<ContactAccount> {
        if (chosen != null) writable.filter { key(it) in chosen }.takeIf { it.isNotEmpty() }?.let { return it }
        val books = writable.filter { ContactAccounts.isDavx(it.type) }
        return books.ifEmpty { writable }
    }

    private val ERI_BOOK = Regex("""\beri\b""", RegexOption.IGNORE_CASE)

    /**
     * The account a new contact starts in: the last used one if still listed, else an address book named
     * like ERI's (its account part is «… eri»), else the one with the most contacts, else the usual default.
     */
    fun preferred(list: List<ContactAccount>, counts: Map<ContactAccount, Int>, last: ContactAccount?): ContactAccount? {
        last?.takeIf { it in list }?.let { return it }
        val books = list.filter { ContactAccounts.isDavx(it.type) }
        books.firstOrNull { ContactAccounts.davxParts(it.name)?.second?.let(ERI_BOOK::containsMatchIn) == true }?.let { return it }
        books.maxByOrNull { counts[it] ?: 0 }?.let { return it }
        return ContactAccounts.default(list, null)
    }
}
