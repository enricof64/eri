# ERI Archive: your phone's files, and one Downloads folder everywhere

ERI Archive is an Android app that shows **the files on your phone** (internal storage, SD card, USB drive, Download, Pictures)
and **ERI Files** in the same place, with the same gestures. It also keeps your Download folder, and on a Mac your Downloads and
Desktop, in step with ERI Files. [ERI Files](eri-files.md) is the app for your server only; ERI Archive adds the phone itself.
It is Android only and installed with Obtainium, like the other apps ([Obtainium](obtainium.md)).

## What you see

- **Places**: *This phone*, each SD card or USB drive, *ERI Files* (once you are connected), and a file server or a folder you
  added. Open a place to browse it; sort by name or date; open, share, copy or move.
- **Connect**: sign in with your ERI profile, or paste an ERI Files token (it starts with `erif_`) and the server address.
  Use https; plain http is accepted only on your own network or VPN.
- **All files access**: to show every folder, Android asks you to allow access to all files on a system page. The app explains
  why before it sends you there. If you say no, you can still add folders one by one, and your Download folder cannot be synced.
- **Nothing leaves the phone by itself.** The only automatic traffic is a sync folder you turned on.

## One Downloads folder

Choose **Sync my Download folder**. The files you download are saved in a folder of your own ERI Files space (by default
*Da sistemare / Downloads*), and the same folder appears on your Mac. Each person has their own: a couple does not share one
Downloads folder, only separate shared folders.

- It syncs on Wi-Fi by default and again by itself when the network is back. The state is one sentence: *In step*, *Waiting*,
  *Offline, nothing is lost*, *Many files would be deleted: nothing was done, check them first*, *The phone is full*.
- **Stop syncing this folder** never deletes files, on the phone or on the server.
- If two devices change the same file, nothing is lost: the older content is kept as a version and a conflicting copy is set
  aside under another name.

### On the Mac

In the Mac app, *Folders on this Mac* has two buttons. **Use my Downloads folder** keeps `~/Downloads` in step both ways with the
same ERI Files folder. **Use my Desktop** only **sends** your Desktop up to ERI Files (folder *Mac / Desktop*); nothing is brought back to the Desktop. Nothing deletes or moves a local file. A folder that the Mac's own cloud
option already keeps, a folder the Mac would not let ERI read, and a folder that overlaps another synced one are refused with
a sentence.

## Filed for you

If your administrator turned the **filing assistant** on, a document that lands in Downloads and stays untouched for a couple
of minutes is moved to the right folder of your Files (an invoice to the bills folder, a contract to its employer), and a
short line tells you where it went.

- **Moved by ERI** (the notice list, on the phone and on the Mac) says *Filed in...*, *Renamed in...* or *Saved in...* and has
  **Put it back**, which returns the file to Downloads. File names are not shown in the list on purpose; they are kept private on
  your server.
- If you moved the file yourself since, it stays where you put it. After some time a notice can no longer be undone and says so.
- Moving a file out is not deleting it, so a batch of filed files does not trigger the "many files would be deleted" stop.
- The assistant never deletes a file as its own decision, and it works only on your own Files.
- A folder with a `.nobrain` file inside is kept out of the assistant's reading and indexing.

If your server does not file documents, the list says so and Downloads is just a shared folder.
