# ERI Files: the filing assistant

The filing assistant puts your documents in the right folder. It is **optional** and **off by default**. It needs two switches:
your administrator's, and your own. It never deletes a file and it never overwrites one. Everything it does can be undone.

Back to [ERI Files](eri-files.md).

## Two folders every space has

| Folder (English) | Folder (Italian) | What it is for |
|---|---|---|
| **To sort** | Da sistemare | The inbox. New documents wait here. |
| **Archive** | Archivio | Old documents. |

The names follow the language of the space's policy. The assistant finds the folders by their identity, not by their name, so a
rename does not break anything.

## The rules in plain words

1. A file in **To sort** stays there until you decide. Ignoring a card is a valid answer. Nothing moves.
2. At most **3 new cards a day**. The rest wait for the weekly session.
3. Folders go at most **3 levels** deep.
4. **Renames** are proposed only in the weekly session, never on a card. The old name is kept so undo can restore it.
5. **Photos** stay out. Only a picture that looks like a document (a scan, a receipt, a letter) is filed.
6. A **legal document** going into a space that someone else can see **always** asks first, whatever the space says.
7. **Archive rotation** does not exist unless the owner of the space writes a rule for it. Then it moves old files only into an
   archive folder that already exists. Never across spaces.
8. Only the **owner** of a space changes its rules (the file `.eri-filing.json`). The assistant reads them and never writes them.

## Turn it on

You need your administrator to switch on the filer first (`FILING_MODE`). Then:

1. On the web, open **Files** and pick the space. Open **Organisation**.
2. The owner of the space chooses **Create the rules**. Only the owner changes the rules.
3. Under **How the assistant files here**, tick **may file into this space**.
4. Choose a mode per source: **Ask me each time**, **File by itself, tell me** or **File by itself, quietly**.

Your own switch is in **Settings**, **Files**, **Organisation**. Both switches must be on.

Each space starts in **ask** mode: the assistant proposes, you tap. A space can go to **auto** or **silent** only after about
two weeks of watching and at least 50 of your answers that agree with it 95 percent of the time. The server refuses sooner.
If more than 10 percent of a space's recent filings are undone, the space goes back to **ask** by itself and tells you once.

## A card: one tap

A card says where the assistant would put one document, and why. The reason is written by code from facts, not by the model.

| Button | What happens |
|---|---|
| **Yes, put it there** | The file moves. |
| **Another place** | Pick a folder from the space's own list. You can search by part of a name. |
| **Never move it** | It stays where it is, for good. |
| **Later** | Nothing moves. It joins the weekly session. |

If the document looks private and the space is shared, the card warns you first, in plain words. The safe button is the default.
A warned document needs an explicit tick before it moves.

Where to find the cards:

| Where | How |
|---|---|
| Web | **Files**, then **To tidy** (only shown when the filer is on) |
| Phone | **ERI Brain**, section **Documents**, row **To tidy** (only shown when something waits) |

## Filed for you: notices and undo

When the assistant files something, a notice appears. It says where the file went. **Put it back** returns the file.

| Where | Name of the list |
|---|---|
| ERI Archive on Android | **Moved by ERI** |
| ERI Files on the Mac | **Filed for you** |

- File names are not shown in the list on purpose.
- If you moved the file yourself since, it stays where you put it.
- After some time a notice can no longer be undone, and it says so.
- Undo can be undone too.

See [ERI Archive](eri-archive.md#filed-for-you) for the Downloads folder.

## The daily line

If your administrator turned on the digest (`FILING_DIGEST`), you get **one line a day**, at 18:30 by default. For example:
"3 documents filed, 1 to confirm".

- It shows counts only. No names.
- It is a **push notification** only. Never WhatsApp.
- A quiet day sends nothing.

## The weekly session

Once a week, on Sunday morning by default, the assistant offers **5 minutes** to tidy up. You see a timer.

1. First, the oldest documents waiting in **To sort**.
2. Then **groups** of the same kind, one tap for the whole group. Every item is still listed.
3. Then at most **two rule questions**.
4. Then at most **one audit batch**: things that look misplaced.

It stops at the time limit with a sentence and a count. You can say **Enough** at any moment. Nothing is lost.

The night before, a read-only audit looks for misplaced files, duplicates and empty folders. Duplicates and empty folders are
only **reported**. You remove them yourself.

## Stop

Say or type "stop filing". The assistant asks once to confirm, then turns the filer off. Stopping does not undo what was done.

## What the assistant files from

| Source | What it files |
|---|---|
| Your To sort folder | documents you or an app put there |
| A mail profile for documents | attachments from senders you trust. Others wait for your tap |
| A chat file you asked to keep | saved into **To sort**. Needs `FILING_CHAT_EXPORT=1` |
| A big import | a dropped folder is offered as **one** group in a weekly session. It never makes a card per file |

## What is behind a flag

| Part | Flag |
|---|---|
| The filer: cards and the weekly session | `FILING_MODE` (`off` by default, `propose`, `live`) |
| The four custodian tools of the assistant | `FILING_CUSTODIAN` |
| The daily line and the weekly invitation | `FILING_DIGEST` |
| Keeping a chat file | `FILING_CHAT_EXPORT` |

Administrators: [Filing assistant operations](../operate/filing-assistant.md).
