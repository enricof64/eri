// SPDX-License-Identifier: AGPL-3.0-only
// :core:wiki — the native wiki of ERI (SPEC §806, W10), shared by Android and iOS: the model of the server's
// `/v1/wiki/*` contract, `WikiApi` (the same host/token/error machinery as the other clients of :core:network),
// the pure logic ported from the dashboard (tree, wikilinks, search chips, error mapping), a small offline cache
// of recently opened pages, and the Compose Multiplatform screens. The module imports NO Note screen: it talks to
// the app that hosts it through `WikiHost` (identity/scope, navigation, assistant, storage root).
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            api(project(":core:designsystem"))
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
            implementation(libs.ktor.client.mock)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.wiki.resources"
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.wiki"
}
