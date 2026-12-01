// SPDX-License-Identifier: AGPL-3.0-only
// :core:store — the on-device SQLite of ERI Note, ERI Task and ERI Messaggi, shared by Android and iOS
// (SPEC §210). A thin SQL layer (`SqlDb`) that keeps today's SQL strings, plus the databases'
// common logic: schemas and migrations, queries, row mapping (`NotesDb`, `TasksDb`,
// `MessaggiDatabase`). Android runs it on the framework `SQLiteOpenHelper` that wrote the installed
// databases; iOS on the system SQLite through androidx.sqlite's NativeSQLiteDriver.
import org.jetbrains.kotlin.gradle.plugin.mpp.KotlinNativeTarget

plugins {
    alias(libs.plugins.brain.kmp.library)
}

kotlin {
    // The system SQLite the driver's cinterop binds to (it is in every iOS SDK): without this the
    // test binary, and any app framework that includes this module, fails to link `_sqlite3_*`.
    targets.withType<KotlinNativeTarget>().configureEach {
        binaries.configureEach { linkerOpts("-lsqlite3") }
    }
    sourceSets {
        commonTest.dependencies {
            implementation(kotlin("test"))
        }
        // The migration test opens databases written by the released apps' own helpers, on the real
        // framework SQLite through Robolectric (test-only: nothing reaches the APKs).
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
            implementation(libs.kotlinx.coroutines.test)
            implementation(project(":core:model"))
        }
        iosMain.dependencies {
            implementation(libs.androidx.sqlite.framework)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.store"
    testOptions.unitTests.isIncludeAndroidResources = true
}
