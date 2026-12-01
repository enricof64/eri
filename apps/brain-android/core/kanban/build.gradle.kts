// SPDX-License-Identifier: AGPL-3.0-only
// :core:kanban — ERI Board (SPEC §778.2): the shared KANBAN component. One contract (JSON shapes + pure functions:
// rank, move planning, delta reducer, display order) read by Python, JS and Kotlin through
// shared/board-golden/board.jsonl, and the Compose Multiplatform renderer (Android + iOS) used by Work (:core:brainshell)
// and ERI Task (:core:tasks, :app-tasks). It knows nothing of the network: a screen gives it a [BoardSource].
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:designsystem"))
            api(libs.kotlinx.serialization.json)
            implementation(libs.kotlinx.coroutines.core)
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
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.kanban.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.kanban"
}
