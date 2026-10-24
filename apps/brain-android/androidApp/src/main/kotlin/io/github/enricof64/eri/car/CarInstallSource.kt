package io.github.enricof64.eri.car

import android.content.Context
import android.util.Log

/**
 * Perché ERI compare (o no) nel launcher di Android Auto.
 *
 * Android Auto mostra le app della Car App Library (come [EriCarAppService])
 * solo se sono state installate da una fonte fidata, cioè Google Play.
 * L'opzione sviluppatore «Origini sconosciute» di Android Auto NON vale per
 * queste app: copre solo media, notifiche di messaggistica e app da fermo
 * (https://developer.android.com/training/cars/testing#unknown-sources).
 * Android Auto guarda chi ha *avviato* l'installazione: `pm install -i
 * com.android.vending` non basta, serve un installer che apra la sessione a
 * nome di Google Play (Obtainium con Shizuku e «Impostare Google Play come fonte di installazione»,
 * oppure KingInstaller con Shizuku).
 */
object CarInstallSource {
    const val PLAY_STORE = "com.android.vending"

    enum class Status { PLAY, NOT_PLAY, UNKNOWN }

    /**
     * [initiating] = chi ha avviato l'installazione, [installing] = l'installer
     * registrato. Per Android Auto conta il primo; il secondo è un ripiego per
     * quando il sistema non lo dice.
     */
    fun classify(initiating: String?, installing: String?): Status {
        val who = initiating?.takeIf { it.isNotBlank() } ?: installing?.takeIf { it.isNotBlank() }
        return when (who) {
            null -> Status.UNKNOWN
            PLAY_STORE -> Status.PLAY
            else -> Status.NOT_PLAY
        }
    }

    data class Info(val status: Status, val initiating: String?, val installing: String?)

    fun read(context: Context): Info = try {
        val s = context.packageManager.getInstallSourceInfo(context.packageName)
        Info(classify(s.initiatingPackageName, s.installingPackageName), s.initiatingPackageName, s.installingPackageName)
    } catch (e: Exception) {
        Log.w(CAR_TAG, "origine dell'installazione non leggibile", e)
        Info(Status.UNKNOWN, null, null)
    }
}
