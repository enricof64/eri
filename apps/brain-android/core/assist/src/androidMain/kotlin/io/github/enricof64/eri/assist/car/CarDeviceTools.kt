// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.car

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.util.Log
import androidx.car.app.CarContext
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.assist.device.NavigateTool
import io.github.enricof64.eri.shared.assist.car.CarNavigation
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.NavPlan
import io.github.enricof64.eri.shared.device.string
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject

/*
 * P6 / SPEC §172: the two phone tools that must run THROUGH THE CAR. An app of
 * the Car App Library cannot start a phone activity from the background
 * (Android drops it), so navigation and calls go through
 * `CarContext.startCarApp`: the host opens the car's navigation app, or places
 * the call on the car's hands-free. Used by ERI Chat's car call (SPEC §172;
 * ERI Brain left Android Auto in §179). Description and schema are the phone's ([base]).
 */

/** Navigazione sullo schermo dell'auto. Descrizione e schema sono quelli del telefono ([base]). */
/**
 * [places]: this app's named places («casa», «lavoro»), [placesHint] where the
 * person sets them (see [NavigateTool.missingPlace]).
 */
class CarNavigateTool(
    private val carContext: CarContext,
    private val base: DeviceTool,
    private val places: () -> Map<String, String>,
    private val placesHint: String,
) : DeviceTool by base {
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
        // SPEC §175: «da mamma», «dai miei» are looked up in the phone's contacts, as on the phone
        val target = when (val plan = NavigateTool.plan(carContext, dest, args.string("which"), places(), placesHint)) {
            is NavPlan.Fail -> return plan.result
            // an activity cannot open on the phone from the car: once parked
            is NavPlan.OpenContact -> return DeviceErrors.result(
                DeviceErrors.UNAVAILABLE,
                "the contact card cannot open while driving: tell the user to open ${plan.name} in Contacts on the phone once parked.",
            )
            is NavPlan.Go -> plan
        }
        val nav = CarNavigation.intentFor(target.query, waze, waze && wazeInstalled())
        val where = target.display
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
        // SPEC §189.31: ERI Telefono places it with the contact's channel and SIM; Android Auto shows it
        (base as? io.github.enricof64.eri.assist.device.CallTool)?.viaPhoneApp(args)?.let { return it }
        if (args.string("via")?.startsWith("whatsapp") == true) {
            return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "in auto le chiamate WhatsApp passano da ERI Telefono, non installato: proponi una chiamata normale")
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
