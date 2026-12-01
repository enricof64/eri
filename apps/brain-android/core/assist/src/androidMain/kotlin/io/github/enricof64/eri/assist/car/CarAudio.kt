// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.car

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.util.Log
import androidx.car.app.CarContext
import androidx.car.app.media.CarAudioRecord
import androidx.car.app.versioning.CarAppApiLevels
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.shared.assist.car.FocusNeed
import io.github.enricof64.eri.shared.assist.car.PcmRecorder
import io.github.enricof64.eri.shared.assist.car.carPcmFrames
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn

/** Log tag of everything «ERI in auto» in ERI Chat (one `adb logcat -s BrainCar`). */
const val CAR_TAG = "BrainCar"

/**
 * P6: la voce di ERI in auto esce come guida vocale: è l'uso che la
 * documentazione di CarAudioRecord indica per le risposte parlate, e Android
 * Auto lo manda sul canale «guida» dell'auto (abbassa la musica, non la spegne).
 */
const val CAR_TTS_USAGE = AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE

/** CarAudioRecord esiste dal livello 5 dell'API dell'auto (host = app Android Auto del telefono). */
fun CarContext.hasCarMicrophone(): Boolean = carAppApiLevel >= CarAppApiLevels.LEVEL_5

/**
 * Il microfono dell'AUTO (CarAudioRecord): PCM16 mono 16 kHz, come vuole la
 * sessione voce comune — VAD, fine del parlato e barge-in restano gli stessi.
 * L'eco della voce di ERI la toglie l'auto: niente modalità comunicazione.
 *
 * Il permesso è RECORD_AUDIO del telefono (chiesto con CarContext.requestPermissions).
 * Il focus audio lo gestisce [CarAudioFocus], fuori da qui. Used by
 * ERI Chat in the car (SPEC §170; ERI Brain left Android Auto in §179).
 */
class CarMicCapture(private val carContext: CarContext) : AudioCapture {
    @SuppressLint("MissingPermission") // controllato sotto, con un errore leggibile
    override fun frames(): Flow<ShortArray> = flow {
        if (!carContext.hasMicPermission()) throw SecurityException("permesso del microfono non concesso")
        require(CarAudioRecord.AUDIO_CONTENT_SAMPLING_RATE == sampleRate) {
            "CarAudioRecord a ${CarAudioRecord.AUDIO_CONTENT_SAMPLING_RATE} Hz, serve $sampleRate"
        }
        emitAll(
            carPcmFrames(
                open = { CarAudioRecordAdapter(CarAudioRecord.create(carContext)) },
                chunkBytes = CarAudioRecord.AUDIO_CONTENT_BUFFER_SIZE,
                frameSamples = frameSamples,
                log = { Log.i(CAR_TAG, it) },
            ),
        )
    }.flowOn(Dispatchers.IO)
}

/** CarAudioRecord seen as a [PcmRecorder] (the loop is [carPcmFrames], tested with a fake). */
private class CarAudioRecordAdapter(private val rec: CarAudioRecord) : PcmRecorder {
    override fun start() = rec.startRecording()
    override fun read(buffer: ByteArray, offset: Int, length: Int): Int = rec.read(buffer, offset, length)
    override fun stop() = rec.stopRecording()
}

/**
 * Focus audio in auto, secondo [io.github.enricof64.eri.shared.assist.car.CarFocusPolicy]:
 * esclusivo transitorio col microfono aperto (la musica si ferma, come chiede
 * la documentazione di CarAudioRecord), transitorio con abbassamento quando ERI
 * parla soltanto, rilasciato a conversazione ferma (la musica riprende).
 */
class CarAudioFocus(carContext: CarContext) {
    private val am = carContext.getSystemService(AudioManager::class.java)
    private var held: FocusNeed = FocusNeed.NONE
    private var request: AudioFocusRequest? = null

    private val attrs = AudioAttributes.Builder()
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .setUsage(CAR_TTS_USAGE)
        .build()

    fun set(need: FocusNeed) {
        if (need == held || am == null) return
        release()
        if (need == FocusNeed.NONE) return
        val gain = if (need == FocusNeed.EXCLUSIVE) AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE else AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK
        val r = AudioFocusRequest.Builder(gain)
            .setAudioAttributes(attrs)
            .setOnAudioFocusChangeListener { change ->
                // Un'altra app (una chiamata, la navigazione) prende la parola: il
                // focus non è più nostro; la conversazione la ferma l'utente o il timeout.
                if (change == AudioManager.AUDIOFOCUS_LOSS) held = FocusNeed.NONE
            }
            .build()
        val res = am.requestAudioFocus(r)
        if (res == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            request = r; held = need
        } else {
            Log.w(CAR_TAG, "focus audio negato ($need): ERI parla lo stesso")
        }
    }

    fun release() {
        request?.let { runCatching { am?.abandonAudioFocusRequest(it) } }
        request = null
        held = FocusNeed.NONE
    }
}
