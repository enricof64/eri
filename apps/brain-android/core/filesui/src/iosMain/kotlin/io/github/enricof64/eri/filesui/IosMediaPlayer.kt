// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.UIKitInteropProperties
import androidx.compose.ui.viewinterop.UIKitViewController
import kotlinx.cinterop.ExperimentalForeignApi
import platform.AVFAudio.AVAudioSession
import platform.AVFAudio.AVAudioSessionCategoryPlayback
import platform.AVFoundation.AVPlayer
import platform.AVFoundation.pause
import platform.AVFoundation.play
import platform.AVFoundation.replaceCurrentItemWithPlayerItem
import platform.AVKit.AVPlayerViewController
import platform.Foundation.NSURL

/**
 * Audio and video of a LOCAL copy, in the system player (AVKit: transport controls, scrubbing, AirPlay, picture in picture). The file is
 * already on the phone, so nothing is streamed. The category is "playback": a recording plays with the ring switch on silent, as in any
 * player. Leaving the screen pauses and empties the player, so a sound never goes on behind another screen.
 */
@OptIn(ExperimentalForeignApi::class)
@Composable
internal fun IosMediaPlayer(path: String, modifier: Modifier) {
    val player = remember(path) {
        runCatching { AVAudioSession.sharedInstance().setCategory(AVAudioSessionCategoryPlayback, null) }
        AVPlayer.playerWithURL(NSURL.fileURLWithPath(path))
    }
    DisposableEffect(player) {
        player.play()
        onDispose { player.pause(); player.replaceCurrentItemWithPlayerItem(null) }
    }
    UIKitViewController(
        factory = { AVPlayerViewController().also { it.player = player } },
        modifier = modifier,
        onRelease = { it.player = null },
        properties = UIKitInteropProperties(isInteractive = true, isNativeAccessibilityEnabled = true),
    )
}
