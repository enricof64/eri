## 175. «Portami da mamma»: navigate to a person from the phone's contacts (2026-11-06, branch `feat/navigate-contact`)

**Why.** The owner: «dire "mettimi Waze per andare da mamma": ERI guarda nel contatto mamma dov'è, se ha più indirizzi mi chiede quale, e poi mette Waze». For the ERI Brain pill and the ERI orb car call (§172), which share `NavigateTool`. App only: the server offers every device tool as announced (§1.6), so the change it sees is the tool's description and schema.

### 175.1 What counts as a person

- `navigate.destination` may be a person: «da Anna», «a casa di Anna», «chez Anna», «da mamma», «a casa di mia sorella», «to my mom's», «dai miei». `which` (new, optional) carries the answer when the phone asked which one. The description tells the model never to ask the address first; the block of the phone tools stays under its size guard (`PhoneToolsTest`).
- Order: coordinates (§40) → the app's named places («casa», «lavoro», unchanged) → a person → the plain address/place as before.
- A person is found by (`ContactNavigation`, core/assist commonMain): the **Relation** field (`CommonDataKinds.Relation`) of the contacts and of the owner's profile («Me», where Google Contacts keeps «Madre: Anna»), by type (mother, father, parent, brother, sister, spouse/partner, child) or by a custom label («Nonna»); a relation without a name on a contact's own card means that contact; then the name and nickname (a contact called «Mamma», nickname «mamma»). Kinship words in IT/FR/EN (`Kinship`: mamma/madre/maman/mère/mom/mother → mother, papà/babbo/père/dad → father, «i miei»/genitori/parents → both parents…).
- «da» alone is also a shop («da Ikea»): with no matching contact it is searched on the map. «a casa di», «chez» and kinship words are surely a person: no contact → ERI says so (and, for a kinship word, what to set in the contact). Without any cue only an exact full name or nickname with an address counts («Roma» stays a city).

### 175.2 Which person, which address

- Several people («dai miei», two «Anna») → `ambiguous: several contacts for «…»: A; B. Ask the user which one …`; the model asks (by voice in the car) and calls again with `which` = the name or the kinship word («papà»). If they all have the same single address («i miei» living together) ERI goes straight there.
- `StructuredPostal` addresses with their labels (home/work/other/custom, as Android names them). One → navigation starts. Several → `ambiguous: Anna has 2 addresses: casa, Borgoverde; lavoro, Pianalta …` → «Anna ha due indirizzi: casa a Borgoverde o lavoro a Pianalta?»; `which` resolves by label/kind («casa», «lavoro», «work», «bureau»), ordinal («la seconda»), city («quella di Pianalta») or a word of the address. None → `not_found`, ERI offers the map search by name (`which=map`) or to open the contact (`which=contact`; on the phone it opens the card in Contacts, in the car it says to do it once parked).

### 175.3 Privacy

- Contacts are read only on the phone (`ContactsReader` as `ContactDirectory`). The server reads the names, the address labels and the cities needed to ask, never the street (it is spelled out only when two addresses would read the same); the result says «navigazione verso Anna (casa, Borgoverde)». The full address goes only to the local map intent (Waze link or `geo:`).
- Without the contacts permission: a person phrase answers `permission_required[contacts]` (the car's text in the car, §172.4); an address works as before.

### 175.4 What to set in the contacts

- On your own card («Io»/«Me») or on the person's card, the field **Relazione** («Madre», «Padre», «Sorella»… or a custom one like «Nonna»), or the **Nickname** («mamma»); the **Indirizzo** with its label (Casa, Lavoro, …).

**Tests.** core/assist `NavigateContactTest`: kinship words IT/FR/EN and the destination phrases; relation on the profile, on the contact itself and as a custom label; contact named «Mamma» and nickname; name with and without cue; several addresses asked by label/city with no street in the text, then chosen by label, kind, city, ordinal; no address (map / open contact); kinship without a contact; two «Anna» chosen by surname; parents at the same home vs. apart (chosen by «papà» / name); places, addresses and «da Ikea» unchanged; no permission; the car flow «da mamma con Waze» → ask → «al lavoro» → Waze intent on the car screen; the description and `which` in the schema.

