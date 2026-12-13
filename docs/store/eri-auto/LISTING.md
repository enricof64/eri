# ERI Auto — Google Play listing (DRAFT)

> Draft for the owner's review: nothing here is published. Limits are Google Play's: title ≤ 30
> characters, short description ≤ 80, full description ≤ 4000. Italian first, English second.
> The texts describe what the code does (SPEC §901), so they change in the same PR as the code.

ERI Auto needs an **ERI server** that the user runs (self-hosted). Without one it does nothing: the first
lines of both descriptions say so.

## Italiano

**Titolo** (8/30)
ERI Auto

**Descrizione breve** (77/80)
ERI in Android Auto: parli e lei risponde, sul tuo server. Niente cloud di terzi.

**Descrizione completa**

ERI Auto porta ERI, l'assistente personale che gira sul **tuo** server, dentro Android Auto. Serve un
server ERI già installato (a casa o su un server tuo): l'app da sola non funziona.

Sullo schermo dell'auto tocchi «Parla con ERI» e parli, con il microfono e gli altoparlanti dell'auto.
Cosa puoi chiedere:
• **Telefonare**: «chiama Anna». ERI ti chiede sempre «Confermi?» prima di far partire la chiamata, che
  esce in vivavoce sull'auto.
• **Portarti a una destinazione**: «portami a casa», con Google Maps o Waze.
• **Musica e volume**: play, pausa, volume.
• **Timer**: ti avvisa a voce quando finisce.
• **Domande e memoria**: tutto quello che ERI sa fare dal tuo server, a voce.
Ogni conversazione resta nella cronologia di ERI Chat.

I permessi si concedono una volta sola sul telefono, da fermo: microfono, telefono e contatti. Niente SMS,
niente accesso alle notifiche, niente registro chiamate, niente calendario, niente posizione.

I tuoi dati restano fra il telefono e il tuo server. Niente pubblicità, niente statistiche d'uso, niente
account presso di noi. Software libero: il codice è pubblico.

## English

**Title** (8/30)
ERI Auto

**Short description** (74/80)
ERI in Android Auto: you talk, she answers, from your own server. No third-party cloud.

**Full description**

ERI Auto brings ERI, the personal assistant that runs on **your** server, into Android Auto. You need an
ERI server already installed (at home or on a server of yours): the app does nothing on its own.

On the car screen you tap «Talk to ERI» and speak, with the car's microphone and speakers. You can ask ERI to:
• **Place a call**: «call Anna». ERI always asks «Confirm?» before the call starts, and it goes out
  hands-free on the car.
• **Take you somewhere**: «take me home», with Google Maps or Waze.
• **Music and volume**: play, pause, volume.
• **Timers**: it tells you aloud when one ends.
• **Questions and memory**: everything ERI can do from your server, by voice.
Every conversation stays in ERI Chat's history.

You grant the permissions once, on the phone, while parked: microphone, phone and contacts. No SMS, no
notification access, no call log, no calendar, no location.

Your data stays between the phone and your server. No ads, no usage statistics, no account with us. Free
software: the code is public.

## Other fields

| Field | Value |
|---|---|
| App name | ERI Auto |
| Category | Auto & Vehicles (check the exact name in the console) |
| Default language | Italian; add English |
| Contact | an address the owner chooses (a public one, not a personal one) |
| Privacy policy URL | the page made from `PRIVACY.md` (Play requires a public URL) |
| Screenshots | phone page and the car screen (Desktop Head Unit), fake data only, 1080×1920 or larger |
| Icon 512×512 | the ERI orb; a dedicated one is still to be drawn (ERI Chat's orb is reused in the app) |
| Content rating | questionnaire: no violence, no user-generated content shared with others, no ads → low |
| Target audience | adults |
