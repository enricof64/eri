// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.artifacts

import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import io.github.enricof64.eri.chatui.artifacts.ArtifactShareModel
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewMode
import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactSummary

/** What the artifact viewer's buttons do (the screen itself is the platform's, SPEC 515). */
class ArtifactViewerActions(
    val onClose: () -> Unit,
    val onVersion: (Int) -> Unit,
    val onMode: (ArtifactViewMode) -> Unit,
    val onOpenOther: (ArtifactSummary) -> Unit,
    val onRetry: () -> Unit,
    val onPreviewCrashed: () -> Unit,
    /** The file's bytes for share/save ([ArtifactViewerModel.fileBytes]): downloaded for binary artifacts. */
    val fileBytes: suspend (ArtifactContent) -> ByteArray,
    /** #354: a validated message of an OpenUI card (a tapped follow-up). */
    val onCardMessage: ((ArtifactCardChannel.Message) -> Unit)? = null,
    /** SPEC §145: «Manda a ERI Code» (a new session on the chat's project that reads it); null = not offered. */
    val onSendToCode: (() -> Unit)? = null,
    /** «Share with a link» (ERI Share): the sheet's model; null = not offered here (the iOS overlay has its own). */
    val share: ArtifactShareModel? = null,
)
