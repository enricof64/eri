// SPDX-License-Identifier: AGPL-3.0-only
// :core:messaggi — what ERI Messaggi (unified WhatsApp/SMS/RCS chats over Matrix) shares across platforms (SPEC 530).
// Today: the user-visible strings, as Compose Multiplatform resources (en, it) (SPEC 530), and the pure part: the
// chat models, `RoomAccumulator` (the merge of a Matrix /sync into rooms), the SMS rules, the Matrix DTOs and the
// stored session (SPEC 531). The Matrix client, the view models and the screens move in here step by step;
// :app-messaggi keeps what is Android's. Same package names as before: the app's imports did not change.
// No iOS app uses it (ERI Messaggi on iOS is not planned): the module declares the iOS targets of
// `brain.kmp.library` like every other core module, and its iosMain only holds the stubs the common code needs to
// compile there (written, not compiled: Linux cannot build them), none of the tasks of ios-build.yml reaches it.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            // BrainJson, PhoneNumbers, KeyValueStorage / SecretStorage (:core:model, through :core:network), sha256
            api(project(":core:network"))
            // the on-device cache (MessaggiDatabase, the SQL layer shared with iOS)
            api(project(":core:store"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.serialization.json)
            implementation(compose.runtime)
            api(compose.components.resources)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            // MatrixApiTest: the exact request shape of every call, against a fake transport
            implementation(libs.ktor.client.mock)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.messaggi.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.messaggi"
}
