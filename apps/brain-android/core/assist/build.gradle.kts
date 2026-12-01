// SPDX-License-Identifier: AGPL-3.0-only
// :core:assist — Assist logic, platform-free and tested without a phone: text
// turns and device_actions, voice (WS session, endpointer, barge-in, offline
// voice), phone tools (specs and policy), 4-tier local routing, calls, model
// downloads. Formerly the :shared module. androidMain: the Android audio ports
// (AndroidAudio.kt) used by Second Brain and ERI Chat.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:model"))
            api(project(":core:network"))
            implementation(libs.kotlinx.coroutines.core)
            api(libs.kotlinx.serialization.json)
            api(libs.ktor.client.core)
            implementation(libs.ktor.client.content.negotiation)
            implementation(libs.ktor.client.websockets)
            implementation(libs.ktor.serialization.kotlinx.json)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        androidMain.dependencies {
            implementation(libs.kotlinx.coroutines.android)
            // The Android audio of the voice (mic, Silero VAD, AudioTrack, communication
            // route): shared by Second Brain's Assist and ERI Chat's voice/dictation.
            implementation(libs.androidx.core.ktx)
            implementation(libs.android.vad.silero)
            // The car's microphone (CarAudioRecord) and audio focus, used by ERI Chat
            // in Android Auto (SPEC §170, the only ERI app in the car since §179).
            // The app adds app-projected at runtime.
            implementation(libs.androidx.car.app)
        }
    }
}

android {
    // Historical namespace of the former :shared module (no Android resources).
    namespace = "io.github.enricof64.eri.shared"
}
