package io.github.enricof64.eri.car

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.util.Log
import androidx.car.app.CarContext
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.device.PlacesStore
import io.github.enricof64.eri.shared.assist.car.CarNavigation
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.Navigation
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.string
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject

/**
 * P6: il Device Agent in auto. Stessi strumenti, stesso ORDINE e stesse
 * descrizioni del telefono (il prompt del server resta in cache), ma due
 * cambiano il modo di eseguire:
 * - `navigate` apre la navigazione sullo SCHERMO DELL'AUTO (CarContext.startCarApp
 *   con ACTION_NAVIGATE), non sul telefono;
 * - `call` passa da startCarApp(ACTION_CALL): la chiamata parte dal telefono e
 *   Android Auto la mostra con la sua schermata. Una startActivity dal
 *   telefono, con l'app in background, verrebbe bloccata da Android.
 * Preparazione (contatto risolto, permessi) e conferme restano quelle del telefono.
 * Media, volume, SMS, timer… girano già sul telefono e vanno bene così.
 */
fun carDeviceAgent(carContext: CarContext, phone: DeviceAgent): DeviceAgent =
    DeviceAgent(
        phone.tools.map { t ->
            when (t.name) {
                PhoneTools.NAVIGATE.name -> CarNavigateTool(carContext, t)
                PhoneTools.CALL.name -> CarCallTool(carContext, t)
                else -> t
            }
        },
        confirmThreshold = phone.confirmThreshold,
    )

/** Navigazione sullo schermo dell'auto. Descrizione e schema sono quelli del telefono ([base]). */
class CarNavigateTool(private val carContext: CarContext, private val base: DeviceTool) : DeviceTool by base {
    private fun wazeInstalled(): Boolean = try {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            carContext.packageManager.getPackageInfo(CarNavigation.WAZE, PackageManager.PackageInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            carContext.packageManager.getPackageInfo(CarNavigation.WAZE, 0)
        }
        true
    } catch (e: PackageManager.NameNotFoundException) {
        false
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val raw = args.string("destination")?.trim()?.takeIf { it.isNotEmpty() } ?: return DeviceErrors.invalid("destination mancante")
        val waze = CarNavigation.wantsWaze(raw, args.string("app"))
        val dest = CarNavigation.cleanDestination(raw)
        val target = when (val t = Navigation.resolve(dest, PlacesStore(carContext).all())) {
            is Navigation.Target.MissingPlace -> return DeviceErrors.result(
                DeviceErrors.NOT_FOUND,
                "il luogo «${t.key}» non è ancora impostato: l'utente può aggiungerlo nell'app sul telefono (Profili → ERI sul telefono → Luoghi) a auto ferma, oppure dimmi l'indirizzo.",
            )
            is Navigation.Target.Address -> t
        }
        val nav = CarNavigation.intentFor(target.query, waze, waze && wazeInstalled())
        val where = target.placeName ?: target.query
        return withContext(Dispatchers.Main) {
            try {
                carContext.startCarApp(Intent(nav.action, Uri.parse(nav.data)).also { i -> nav.packageName?.let { i.setPackage(it) } })
                DeviceToolResult.ok("navigazione verso $where avviata sullo schermo dell'auto" + if (nav.packageName != null) " con Waze" else "")
            } catch (e: Exception) {
                if (nav.packageName == null) {
                    Log.w(CAR_TAG, "startCarApp(NAVIGATE) rifiutato: ${e.message}")
                    DeviceErrors.result(DeviceErrors.UNAVAILABLE, "l'auto non ha aperto la navigazione: ${e.message ?: "errore"}")
                } else {
                    // L'host non accetta il pacchetto: si ripiega sull'app di navigazione predefinita.
                    Log.w(CAR_TAG, "Waze rifiutato dall'host (${e.message}), app predefinita")
                    runCatching { carContext.startCarApp(Intent(nav.action, Uri.parse(nav.data))) }.fold(
                        { DeviceToolResult.ok("navigazione verso $where avviata sullo schermo dell'auto (Waze non disponibile, app predefinita)") },
                        { DeviceErrors.result(DeviceErrors.UNAVAILABLE, "l'auto non ha aperto la navigazione: ${it.message ?: "errore"}") },
                    )
                }
            }
        }
    }
}

/** Chiamata dal telefono, mostrata da Android Auto. Preparazione e conferma: quelle del telefono. */
class CarCallTool(private val carContext: CarContext, private val base: DeviceTool) : DeviceTool by base {
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val number = args.string("number") ?: return DeviceErrors.invalid("numero non risolto")
        if (ContextCompat.checkSelfPermission(carContext, Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            return DeviceErrors.permissionRequired(DevicePermission.PHONE)
        }
        return withContext(Dispatchers.Main) {
            try {
                carContext.startCarApp(Intent(Intent.ACTION_CALL, Uri.fromParts("tel", number, null)))
                DeviceToolResult.ok("chiamata a ${args.string("name") ?: number} avviata")
            } catch (e: Exception) {
                Log.w(CAR_TAG, "startCarApp(CALL) rifiutato (${e.message}), provo dal telefono")
                base.execute(args)
            }
        }
    }
}
