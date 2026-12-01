// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import io.github.enricof64.eri.store.MessaggiSchema
import io.github.enricof64.eri.store.openAndroidSqlDb

/** The cache database on Android: the shared [MessaggiDatabase] over the framework helper that has
 * always written `messaggi.db` in the app's `databases/` folder (same name, same versions, SPEC §210). */
fun MessaggiDatabase(context: Context): MessaggiDatabase = MessaggiDatabase(openAndroidSqlDb(context, "messaggi.db", MessaggiSchema))
