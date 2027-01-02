// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.util.Locale

/** The words of the Mac shell around the shared screens (those are Compose resources, en + it). */
/** The words of the two one-step setups (Downloads, Desktop). */
class PresetTexts(
    val useDownloads: String, val useDesktop: String, val downloadsAbout: String, val desktopAbout: String, val confirm: String,
    val existing: String, val adoptNote: String, val where: String, val working: String, val done: String, val alreadyDone: String,
    val chooseSpace: String, val close: String, val refusal: Map<PresetRefusal, String>,
    val desktopBackup: String, val desktopTwoWay: String, val desktopTwoWayAbout: String,
    val examples: String, val ignoredCount: String,
)

/** The Finder helpers of a folder: the Desktop shortcut and how to get the folder into the sidebar. */
class FinderTexts(val desktopShortcut: String, val shortcutDone: String, val shortcutFailed: String, val sidebarHint: String)

class MacTexts(
    val title: String, val subtitle: String, val serverAddress: String, val filesAddress: String, val token: String,
    val connect: String, val demo: String, val notConfigured: String, val signOut: String, val leaveDemo: String,
    val files: String, val folders: String, val filed: String,
    val foldersTitle: String, val foldersIntro: String, val noFolders: String, val addFolder: String, val space: String, val chooseFolder: String,
    val caFile: String, val needsDeviceToken: String,
    val adopt: String, val add: String, val cancel: String, val remove: String, val syncNow: String, val demoNoSync: String, val engineMissing: String,
    val state: Map<String, String>, val lastInStep: String, val never: String, val needsYou: String, val blockedFiles: String, val waitingForYou: String, val release: String,
    val keepWhenClosed: String, val keepWhenClosedHint: String, val localFolderOpen: String, val agentFailed: String,
    val plainHttpRefused: String, val presets: PresetTexts, val notices: NoticeTexts, val finder: FinderTexts, val downloads: DownloadsTexts,
    val downloadsRail: String,
    val signOutAsk: String = "Sign out of ERI Files on this Mac? Your files stay on the server.",
    val leaveDemoAsk: String = "Leave the demo?",
    val mass: MassTexts = MassTexts.ENGLISH,
) {
    companion object {
        fun forLocale(l: Locale = Locale.getDefault()) = if (l.language == "it") ITALIAN else ENGLISH

        val ENGLISH = MacTexts(
            "ERI Files", "Your files on your own server, and the folders of this Mac kept in step with it.",
            "Server address", "Files address (only if it differs)", "Token", "Connect", "Try the demo with invented files",
            "This account has no usable files address.", "Sign out", "Leave the demo", "Files", "Folders", "Filed",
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
            PresetTexts(
                "Use my Downloads folder", "Use my Desktop",
                "Your downloads are copied to ERI Files, one way: this Mac keeps its own files and nothing comes back from other devices. Deleting a download here never deletes it on the server.",
                "Your Desktop is backed up to ERI Files by default, one way: nothing comes back, and nothing on this Mac is ever deleted because of the server. Deleting a file here deletes its copy on the server too (it stays in the server's trash for 30 days).",
                "Set up", "Files already in the folder",
                "They are uploaded the first time. A folder with many files takes a while, and the assistant sorts them slowly on purpose.",
                "Goes to", "Setting up", "Done: the folder is kept in step now.", "This folder is already set up.",
                "Which space is yours?", "Close",
                mapOf(
                    PresetRefusal.ENGINE_TOO_OLD to "This version of the sync engine cannot do that yet. Nothing was changed.",
                    PresetRefusal.NOT_ALLOWED_TO_READ to "This Mac did not let the app read that folder. Allow it in System Settings, Privacy & Security, Files and Folders, then try again.",
                    PresetRefusal.FOLDER_MISSING to "That folder does not exist on this Mac.",
                    PresetRefusal.MANAGED_BY_SYSTEM_CLOUD to "This folder is already kept by the Mac's own cloud option. Two systems on one folder can lose files, so it was left alone. Turn that option off for the folder first.",
                    PresetRefusal.NO_PERSONAL_SPACE to "Your own space could not be told from the others. Choose it.",
                    PresetRefusal.OVERLAPS_ANOTHER_FOLDER to "Another folder kept in step already covers part of this one, or is inside it. Stop that one first.",
                    PresetRefusal.SERVER to "The server could not be reached or refused. Nothing was changed.",
                ),
                "Back up only (default)", "Keep in step both ways",
                "Both ways: what you save on the Desktop appears in ERI Files, and what is saved there appears on this Desktop. Nothing is deleted on a guess, and a deleted file goes to the server's trash.",
                "For example", "Left out (half-written or system files)",
            ),
            NoticeTexts(
                "Filed for you", "What the filing assistant moved out of your folders, newest first. One tap puts a file back.",
                "Nothing has been filed yet.", "The filing assistant is not turned on on this server.",
                "This list needs your ERI sign-in (not a device token).", "The list could not be loaded. It is tried again in a moment.",
                "Undo", "Put back", "You moved it yourself since: it was left where it is.", "This cannot be put back.", "It could not be put back. Nothing was changed.",
                "Refresh", "a file", "Filed by ERI: %1 -> %2", "to",
                mapOf("done" to "Done", "undone" to "Put back", "failed" to "Failed", "unknown" to "Checking", "planned" to "Under way"),
                mapOf("rule" to "one of your rules", "habit" to "your habit", "name" to "its name", "content" to "its content"),
                mapOf("mkdir" to "Folder made", "rename" to "Renamed", "move" to "Moved", "save" to "Saved", "copy_delete" to "Moved"),
            ),
            FinderTexts("Desktop shortcut", "A shortcut to this folder is on your Desktop.", "The shortcut could not be made. Allow ERI Files to control Finder in System Settings, Privacy & Security, Automation, then try again.", "To see this folder in the Finder sidebar, drag it from Finder to the sidebar (Favourites)."),
            DownloadsTexts(
                "Downloads from all my devices", "Each device sends its own downloads here and keeps them. The files of the other devices are on the server: click one to fetch it. Deleting a download never deletes the server copy.",
                "Turn on \"Use my Downloads folder\" in Folders first.", "No downloads yet.", "The server could not be reached: only this Mac's downloads are shown.", "on the server",
                "Show hidden files", "Hide hidden files", "Open the Downloads folder", "Fetching...", "The file could not be fetched.", "this Mac",
            ),
            "Downloads",
        )

        val ITALIAN = MacTexts(
            "ERI Files", "I tuoi file sul tuo server, e le cartelle di questo Mac tenute allineate.",
            "Indirizzo del server", "Indirizzo dei file (solo se diverso)", "Token", "Collega", "Prova la demo con file inventati",
            "Questo account non ha un indirizzo dei file utilizzabile.", "Esci", "Esci dalla demo", "File", "Cartelle", "Smistati",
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
            PresetTexts(
                "Usa la mia cartella Download", "Usa la mia Scrivania",
                "I tuoi download vengono copiati su ERI Files, in un solo senso: questo Mac tiene i suoi file e nulla arriva dagli altri dispositivi. Cancellare un download qui non lo cancella mai sul server.",
                "La Scrivania viene salvata su ERI Files per impostazione predefinita, in un solo senso: niente torna indietro, e su questo Mac non si cancella mai nulla a causa del server. Cancellare un file qui cancella anche la copia sul server (resta nel cestino del server per 30 giorni).",
                "Attiva", "File già nella cartella",
                "Vengono caricati la prima volta. Una cartella con molti file richiede tempo, e l'assistente li smista piano apposta.",
                "Va in", "Configurazione in corso", "Fatto: la cartella ora resta allineata.", "Questa cartella è già configurata.",
                "Qual è il tuo spazio?", "Chiudi",
                mapOf(
                    PresetRefusal.ENGINE_TOO_OLD to "Questa versione del motore di sincronizzazione non lo sa ancora fare. Non è stato cambiato nulla.",
                    PresetRefusal.NOT_ALLOWED_TO_READ to "Il Mac non ha lasciato leggere quella cartella all'app. Consentilo in Impostazioni di Sistema, Privacy e sicurezza, File e cartelle, poi riprova.",
                    PresetRefusal.FOLDER_MISSING to "Quella cartella non esiste su questo Mac.",
                    PresetRefusal.MANAGED_BY_SYSTEM_CLOUD to "Questa cartella è già gestita dall'opzione cloud del Mac. Due sistemi sulla stessa cartella possono far perdere file, quindi è stata lasciata stare. Spegni prima quell'opzione per la cartella.",
                    PresetRefusal.NO_PERSONAL_SPACE to "Non si capisce quale sia il tuo spazio fra gli altri. Sceglilo.",
                    PresetRefusal.OVERLAPS_ANOTHER_FOLDER to "Un'altra cartella allineata ne copre già una parte, o è al suo interno. Ferma prima quella.",
                    PresetRefusal.SERVER to "Il server non è raggiungibile o ha rifiutato. Non è stato cambiato nulla.",
                ),
                "Solo copia di sicurezza (predefinito)", "Tieni allineata nei due sensi",
                "Nei due sensi: ciò che salvi sulla Scrivania compare su ERI Files, e ciò che viene salvato là compare su questa Scrivania. Non si cancella nulla a caso, e un file cancellato va nel cestino del server.",
                "Per esempio", "Lasciati fuori (file a metà o di sistema)",
            ),
            NoticeTexts(
                "Smistati per te", "Ciò che l'assistente ha spostato fuori dalle tue cartelle, dal più recente. Un tocco rimette a posto un file.",
                "Non è stato ancora smistato nulla.", "L'assistente di archiviazione non è attivo su questo server.",
                "Questo elenco richiede il tuo accesso ERI (non un token del dispositivo).", "Non è stato possibile caricare l'elenco. Si riprova fra poco.",
                "Annulla", "Rimesso a posto", "Nel frattempo l'hai spostato tu: è rimasto dove sta.", "Questo non si può rimettere a posto.", "Non è stato possibile rimetterlo a posto. Non è cambiato nulla.",
                "Aggiorna", "un file", "Archiviato da ERI: %1 -> %2", "in",
                mapOf("done" to "Fatto", "undone" to "Rimesso a posto", "failed" to "Non riuscito", "unknown" to "In verifica", "planned" to "In corso"),
                mapOf("rule" to "una tua regola", "habit" to "la tua abitudine", "name" to "il nome", "content" to "il contenuto"),
                mapOf("mkdir" to "Cartella creata", "rename" to "Rinominato", "move" to "Spostato", "save" to "Salvato", "copy_delete" to "Spostato"),
            ),
            FinderTexts("Collegamento sulla Scrivania", "Un collegamento a questa cartella è sulla Scrivania.", "Non è stato possibile creare il collegamento. Consenti a ERI Files di controllare il Finder in Impostazioni di Sistema, Privacy e sicurezza, Automazione, poi riprova.", "Per vedere questa cartella nella barra laterale del Finder, trascinala dal Finder nella barra laterale (Preferiti)."),
            DownloadsTexts(
                "I download di tutti i miei dispositivi", "Ogni dispositivo manda qui i propri download e li tiene. I file degli altri dispositivi sono sul server: un clic per scaricarne uno. Cancellare un download non cancella mai la copia sul server.",
                "Attiva prima \"Usa la mia cartella Download\" in Cartelle.", "Ancora nessun download.", "Il server non è raggiungibile: si vedono solo i download di questo Mac.", "sul server",
                "Mostra i file nascosti", "Nascondi i file nascosti", "Apri la cartella Download", "Scarico...", "Non è stato possibile scaricare il file.", "questo Mac",
            ),
            "Download",
            signOutAsk = "Uscire da ERI Files su questo Mac? I tuoi file restano sul server.",
            leaveDemoAsk = "Uscire dalla demo?",
            mass = MassTexts.ITALIAN,
        )
    }
}
