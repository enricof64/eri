// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.util.Locale

/** The words of the Mac shell around the shared screens (those are Compose resources, en + it). */
class MacTexts(
    val title: String, val subtitle: String, val serverAddress: String, val filesAddress: String, val token: String,
    val connect: String, val demo: String, val notConfigured: String, val signOut: String, val leaveDemo: String,
    val files: String, val folders: String,
    val foldersTitle: String, val foldersIntro: String, val noFolders: String, val addFolder: String, val space: String, val chooseFolder: String,
    val caFile: String, val needsDeviceToken: String,
    val adopt: String, val add: String, val cancel: String, val remove: String, val syncNow: String, val demoNoSync: String, val engineMissing: String,
    val state: Map<String, String>, val lastInStep: String, val never: String, val needsYou: String, val blockedFiles: String, val waitingForYou: String, val release: String,
    val keepWhenClosed: String, val keepWhenClosedHint: String, val localFolderOpen: String, val agentFailed: String,
    val plainHttpRefused: String,
) {
    companion object {
        fun forLocale(l: Locale = Locale.getDefault()) = if (l.language == "it") ITALIAN else ENGLISH

        val ENGLISH = MacTexts(
            "ERI Files", "Your files on your own server, and the folders of this Mac kept in step with it.",
            "Server address", "Files address (only if it differs)", "Token", "Connect", "Try the demo with invented files",
            "This account has no usable files address.", "Sign out", "Leave the demo", "Files", "Folders",
            "Folders on this Mac", "A folder here and a space on the server stay the same: what you save appears there, what is saved there appears here. Nothing is deleted on a guess.",
            "No folder is kept in step yet.", "Keep a folder in step", "Space", "Choose the folder",
            "Certificate authority file (PEM), only for a server with a private certificate",
            "Keeping folders in step needs a device token (it starts with erif_), not the ERI token.",
            "The files already in the folder are mine (first sync)", "Add", "Cancel", "Stop keeping in step", "Sync now",
            "The demo has no folders to sync.", "The sync engine (eri-sync) was not found next to the app.",
            mapOf(
                "never" to "Not started", "syncing" to "Syncing", "idle" to "In step", "waiting" to "Work left", "offline" to "Offline: your changes are kept",
                "revoked" to "No longer shared with this Mac", "root_missing" to "The folder is missing: nothing was changed", "needs_confirmation" to "A large deletion waits for you",
                "disk_full" to "The disk is full",
            ),
            "Last in step", "never", "Needs you", "Not synced", "Waiting for a decision", "Upload it",
            "Keep in step when the app is closed", "A login item of yours: it starts at login and runs eri-sync for this folder. Turn it off to stop it.",
            "Show in Finder", "The login item could not be changed.",
            "A plain http:// address is only allowed for this Mac itself. Use an https:// address, so the token does not cross the network in the clear.",
        )

        val ITALIAN = MacTexts(
            "ERI Files", "I tuoi file sul tuo server, e le cartelle di questo Mac tenute allineate.",
            "Indirizzo del server", "Indirizzo dei file (solo se diverso)", "Token", "Collega", "Prova la demo con file inventati",
            "Questo account non ha un indirizzo dei file utilizzabile.", "Esci", "Esci dalla demo", "File", "Cartelle",
            "Cartelle su questo Mac", "Una cartella qui e uno spazio sul server restano uguali: ciò che salvi compare di là, ciò che si salva di là compare qui. Niente si cancella a sentimento.",
            "Nessuna cartella è ancora allineata.", "Allinea una cartella", "Spazio", "Scegli la cartella",
            "File dell'autorità di certificazione (PEM), solo per un server con certificato privato",
            "Per allineare le cartelle serve un token del dispositivo (inizia con erif_), non il token ERI.",
            "I file già presenti nella cartella sono miei (prima sincronizzazione)", "Aggiungi", "Annulla", "Smetti di allineare", "Sincronizza ora",
            "La demo non ha cartelle da sincronizzare.", "Il motore di sincronizzazione (eri-sync) non è accanto all'app.",
            mapOf(
                "never" to "Non avviata", "syncing" to "Sincronizzazione", "idle" to "Allineata", "waiting" to "Lavoro in sospeso", "offline" to "Offline: le modifiche restano",
                "revoked" to "Non più condivisa con questo Mac", "root_missing" to "La cartella manca: non è stato toccato nulla", "needs_confirmation" to "Una cancellazione grande aspetta te",
                "disk_full" to "Il disco è pieno",
            ),
            "Ultima volta allineata", "mai", "Serve te", "Non sincronizzati", "In attesa di una decisione", "Caricalo",
            "Tieni allineata anche ad app chiusa", "Un elemento di login tuo: parte all'accesso ed esegue eri-sync per questa cartella. Spegnilo per fermarlo.",
            "Mostra nel Finder", "Non è stato possibile cambiare l'elemento di login.",
            "Un indirizzo http:// semplice è ammesso solo per questo Mac. Usa un indirizzo https://, così il token non viaggia in chiaro sulla rete.",
        )
    }
}
