// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.data

import android.content.Context
import io.github.enricof64.eri.store.NotesSchema
import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import java.io.File

/** The phone's notes of one profile, in [file] (under `no_backup/`: a cache of the server plus unsent edits). The store itself is `:core:notes`. */
fun SqliteNoteStore(context: Context, file: File, io: CoroutineDispatcher = Dispatchers.IO): SqliteNoteStore =
    SqliteNoteStore(openAndroidSqlDb(context, file.also { it.parentFile?.mkdirs() }.absolutePath, NotesSchema), io)
