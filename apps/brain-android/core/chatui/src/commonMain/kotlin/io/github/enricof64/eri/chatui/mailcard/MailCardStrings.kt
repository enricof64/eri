// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.mailcard

/**
 * Every word of the email card. The card is drawn by [MailCardView] from these, so it does not touch
 * the module's string resources (the host passes the right language: [english] or [italian] by
 * default, or its own from `composeResources`). Texts mirror the web card's `tab.chat.mail.*`.
 */
data class MailCardStrings(
    val title: String, val from: String, val to: String, val cc: String, val addCc: String, val addAddress: String,
    val remove: (String) -> String, val subject: String, val body: String,
    val undoEdit: String, val redoEdit: String, val copy: String, val copied: String,
    val help: String, val helpHint: String, val helpGo: String,
    val presetShorter: String, val presetFormal: String, val presetEnglish: String,
    val send: String, val sendMenu: String, val sendNow: String, val saveDraft: String,
    val sending: (Int) -> String, val sendingNote: String, val undoSend: String,
    val sent: String, val tooLate: String, val undone: String, val failed: String, val unknown: String, val saved: String,
    val warnNew: String, val warnExternal: String, val warnSummary: String,
    val stateLabel: (MailCardPhase) -> String,
    val problem: (MailProblem) -> String,
    val invalidAddress: String, val tooManyRecipients: String,
    /** The errors of the card's calls, short and in the person's language (the server's text is never shown). */
    val errPerson: String, val errRate: String, val errOffline: String, val errGone: String, val errGeneric: String,
    val loading: String, val retry: String,
    // SPEC §865: the window is over and the message is leaving; an address typed but never confirmed
    val dispatching: String, val dispatchingNote: String, val pendingAddress: (String) -> String,
    // SPEC §865: attachments
    val attachTitle: String, val attachCount: (Int) -> String, val attachOpen: (String) -> String,
    val attachRemove: (String) -> String, val attachRestore: (String) -> String, val attachPutBack: String,
    val attachRemoved: String, val attachClose: String, val attachNoPreview: String,
    val attachSource: (String) -> String, val attachProblem: (String) -> String,
    val errAttach: String,
) {
    /** A short message for a failed call: by status/code, never the raw text of the server or the exception. */
    fun errorOf(e: Throwable): String {
        val api = e as? io.github.enricof64.eri.shared.net.BrainApiException ?: return errGeneric
        return when {
            api.isNetwork -> errOffline
            api.code == "mail.person_only" || api.status == 403 || api.status == 401 -> errPerson
            api.code == "mail.rate" || api.status == 429 -> errRate
            api.code.startsWith("mail.attach") -> errAttach
            api.status == 404 || api.status == 410 -> errGone
            else -> errGeneric
        }
    }

    companion object {
        /** The language of the UI: Italian for `it`, English otherwise. */
        fun forLanguage(lang: String): MailCardStrings = if (lang.lowercase().startsWith("it")) italian() else english()

        fun english() = MailCardStrings(
            title = "Email draft", from = "From", to = "To", cc = "Cc", addCc = "Add Cc", addAddress = "Add an address…",
            remove = { "Remove $it" }, subject = "Subject", body = "Message",
            undoEdit = "Undo change", redoEdit = "Redo change", copy = "Copy", copied = "Copied",
            help = "Help me write", helpHint = "e.g. warmer, add the date…", helpGo = "Rewrite",
            presetShorter = "Shorter", presetFormal = "More formal", presetEnglish = "Translate to English",
            send = "Send", sendMenu = "More ways to send", sendNow = "Send now", saveDraft = "Save to drafts",
            sending = { "Sending in $it s" }, sendingNote = "It leaves when the countdown ends. After that it cannot be recalled.",
            undoSend = "Undo", sent = "Sent. It cannot be recalled.", tooLate = "Too late to undo: it is already on its way.",
            undone = "Cancelled: nothing was sent. You can edit it and send again.", failed = "Not sent.",
            unknown = "Not confirmed: it may have gone out. Check the Sent folder and do not send it again.",
            saved = "Saved to your Drafts folder.",
            warnNew = "New recipient", warnExternal = "Outside your domain",
            warnSummary = "Check the addresses marked ! — they are new or outside your own domain.",
            stateLabel = {
                when (it) {
                    MailCardPhase.DRAFT -> "Draft"; MailCardPhase.SENDING -> "Sending"; MailCardPhase.DISPATCHING -> "Sending now"; MailCardPhase.SENT -> "Sent"
                    MailCardPhase.UNDONE -> "Cancelled"; MailCardPhase.FAILED -> "Not sent"; MailCardPhase.UNKNOWN -> "Unconfirmed"
                }
            },
            problem = {
                when (it) {
                    MailProblem.RECIPIENT -> "Add at least one recipient."; MailProblem.TOO_MANY -> "Too many recipients."
                    MailProblem.BODY -> "The message is empty."; MailProblem.BODY_LONG -> "The message is too long."
                    MailProblem.SUBJECT -> "The subject is not valid."; MailProblem.MAILBOX -> "That mailbox is not yours."
                    MailProblem.ATTACH_SIZE -> "The attachments are over the size limit. Remove one."
                    MailProblem.ATTACH_COUNT -> "Too many attachments. Remove one."
                    MailProblem.ATTACH_GONE -> "A file is no longer available. Remove it, or ask ERI to attach it again."
                }
            },
            invalidAddress = "That is not a valid address.", tooManyRecipients = "Too many recipients.",
            errPerson = "Only you, signed in on this device, can send from your mailbox.",
            errRate = "Too many emails in a short time. Try again in a minute.",
            errOffline = "No connection. Check this draft before sending it again.",
            errGone = "This draft is no longer available. Ask ERI to prepare it again.",
            errGeneric = "Something went wrong. Check this draft before sending it again.",
            loading = "Loading the draft…", retry = "Retry",
            dispatching = "Handing it to the mail server…", dispatchingNote = "It can no longer be undone.",
            pendingAddress = { "Finish or remove the address you typed: $it" },
            attachTitle = "Attachments", attachCount = { "$it attached" }, attachOpen = { "Preview $it" },
            attachRemove = { "Remove $it from the message" }, attachRestore = { "Put $it back" }, attachPutBack = "Put back",
            attachRemoved = "removed", attachClose = "Close", attachNoPreview = "No preview is available for this file.",
            attachSource = {
                when (it) {
                    "nextcloud" -> "Nextcloud"; "attachment" -> "attached to this chat"; "paperless" -> "Paperless"
                    "artifact" -> "made by ERI"; else -> "file"
                }
            },
            attachProblem = {
                when (it) {
                    "gone" -> "No longer available"; "changed" -> "Changed since the preview"; "blocked" -> "Blocked by the safety scan"
                    "nobrain" -> "Marked private: ERI does not send it"; "unreadable" -> "Cannot be read"; "too_large" -> "Too big"
                    else -> ""
                }
            },
            errAttach = "The attachments could not be sent. Remove the one with a warning and try again.",
        )

        fun italian() = MailCardStrings(
            title = "Bozza email", from = "Da", to = "A", cc = "Cc", addCc = "Aggiungi Cc", addAddress = "Aggiungi un indirizzo…",
            remove = { "Rimuovi $it" }, subject = "Oggetto", body = "Messaggio",
            undoEdit = "Annulla modifica", redoEdit = "Ripeti modifica", copy = "Copia", copied = "Copiato",
            help = "Aiutami a scrivere", helpHint = "es. più cordiale, aggiungi la data…", helpGo = "Riscrivi",
            presetShorter = "Più corta", presetFormal = "Più formale", presetEnglish = "Traduci in inglese",
            send = "Invia", sendMenu = "Altri modi di inviare", sendNow = "Invia ora", saveDraft = "Salva in bozze",
            sending = { "Invio tra $it s" }, sendingNote = "Parte quando finisce il conto alla rovescia. Dopo non si può più richiamare.",
            undoSend = "Annulla", sent = "Inviata. Non si può più richiamare.", tooLate = "Troppo tardi per annullare: è già partita.",
            undone = "Annullata: non è partito niente. Puoi modificarla e inviarla di nuovo.", failed = "Non inviata.",
            unknown = "Non confermata: potrebbe essere partita. Controlla la cartella Inviata e non rimandarla.",
            saved = "Salvata nella cartella Bozze.",
            warnNew = "Destinatario nuovo", warnExternal = "Fuori dal tuo dominio",
            warnSummary = "Controlla gli indirizzi segnati con ! — sono nuovi o fuori dal tuo dominio.",
            stateLabel = {
                when (it) {
                    MailCardPhase.DRAFT -> "Bozza"; MailCardPhase.SENDING -> "In invio"; MailCardPhase.DISPATCHING -> "Invio in corso"; MailCardPhase.SENT -> "Inviata"
                    MailCardPhase.UNDONE -> "Annullata"; MailCardPhase.FAILED -> "Non inviata"; MailCardPhase.UNKNOWN -> "Non confermata"
                }
            },
            problem = {
                when (it) {
                    MailProblem.RECIPIENT -> "Aggiungi almeno un destinatario."; MailProblem.TOO_MANY -> "Troppi destinatari."
                    MailProblem.BODY -> "Il messaggio è vuoto."; MailProblem.BODY_LONG -> "Il messaggio è troppo lungo."
                    MailProblem.SUBJECT -> "L'oggetto non è valido."; MailProblem.MAILBOX -> "Quella casella non è tua."
                    MailProblem.ATTACH_SIZE -> "Gli allegati superano il limite di dimensione. Togline uno."
                    MailProblem.ATTACH_COUNT -> "Troppi allegati. Togline uno."
                    MailProblem.ATTACH_GONE -> "Un file non è più disponibile. Toglilo, o chiedi a ERI di allegarlo di nuovo."
                }
            },
            invalidAddress = "Indirizzo non valido.", tooManyRecipients = "Troppi destinatari.",
            errPerson = "Solo tu, con l'accesso su questo dispositivo, puoi inviare dalla tua casella.",
            errRate = "Troppe email in poco tempo. Riprova tra un minuto.",
            errOffline = "Nessuna connessione. Controlla questa bozza prima di inviarla di nuovo.",
            errGone = "Questa bozza non è più disponibile. Chiedi a ERI di prepararla di nuovo.",
            errGeneric = "Qualcosa è andato storto. Controlla questa bozza prima di inviarla di nuovo.",
            loading = "Carico la bozza…", retry = "Riprova",
            dispatching = "La consegno al server di posta…", dispatchingNote = "Ormai non si può più annullare.",
            pendingAddress = { "Completa o togli l'indirizzo che hai scritto: $it" },
            attachTitle = "Allegati", attachCount = { "$it allegati" }, attachOpen = { "Anteprima di $it" },
            attachRemove = { "Togli $it dal messaggio" }, attachRestore = { "Rimetti $it" }, attachPutBack = "Rimetti",
            attachRemoved = "tolto", attachClose = "Chiudi", attachNoPreview = "Per questo file non c'è un'anteprima.",
            attachSource = {
                when (it) {
                    "nextcloud" -> "Nextcloud"; "attachment" -> "allegato a questa chat"; "paperless" -> "Paperless"
                    "artifact" -> "creato da ERI"; else -> "file"
                }
            },
            attachProblem = {
                when (it) {
                    "gone" -> "Non più disponibile"; "changed" -> "Cambiato dopo l'anteprima"; "blocked" -> "Bloccato dal controllo di sicurezza"
                    "nobrain" -> "Segnato come privato: ERI non lo invia"; "unreadable" -> "Non si riesce a leggere"; "too_large" -> "Troppo grande"
                    else -> ""
                }
            },
            errAttach = "Non è stato possibile inviare gli allegati. Togli quello con l'avviso e riprova.",
        )
    }
}
