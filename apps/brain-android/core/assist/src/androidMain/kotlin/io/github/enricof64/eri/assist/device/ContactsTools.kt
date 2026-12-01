// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.Manifest
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.ContactsContract
import android.telephony.SmsManager
import android.telephony.SubscriptionManager
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.shared.device.AddressKind
import io.github.enricof64.eri.shared.device.ContactCandidate
import io.github.enricof64.eri.shared.device.ContactDirectory
import io.github.enricof64.eri.shared.device.ContactMatcher
import io.github.enricof64.eri.shared.device.ContactResolution
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.dedupeNumbers
import io.github.enricof64.eri.shared.device.LabeledNumber
import io.github.enricof64.eri.shared.device.PhoneNumbers
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.PostalAddress
import io.github.enricof64.eri.shared.device.Relation
import io.github.enricof64.eri.shared.device.RelationEntry
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.device.dedupeNumbers
import io.github.enricof64.eri.shared.device.pickNumber
import io.github.enricof64.eri.shared.device.string
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlin.coroutines.resume

// Rubrica, SMS e chiamate (P2 «Mani»). La rubrica si legge SOLO sul telefono:
// al server tornano i contatti che servono alla risposta, mai l'elenco intero.
// STATO: compila e la logica di riconoscimento dei nomi è testata in
// shared (PhoneToolsTest); NON ancora eseguito su un telefono.

/** Un contatto con i dettagli, letto da ContactsContract. */
data class PhoneContact(
    val id: Long,
    val name: String,
    val numbers: List<LabeledNumber>,
    val emails: List<String>,
    val birthday: String?,
)

/** Accesso in sola lettura alla rubrica di Android. */
class ContactsReader(private val context: Context) : ContactDirectory {
    private val resolver get() = context.contentResolver

    // Controllo esplicito nello stesso file delle query: lint (MissingPermission) lo vuole vedere.
    private fun allowed() =
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /** Tutti i contatti con almeno un nome, più i soprannomi: la base del riconoscimento. */
    override fun candidates(): List<ContactCandidate> {
        if (!allowed()) return emptyList()
        val nick = mutableMapOf<Long, MutableList<String>>()
        resolver.query(
            ContactsContract.Data.CONTENT_URI,
            arrayOf(ContactsContract.Data.CONTACT_ID, ContactsContract.CommonDataKinds.Nickname.NAME),
            "${ContactsContract.Data.MIMETYPE} = ?",
            arrayOf(ContactsContract.CommonDataKinds.Nickname.CONTENT_ITEM_TYPE),
            null,
        )?.use { c ->
            while (c.moveToNext()) {
                val n = c.getString(1)?.takeIf { it.isNotBlank() } ?: continue
                nick.getOrPut(c.getLong(0)) { mutableListOf() } += n
            }
        }
        val out = mutableListOf<ContactCandidate>()
        resolver.query(
            ContactsContract.Contacts.CONTENT_URI,
            arrayOf(ContactsContract.Contacts._ID, ContactsContract.Contacts.DISPLAY_NAME_PRIMARY, ContactsContract.Contacts.STARRED),
            null, null, null,
        )?.use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                val name = c.getString(1)?.takeIf { it.isNotBlank() } ?: continue
                out += ContactCandidate(id.toString(), name, nick[id].orEmpty(), c.getInt(2) == 1)
            }
        }
        return out
    }

    /**
     * SPEC §175: every «Relation» row of the contacts and of the owner's own
     * profile («Me»), where Google Contacts keeps «Mother: Anna».
     */
    override fun relations(): List<RelationEntry> {
        if (!allowed()) return emptyList()
        val out = mutableListOf<RelationEntry>()
        val cols = arrayOf(
            ContactsContract.Data.CONTACT_ID, ContactsContract.CommonDataKinds.Relation.NAME,
            ContactsContract.CommonDataKinds.Relation.TYPE, ContactsContract.CommonDataKinds.Relation.LABEL,
        )
        val sel = "${ContactsContract.Data.MIMETYPE} = ?"
        val args = arrayOf(ContactsContract.CommonDataKinds.Relation.CONTENT_ITEM_TYPE)
        fun read(uri: Uri, profile: Boolean) = resolver.query(uri, cols, sel, args, null)?.use { c ->
            while (c.moveToNext()) {
                val owner = if (profile) null else c.getLong(0).toString()
                out += RelationEntry(owner, relationOf(c.getInt(2)), c.getString(3), c.getString(1))
            }
        }
        read(ContactsContract.Data.CONTENT_URI, profile = false)
        // the profile may be missing or refused on some phones: the contacts' own rows still count
        runCatching { read(Uri.withAppendedPath(ContactsContract.Profile.CONTENT_URI, ContactsContract.Contacts.Data.CONTENT_DIRECTORY), profile = true) }
        return out
    }

    /** SPEC §175: the contact's postal addresses with their label («Casa», «Lavoro», a custom one). */
    override fun addresses(contactId: String): List<PostalAddress> {
        if (!allowed()) return emptyList()
        val out = mutableListOf<PostalAddress>()
        resolver.query(
            ContactsContract.CommonDataKinds.StructuredPostal.CONTENT_URI,
            arrayOf(
                ContactsContract.CommonDataKinds.StructuredPostal.FORMATTED_ADDRESS,
                ContactsContract.CommonDataKinds.StructuredPostal.TYPE,
                ContactsContract.CommonDataKinds.StructuredPostal.LABEL,
                ContactsContract.CommonDataKinds.StructuredPostal.CITY,
            ),
            "${ContactsContract.CommonDataKinds.StructuredPostal.CONTACT_ID} = ?", arrayOf(contactId), null,
        )?.use { c ->
            while (c.moveToNext()) {
                val formatted = c.getString(0)?.takeIf { it.isNotBlank() } ?: continue
                val type = c.getInt(1)
                val kind = when (type) {
                    ContactsContract.CommonDataKinds.StructuredPostal.TYPE_HOME -> AddressKind.HOME
                    ContactsContract.CommonDataKinds.StructuredPostal.TYPE_WORK -> AddressKind.WORK
                    ContactsContract.CommonDataKinds.StructuredPostal.TYPE_CUSTOM -> AddressKind.CUSTOM
                    else -> AddressKind.OTHER
                }
                val label = ContactsContract.CommonDataKinds.StructuredPostal.getTypeLabel(context.resources, type, c.getString(2)).toString()
                out += PostalAddress(formatted, kind, label, c.getString(3)?.takeIf { it.isNotBlank() })
            }
        }
        return out
    }

    fun details(id: Long, name: String): PhoneContact {
        if (!allowed()) return PhoneContact(id, name, emptyList(), emptyList(), null)
        val numbers = mutableListOf<LabeledNumber>()
        resolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(
                ContactsContract.CommonDataKinds.Phone.NUMBER,
                ContactsContract.CommonDataKinds.Phone.TYPE,
                ContactsContract.CommonDataKinds.Phone.LABEL,
                ContactsContract.CommonDataKinds.Phone.IS_SUPER_PRIMARY,
            ),
            "${ContactsContract.CommonDataKinds.Phone.CONTACT_ID} = ?", arrayOf(id.toString()), null,
        )?.use { c ->
            while (c.moveToNext()) {
                val number = c.getString(0)?.takeIf { it.isNotBlank() } ?: continue
                val type = c.getInt(1)
                val label = ContactsContract.CommonDataKinds.Phone.getTypeLabel(context.resources, type, c.getString(2)).toString()
                numbers += LabeledNumber(
                    number, label,
                    mobile = type == ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE ||
                        type == ContactsContract.CommonDataKinds.Phone.TYPE_WORK_MOBILE,
                    primary = c.getInt(3) == 1,
                )
            }
        }
        val emails = mutableListOf<String>()
        resolver.query(
            ContactsContract.CommonDataKinds.Email.CONTENT_URI,
            arrayOf(ContactsContract.CommonDataKinds.Email.ADDRESS),
            "${ContactsContract.CommonDataKinds.Email.CONTACT_ID} = ?", arrayOf(id.toString()), null,
        )?.use { c -> while (c.moveToNext()) c.getString(0)?.takeIf { it.isNotBlank() }?.let { if (it !in emails) emails += it } }
        var birthday: String? = null
        resolver.query(
            ContactsContract.Data.CONTENT_URI,
            arrayOf(ContactsContract.CommonDataKinds.Event.START_DATE),
            "${ContactsContract.Data.CONTACT_ID} = ? AND ${ContactsContract.Data.MIMETYPE} = ? AND ${ContactsContract.CommonDataKinds.Event.TYPE} = ?",
            arrayOf(
                id.toString(),
                ContactsContract.CommonDataKinds.Event.CONTENT_ITEM_TYPE,
                ContactsContract.CommonDataKinds.Event.TYPE_BIRTHDAY.toString(),
            ),
            null,
        )?.use { c -> if (c.moveToFirst()) birthday = c.getString(0) }
        return PhoneContact(id, name, dedupeNumbers(numbers), emails, birthday)
    }
}

private fun relationOf(type: Int): Relation = when (type) {
    ContactsContract.CommonDataKinds.Relation.TYPE_MOTHER -> Relation.MOTHER
    ContactsContract.CommonDataKinds.Relation.TYPE_FATHER -> Relation.FATHER
    ContactsContract.CommonDataKinds.Relation.TYPE_PARENT -> Relation.PARENT
    ContactsContract.CommonDataKinds.Relation.TYPE_BROTHER -> Relation.BROTHER
    ContactsContract.CommonDataKinds.Relation.TYPE_SISTER -> Relation.SISTER
    ContactsContract.CommonDataKinds.Relation.TYPE_SPOUSE -> Relation.SPOUSE
    ContactsContract.CommonDataKinds.Relation.TYPE_PARTNER -> Relation.PARTNER
    ContactsContract.CommonDataKinds.Relation.TYPE_DOMESTIC_PARTNER -> Relation.DOMESTIC_PARTNER
    ContactsContract.CommonDataKinds.Relation.TYPE_CHILD -> Relation.CHILD
    ContactsContract.CommonDataKinds.Relation.TYPE_FRIEND -> Relation.FRIEND
    ContactsContract.CommonDataKinds.Relation.TYPE_RELATIVE -> Relation.RELATIVE
    ContactsContract.CommonDataKinds.Relation.TYPE_MANAGER -> Relation.MANAGER
    ContactsContract.CommonDataKinds.Relation.TYPE_ASSISTANT -> Relation.ASSISTANT
    ContactsContract.CommonDataKinds.Relation.TYPE_REFERRED_BY -> Relation.REFERRED_BY
    else -> Relation.CUSTOM
}

/** Esito della risoluzione di «to» (nome o numero) per SMS e chiamate. */
private sealed class Recipient {
    /** [label] of the number picked, and how many the contact has (SPEC §82: say which one). */
    data class Ok(val name: String?, val number: String, val label: String? = null, val count: Int = 1) : Recipient()
    data class Fail(val result: DeviceToolResult) : Recipient()
}

private fun contactJson(c: PhoneContact) = buildJsonObject {
    put("name", c.name)
    putJsonArray("numbers") {
        c.numbers.forEach { n -> addJsonObject { put("number", n.number); n.label?.let { put("label", it) } } }
    }
    if (c.emails.isNotEmpty()) putJsonArray("emails") { c.emails.forEach { add(JsonPrimitive(it)) } }
    c.birthday?.let { put("birthday", it) }
}

private fun ambiguous(query: String, list: List<PhoneContact>): DeviceToolResult {
    // Nel testo dell'errore (l'unica cosa che il modello legge) i nomi E i numeri,
    // così può chiedere «Bob Rossi o Bob Bianchi?».
    val names = list.joinToString("; ") { c -> c.name + (pickNumber(c.numbers)?.let { " (${it.number})" } ?: "") }
    return DeviceErrors.result(
        DeviceErrors.AMBIGUOUS,
        "più contatti per «$query»: $names. Chiedi all'utente quale.",
        extra = buildJsonObject { putJsonArray("candidates") { list.forEach { add(contactJson(it)) } } },
    )
}

/** Nome o numero → numero da usare. Controlla il permesso della rubrica solo se serve. */
private suspend fun resolveRecipient(context: Context, to: String): Recipient = withContext(Dispatchers.IO) {
    if (PhoneNumbers.looksLikeNumber(to)) return@withContext Recipient.Ok(null, PhoneNumbers.clean(to))
    if (!DeviceAccess.granted(context, DevicePermission.CONTACTS)) {
        return@withContext Recipient.Fail(DeviceErrors.permissionRequired(DevicePermission.CONTACTS))
    }
    val reader = ContactsReader(context)
    when (val r = ContactMatcher.resolve(to, reader.candidates())) {
        ContactResolution.NotFound -> Recipient.Fail(
            DeviceErrors.result(DeviceErrors.NOT_FOUND, "nessun contatto «$to» in rubrica. Chiedi il numero o il nome completo."),
        )
        is ContactResolution.Ambiguous -> Recipient.Fail(
            ambiguous(to, r.candidates.map { reader.details(it.id.toLong(), it.name) }),
        )
        is ContactResolution.Found -> {
            val c = reader.details(r.contact.id.toLong(), r.contact.name)
            val n = pickNumber(c.numbers)
                ?: return@withContext Recipient.Fail(
                    DeviceErrors.result(DeviceErrors.NOT_FOUND, "${c.name} non ha un numero di telefono in rubrica."),
                )
            // several numbers: the default, else the mobile, else the first (pickNumber) — and the card says which
            Recipient.Ok(c.name, n.number, n.label ?: if (n.mobile) "cellulare" else null, dedupeNumbers(c.numbers).size)
        }
    }
}

private fun who(r: Recipient.Ok): String = when {
    r.name == null -> r.number
    r.count > 1 && !r.label.isNullOrBlank() -> "${r.name} (${r.label.lowercase()}, ${r.number})"
    else -> "${r.name} (${r.number})"
}

/** «su WhatsApp» in the confirmation when the request named the channel (SPEC §189.31). */
internal fun viaLabel(via: String?): String = when (via) {
    "whatsapp" -> " su WhatsApp"
    "whatsapp_business" -> " su WhatsApp Business"
    "whatsapp_clone" -> " sul secondo WhatsApp"
    "cell" -> " con il telefono"
    else -> ""
}

/** What the spoken confirmation needs to say which number (SPEC §82). */
private fun numberArgs(r: Recipient.Ok): Map<String, JsonPrimitive> = buildMap {
    put("number", JsonPrimitive(r.number))
    put("name", JsonPrimitive(r.name ?: r.number))
    if (r.count > 1) {
        put("numbers_count", JsonPrimitive(r.count.toString()))
        r.label?.takeIf { it.isNotBlank() }?.let { put("number_label", JsonPrimitive(it)) }
    }
}

class ContactsSearchTool(private val context: Context) : DefinedTool(PhoneTools.CONTACTS_SEARCH) {
    override suspend fun execute(args: JsonObject): DeviceToolResult = withContext(Dispatchers.IO) {
        val q = args.string("query")?.trim()?.takeIf { it.isNotEmpty() } ?: return@withContext DeviceErrors.invalid("query mancante")
        if (!DeviceAccess.granted(context, DevicePermission.CONTACTS)) {
            return@withContext DeviceErrors.permissionRequired(DevicePermission.CONTACTS)
        }
        val reader = ContactsReader(context)
        val all = reader.candidates()
        val hits: List<ContactCandidate> = if (PhoneNumbers.looksLikeNumber(q)) {
            all.filter { c -> reader.details(c.id.toLong(), c.name).numbers.any { PhoneNumbers.same(it.number, q) } }.take(5)
        } else {
            all.map { it to ContactMatcher.score(q, it) }.filter { it.second > 0 }
                .sortedByDescending { it.second }.take(5).map { it.first }
        }
        if (hits.isEmpty()) return@withContext DeviceErrors.result(DeviceErrors.NOT_FOUND, "nessun contatto per «$q».")
        DeviceToolResult.ok(buildJsonObject {
            putJsonArray("contacts") { hits.forEach { add(contactJson(reader.details(it.id.toLong(), it.name))) } }
        })
    }
}

class SendSmsTool(private val context: Context) : DefinedTool(PhoneTools.SEND_SMS) {
    override suspend fun prepare(args: JsonObject): Prepared {
        val to = args.string("to")?.trim()?.takeIf { it.isNotEmpty() } ?: return Prepared.Done(DeviceErrors.invalid("to mancante"))
        if (args.string("text").isNullOrBlank()) return Prepared.Done(DeviceErrors.invalid("text mancante"))
        if (!DeviceAccess.granted(context, DevicePermission.SMS)) return Prepared.Done(DeviceErrors.permissionRequired(DevicePermission.SMS))
        return when (val r = resolveRecipient(context, to)) {
            is Recipient.Fail -> Prepared.Done(r.result)
            is Recipient.Ok -> Prepared.Ready(
                JsonObject(args + numberArgs(r)),
                // Il testo NON va qui: la scheda lo mostra in un campo modificabile.
                "SMS a ${who(r)}",
            )
        }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val number = args.string("number") ?: return DeviceErrors.invalid("numero non risolto")
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) {
            return DeviceErrors.permissionRequired(DevicePermission.SMS)
        }
        val text = args.string("text")?.takeIf { it.isNotBlank() } ?: return DeviceErrors.invalid("text mancante")
        // Doppia SIM: l'abbonamento SMS predefinito di sistema (sul telefono di prova: quello scelto in Impostazioni → SIM).
        val subId = SubscriptionManager.getDefaultSmsSubscriptionId()
        val base = context.getSystemService(SmsManager::class.java) ?: return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "SMS non disponibili")
        val sms = if (subId != SubscriptionManager.INVALID_SUBSCRIPTION_ID) base.createForSubscriptionId(subId) else base
        val parts = sms.divideMessage(text)
        val action = "io.github.enricof64.eri.SMS_SENT." + System.nanoTime()
        val sent = PendingIntent.getBroadcast(
            context, 0, Intent(action).setPackage(context.packageName), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_ONE_SHOT,
        )
        // Si aspetta l'esito della radio (fino a 20 s): «inviato» deve voler dire inviato.
        val code = withTimeoutOrNull(20_000) {
            suspendCancellableCoroutine<Int> { cont ->
                val receiver = object : BroadcastReceiver() {
                    override fun onReceive(c: Context, i: Intent) {
                        runCatching { context.unregisterReceiver(this) }
                        if (cont.isActive) cont.resume(resultCode)
                    }
                }
                ContextCompat.registerReceiver(context, receiver, IntentFilter(action), ContextCompat.RECEIVER_NOT_EXPORTED)
                cont.invokeOnCancellation { runCatching { context.unregisterReceiver(receiver) } }
                try {
                    if (parts.size > 1) {
                        // Solo l'ultima parte porta l'avviso: arriva quando il messaggio intero è partito.
                        val intents = ArrayList<PendingIntent?>(parts.map { null }).also { it[it.lastIndex] = sent }
                        sms.sendMultipartTextMessage(number, null, parts, intents, null)
                    } else {
                        sms.sendTextMessage(number, null, text, sent, null)
                    }
                } catch (e: Exception) {
                    runCatching { context.unregisterReceiver(receiver) }
                    if (cont.isActive) cont.resume(-999)
                }
            }
        }
        val to = args.string("name") ?: number
        return when (code) {
            null -> DeviceToolResult.ok("SMS a $to consegnato alla rete, esito non ancora confermato")
            android.app.Activity.RESULT_OK -> DeviceToolResult.ok("SMS inviato a $to")
            -999 -> DeviceErrors.result(DeviceErrors.UNAVAILABLE, "invio SMS rifiutato dal sistema")
            else -> DeviceErrors.result(DeviceErrors.UNAVAILABLE, "SMS a $to non inviato (errore radio $code)")
        }
    }
}

/**
 * [phonePackage] (SPEC §189.31): ERI Telefono of the same build type; when installed the call
 * goes through it (the contact's channel and SIM), else ACTION_CALL as before.
 */
class CallTool(private val context: Context, private val phonePackage: String? = null) : DefinedTool(PhoneTools.CALL) {
    /** Through ERI Telefono; null = not installed or no answer (then the caller decides). */
    suspend fun viaPhoneApp(args: JsonObject): DeviceToolResult? {
        val number = args.string("number") ?: return null
        val a = PhoneHandoff.place(context, phonePackage, number, args.string("via")) ?: return null
        val to = args.string("name") ?: number
        return if (a.placed) DeviceToolResult.ok("chiamata a $to avviata: ${a.text}")
        else DeviceErrors.result(DeviceErrors.UNAVAILABLE, "chiamata a $to non avviata: ${a.text}")
    }

    override suspend fun prepare(args: JsonObject): Prepared {
        val to = args.string("to")?.trim()?.takeIf { it.isNotEmpty() } ?: return Prepared.Done(DeviceErrors.invalid("to mancante"))
        if (!DeviceAccess.granted(context, DevicePermission.PHONE)) return Prepared.Done(DeviceErrors.permissionRequired(DevicePermission.PHONE))
        return when (val r = resolveRecipient(context, to)) {
            is Recipient.Fail -> Prepared.Done(r.result)
            is Recipient.Ok -> Prepared.Ready(
                JsonObject(args + numberArgs(r)),
                "Chiamo ${who(r)}${viaLabel(args.string("via"))}?",
            )
        }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val number = args.string("number") ?: return DeviceErrors.invalid("numero non risolto")
        viaPhoneApp(args)?.let { return it }
        // without ERI Telefono only the phone's own calls: never a silent switch of channel
        if (args.string("via")?.startsWith("whatsapp") == true) {
            return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "le chiamate WhatsApp passano da ERI Telefono, non installato: proponi una chiamata normale")
        }
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            return DeviceErrors.permissionRequired(DevicePermission.PHONE)
        }
        // ACTION_CALL (non DIAL): la conferma c'è già stata nella scheda di ERI.
        val intent = Intent(Intent.ACTION_CALL, Uri.fromParts("tel", number, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return try {
            context.startActivity(intent)
            DeviceToolResult.ok("chiamata a ${args.string("name") ?: number} avviata")
        } catch (e: SecurityException) {
            DeviceErrors.permissionRequired(DevicePermission.PHONE)
        } catch (e: android.content.ActivityNotFoundException) {
            DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessuna app per le chiamate")
        }
    }
}
