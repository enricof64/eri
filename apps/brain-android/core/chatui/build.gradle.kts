// SPDX-License-Identifier: AGPL-3.0-only
// :core:chatui — the ERI Chat conversation experience shared by Android and iOS (SPEC §212):
// the chat list, the conversation with streamed Markdown answers, the composer, the orb in the header,
// error and offline states. Compose Multiplatform; the conversation logic (ConversationReducer, UiMessage,
// StepTimeline) lives here too and :app-chat uses it unchanged (same package names).
// Not in here: voice (a hook, ChatVoiceHook), ERI Code, settings, Android Auto, the assist overlay.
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
            // the «Needs you» card (brain-assist SPEC §421) is drawn by the same composable as ERI Brain's Today
            implementation(project(":core:today"))
            // the session board (SPEC §779) is drawn by the shared board component (§778.2)
            implementation(project(":core:kanban"))
            // the «Wiki · N» row of a project page counts the project's wiki pages (SPEC §809.3)
            api(project(":core:wiki"))
            // the «Tasks» section of a project page is ERI Task's own (ProjectTasksSection), not a second one
            api(project(":core:tasks"))
            // the voice-chat bridge (VoiceChatBridge) reads :core:assist's voice state; the iOS phone tools implement its device-tool contracts
            implementation(project(":core:assist"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.serialization.json)
            // the widget data (WidgetData) reads calendar dates; its zone is a parameter of the public API
            api(libs.kotlinx.datetime)
            // the Agent Studio's view models (AgentsViewModel, StudioViewModel) are shared with iOS
            implementation(libs.androidx.lifecycle.viewmodel)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
            implementation(libs.cmp.icons.extended)
        }
        androidMain.dependencies {
            // ERI Code follows its event stream only while the app is in front (iOS watches the application notifications instead)
            implementation(libs.androidx.lifecycle.runtime.compose)
            // the system back gesture (PlatformBackHandler)
            implementation(libs.androidx.activity.compose)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.chatui.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.chatui"
}
