package io.github.enricof64.eri.car

import androidx.car.app.CarContext
import io.github.enricof64.eri.assist.car.CarCallTool
import io.github.enricof64.eri.assist.car.CarNavigateTool
import io.github.enricof64.eri.assist.device.PlacesStore
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.PhoneTools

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
 * The two car tools live in core/assist (shared with ERI Chat, SPEC §172).
 */
fun carDeviceAgent(carContext: CarContext, phone: DeviceAgent): DeviceAgent =
    DeviceAgent(
        phone.tools.map { t ->
            when (t.name) {
                PhoneTools.NAVIGATE.name -> CarNavigateTool(carContext, t, { PlacesStore(carContext).all() }, CAR_PLACES_HINT)
                PhoneTools.CALL.name -> CarCallTool(carContext, t)
                else -> t
            }
        },
        confirmThreshold = phone.confirmThreshold,
    )

/** Where Second Brain's named places are set, said from the car. */
private const val CAR_PLACES_HINT = "nell'app sul telefono (Profili → ERI sul telefono → Luoghi) a auto ferma"
