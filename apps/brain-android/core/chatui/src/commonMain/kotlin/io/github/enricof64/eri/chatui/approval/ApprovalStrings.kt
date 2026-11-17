package io.github.enricof64.eri.chatui.approval

import io.github.enricof64.eri.chat.conversation.GroupCallError

/**
 * The words of the grouped approval card (SPEC §312), en/it, mirroring the web's `tab.chat.approval.batch.*`. Like the
 * email card, the host passes the language ([forLanguage]) so Android does not need this module's string resources.
 */
data class ApprovalStrings(
    val summary: (n: Int, title: String) -> String,
    val summaryNoTitle: (n: Int, agent: String) -> String,
    val summaryPlain: (n: Int) -> String,
    val showAll: (Int) -> String,
    val hide: String,
    val approve: (Int) -> String,
    val denyAll: String,
    val denyItem: String,
    val selectAll: String,
    val selectNone: String,
    val risk: String,
    val confirmTitle: (Int) -> String,
    val confirmApprove: (Int) -> String,
    val cancel: String,
    val resultApproved: (Int) -> String,
    val resultDenied: (Int) -> String,
    val resultExpired: (Int) -> String,
    val resultAlready: (Int) -> String,
    val resultError: (Int) -> String,
    val resultTitle: String,
    val dismiss: String,
    val sending: String,
    val itemResult: (String) -> String,
    /** The text of an item error code (`not_found`, `changed`, … or the generic one). */
    val itemError: (String) -> String,
    val callError: (GroupCallError) -> String,
    val label: String,
    val selectItem: (String) -> String,
    // a single card (iOS draws it here; Android has its own)
    val cardLabel: String,
    val approveOne: String,
    val denyOne: String,
    val onPhone: String,
    val expiresIn: (String) -> String,
    val unlockReason: (String) -> String,
    val noLock: String,
    val unlockFailed: String,
    /** The state of a decided card (approved: running…, denied, expired…). */
    val cardState: (String) -> String,
) {
    companion object {
        fun forLanguage(lang: String): ApprovalStrings = if (lang.lowercase().startsWith("it")) italian() else english()

        fun english() = ApprovalStrings(
            summary = { n, t -> "$n requests: $t" }, summaryNoTitle = { n, a -> "$n requests from $a" }, summaryPlain = { n -> "$n requests" },
            showAll = { "Show all $it" }, hide = "Hide the list",
            approve = { "Approve selected ($it)" }, denyAll = "Deny all", denyItem = "Deny",
            selectAll = "Select all", selectNone = "Select none", risk = "Higher risk: check this one",
            confirmTitle = { "Approve these $it requests?" }, confirmApprove = { "Approve $it" }, cancel = "Cancel",
            resultApproved = { "$it approved" }, resultDenied = { "$it denied" }, resultExpired = { "$it expired" },
            resultAlready = { "$it already decided" }, resultError = { "$it not applied" },
            resultTitle = "Decision on the group", dismiss = "Dismiss", sending = "Sending…",
            itemResult = { when (it) { "approved" -> "Approved"; "denied" -> "Denied"; "expired" -> "Expired"; else -> "Already decided" } },
            itemError = { when (it) {
                "not_found" -> "Not found"
                "not_in_group" -> "Not part of this group"
                "no_batch" -> "Needs its own confirmation"
                "changed" -> "The request changed: check it again"
                "individual_confirmation_required" -> "Tick it yourself to approve this higher-risk item"
                "nonce" -> "Not authorised"
                else -> "Could not be applied"
            } },
            callError = { when (it) {
                GroupCallError.RATE -> "Too many decisions in a minute: wait a little and try again."
                GroupCallError.TOO_BIG -> "Too many requests in one go: decide fewer."
                GroupCallError.OFFLINE -> "Server unreachable: nothing was decided. Try again."
                GroupCallError.FORBIDDEN -> "This profile cannot approve actions."
                GroupCallError.GENERIC -> "Could not send the decision: nothing was decided. Try again."
            } },
            label = "Approval requests", selectItem = { "Select $it" },
            cardLabel = "Approval request", approveOne = "Approve", denyOne = "Deny", onPhone = "Approve on the phone",
            expiresIn = { "expires in $it" }, unlockReason = { "Approve: $it" },
            noLock = "This phone has no passcode or biometrics to confirm with: set one to approve here.",
            unlockFailed = "Not unlocked: nothing was approved.",
            cardState = { when (it) {
                "approved" -> "Approved: running…"; "executed" -> "Done"; "failed" -> "Failed"; "denied" -> "Denied: nothing was run"
                "expired" -> "Expired: nothing was run"; "cancelled" -> "Cancelled"; else -> "Waiting for your answer"
            } },
        )

        fun italian() = ApprovalStrings(
            summary = { n, t -> "$n richieste: $t" }, summaryNoTitle = { n, a -> "$n richieste da $a" }, summaryPlain = { n -> "$n richieste" },
            showAll = { "Mostra tutte e $it" }, hide = "Nascondi l'elenco",
            approve = { "Approva le selezionate ($it)" }, denyAll = "Nega tutte", denyItem = "Nega",
            selectAll = "Seleziona tutte", selectNone = "Deseleziona", risk = "Rischio più alto: controllala",
            confirmTitle = { "Approvare queste $it richieste?" }, confirmApprove = { "Approva $it" }, cancel = "Annulla",
            resultApproved = { "$it approvate" }, resultDenied = { "$it negate" }, resultExpired = { "$it scadute" },
            resultAlready = { "$it già decise" }, resultError = { "$it non applicate" },
            resultTitle = "Decisione sul gruppo", dismiss = "Chiudi", sending = "Invio…",
            itemResult = { when (it) { "approved" -> "Approvata"; "denied" -> "Negata"; "expired" -> "Scaduta"; else -> "Già decisa" } },
            itemError = { when (it) {
                "not_found" -> "Non trovata"
                "not_in_group" -> "Non fa parte di questo gruppo"
                "no_batch" -> "Richiede una conferma a parte"
                "changed" -> "La richiesta è cambiata: ricontrollala"
                "individual_confirmation_required" -> "Spuntala tu per approvare questa voce a rischio più alto"
                "nonce" -> "Non autorizzata"
                else -> "Non è stato possibile applicarla"
            } },
            callError = { when (it) {
                GroupCallError.RATE -> "Troppe decisioni in un minuto: aspetta un po' e riprova."
                GroupCallError.TOO_BIG -> "Troppe richieste in una volta: decidine meno."
                GroupCallError.OFFLINE -> "Server irraggiungibile: non è stato deciso nulla. Riprova."
                GroupCallError.FORBIDDEN -> "Questo profilo non può approvare azioni."
                GroupCallError.GENERIC -> "Non è stato possibile inviare la decisione: non è stato deciso nulla. Riprova."
            } },
            label = "Richieste di approvazione", selectItem = { "Seleziona $it" },
            cardLabel = "Richiesta di approvazione", approveOne = "Approva", denyOne = "Nega", onPhone = "Approva sul telefono",
            expiresIn = { "scade tra $it" }, unlockReason = { "Approva: $it" },
            noLock = "Questo telefono non ha codice o biometria per confermare: impostane uno per approvare da qui.",
            unlockFailed = "Non sbloccato: non è stato approvato nulla.",
            cardState = { when (it) {
                "approved" -> "Approvata: in esecuzione…"; "executed" -> "Eseguita"; "failed" -> "Non riuscita"; "denied" -> "Negata: non è stato eseguito nulla"
                "expired" -> "Scaduta: non è stato eseguito nulla"; "cancelled" -> "Annullata"; else -> "In attesa della tua risposta"
            } },
        )
    }
}
