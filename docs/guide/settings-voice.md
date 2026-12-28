# Settings: voice and wake word

Where: web dashboard, **Settings, Devices** (the card "App settings"), block **Voice and wake word**.

The block says which wake word ERI listens for (the standard one, a name you chose, or your own recording) and has one action:
**Erase my voice data**. It removes your voice profile and your wake-word recordings from the server; your phones drop their copy the
next time they sync. Recording and tuning happen in the phone app, where the microphone is.

The web never reads the voice profile itself: the voiceprint and the raw recordings are answered to your own devices only, and the
dashboard's proxy lets through only the wake-word read and the erase (any other method on those two routes answers 405).
