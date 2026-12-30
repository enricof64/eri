# ERI Archive: your phone's files, and the Downloads of all your devices

ERI Archive is an Android app that shows **the files on your phone** (internal storage, SD card, USB drive, Download, Pictures)
and **ERI Files** in the same place, with the same gestures. It also sends your Download folder (and, on a Mac, your Downloads and
Desktop) to ERI Files. [ERI Files](eri-files.md) is the app for your server only; ERI Archive adds the phone itself.
It is Android only and installed with Obtainium, like the other apps ([Obtainium](obtainium.md)).

## What you see

- **Places**: *This phone*, each SD card or USB drive, *ERI Files* (once you are connected), and a file server or a folder you
  added. Open a place to browse it; sort by name or date; open, share, copy or move.
- **ERI Files** (once you are connected): your spaces (mine, family, projects), your favourites and the folders others shared with
  you. Open a folder to see its files. A bar shows where you are, and each part of it is a button that goes back there.
  **Search by name** looks in the space you are in (or in all of them from the first screen). Tap a file to open it: it is
  fetched to the app's cache, with a progress bar and a **Stop** button, and handed to another app. **Save to phone** puts a
  copy where you choose. If there is no connection you see the last saved list and how old it is, never an empty page.
  A file kept on the phone says so.
- **Upload to ERI Files**: in a folder of your own spaces, **Upload files here** picks files and sends them in the background (also with the
  app closed). **Transfers** shows each one: waiting, sending, done, or stopped with the reason in a sentence and **Try again**. A name that
  is taken is never replaced. You cannot write inside a folder someone else shared with you.
- **Send to ERI Archive**: from any app, share files to ERI Archive. They are copied first, then you open the folder where they belong and tap
  **Put them here**.
- **Keep on phone** fetches a copy now so the file opens without a connection; **Remove from phone** lets the app clean it.
- **Select, copy, move, share, delete**: **Select** lets you mark several files; the bar has *Copy, Move, Share, Delete, Rename*, and every row has a
  **More** menu with the same. **Delete** names how many and the first three, and moves them to the app's trash for 30 days (on the phone) or to the
  trash of ERI Files. **Copy** or **Move**, then open another folder, even in another place, and tap **Paste here**. Phone to ERI Files uploads; ERI Files
  to the phone saves a copy. Between places a move is a copy: the originals stay. Folders of other apps (`Android/data`) say *Protected by Android* and
  have no action. A name that is taken gets a number, nothing is ever replaced.
- **File servers**: *Add a place* on the first screen, then *File server*: a name, the address, your user name and password (WebDAV). The app tries
  them before it saves anything; the password stays encrypted on the phone. Plain http is accepted only on your own network. Then it works like the other
  places: open, save to the phone, upload, paste from the phone, new folder, rename. **Delete on a file server is final**: there is no trash behind it, and
  the app says so before. Nothing is ever replaced: a name that is taken gets a number. The app does not follow a redirect to another address.
- **Connect**: sign in with your ERI profile to browse, or paste an ERI Files token (it starts with `erif_`) and the server address; the token is what the background sync uses.
  Use https; plain http is accepted only on your own network or VPN.
- **All files access**: to show every folder, Android asks you to allow access to all files on a system page. The app explains
  why before it sends you there. If you say no, you can still add folders one by one, and your Download folder cannot be synced.
- **Nothing leaves the phone by itself.** The only automatic traffic is a sync folder you turned on.

## Downloads of all your devices

Choose **Sync my Download folder**. Each device **sends** its own downloads to your ERI Files space, into a folder with the
name of that device (`Downloads/Android`, for example); you can change the device name, and it is a kind of device, not a
person. Nothing comes back by itself: **this phone keeps only its own downloads**, and deleting a download on the phone never
deletes the copy on the server. Each person has their own Downloads; a couple does not share one.

- **Downloads of all my devices** shows ONE list. Each row has a **device badge** (*Android*, *Mac*...), the size and the date.
  Files of your other devices are marked **on the server**: they are not on this phone until you tap one, and then it is fetched
  and opened. A fetched copy is kept in the app's cache and is never sent back up.
- **Show hidden files** is off: files whose name starts with a dot stay out of the list until you turn it on.
- If the server does not answer, the list says so and shows only this phone.
- It syncs on Wi-Fi by default and again by itself when the network is back, and soon after a new download lands (about two minutes
  later). On the sync card you can turn **Only on Wi-Fi** and **Only while charging** on or off; with Wi-Fi only off, **Large files
  only on Wi-Fi** keeps a big new download (50 MB or more) from using your mobile data. A low battery always waits.
- **Conflicts**: if two devices change the same file, the server keeps its version and the other one is saved next to it with *conflict* in its
  name. *See the conflicts* lists them: **Keep as a file** or move to the trash. Nothing is replaced.
- **Programs and scripts**: a file that is a program, a script or an Android package is never opened from this app (so it can never be run or
  installed by it); you can still move, share or send it.
- The state is one sentence: *In step*, *Waiting*,
  *Offline, nothing is lost*, *Many files would be deleted: nothing was done, check them first*, *The phone is full*.
- **Stop syncing this folder** never deletes files, on the phone or on the server.
- For now the background sync needs an ERI Files token pasted on the connection screen: the shared sign-in is too short-lived.

Deleting a download on the phone moves it to the app's trash for 30 days (**Trash** on the first screen) and never touches the server copy.

### On the Mac

In the Mac app, *Folders on this Mac* has two buttons. **Use my Downloads folder** also sends only: your `~/Downloads` is copied
to your ERI Files space, under *Da sistemare / Downloads*, in a folder named for the Mac. Nothing comes back from other devices
and deleting a file on the Mac deletes the copy on the server too (it stays in the server's trash for 30 days). **Use my Desktop** sends your Desktop up to ERI Files
(folder *Mac / Desktop*); nothing is brought back to the Desktop. Nothing on the Mac is deleted or moved because of the server. A folder that the Mac's
own cloud option already keeps, a folder the Mac would not let ERI read, and a folder that overlaps another synced one are
refused with a sentence.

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
