// SPDX-License-Identifier: AGPL-3.0-only
// :core:tasks — the tasks engine of ERI Task, shared by Android and iOS (SPEC §231): the models and the store contract
// (with its SQLite implementation on :core:store), the sync engine and the server's task API, the pure date logic (due
// values, recurrence, the views Today/Upcoming/Inbox…) and the shared screens. ERI Task for Android (:app-tasks) uses the
// engine and keeps its own screens; ERI Task for iOS (:app-ios-task) is these screens on the iOS platform.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            api(project(":core:store"))
            api(project(":core:sync"))
            api(project(":core:designsystem"))
            api(project(":core:kanban"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.serialization.json)
            api(libs.kotlinx.datetime)
            implementation(libs.androidx.lifecycle.viewmodel)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
            implementation(libs.cmp.icons.extended)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        androidMain.dependencies {
            implementation(libs.kotlinx.coroutines.android)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.tasks.resources"
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.tasks"
}
