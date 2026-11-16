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
) {
    companion object {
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
                    MailCardPhase.DRAFT -> "Draft"; MailCardPhase.SENDING -> "Sending"; MailCardPhase.SENT -> "Sent"
                    MailCardPhase.UNDONE -> "Cancelled"; MailCardPhase.FAILED -> "Not sent"; MailCardPhase.UNKNOWN -> "Unconfirmed"
                }
            },
            problem = {
                when (it) {
                    MailProblem.RECIPIENT -> "Add at least one recipient."; MailProblem.TOO_MANY -> "Too many recipients."
                    MailProblem.BODY -> "The message is empty."; MailProblem.BODY_LONG -> "The message is too long."
                    MailProblem.SUBJECT -> "The subject is not valid."; MailProblem.MAILBOX -> "That mailbox is not yours."
                }
            },
            invalidAddress = "That is not a valid address.", tooManyRecipients = "Too many recipients.",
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
                    MailCardPhase.DRAFT -> "Bozza"; MailCardPhase.SENDING -> "In invio"; MailCardPhase.SENT -> "Inviata"
                    MailCardPhase.UNDONE -> "Annullata"; MailCardPhase.FAILED -> "Non inviata"; MailCardPhase.UNKNOWN -> "Non confermata"
                }
            },
            problem = {
                when (it) {
                    MailProblem.RECIPIENT -> "Aggiungi almeno un destinatario."; MailProblem.TOO_MANY -> "Troppi destinatari."
                    MailProblem.BODY -> "Il messaggio è vuoto."; MailProblem.BODY_LONG -> "Il messaggio è troppo lungo."
                    MailProblem.SUBJECT -> "L'oggetto non è valido."; MailProblem.MAILBOX -> "Quella casella non è tua."
                }
            },
            invalidAddress = "Indirizzo non valido.", tooManyRecipients = "Troppi destinatari.",
        )
    }
}
