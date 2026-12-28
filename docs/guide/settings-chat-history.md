# Settings: chat history

Where: web dashboard, **Settings, Chat** (the card with your chat preferences), block **Chat history**.

- **Keep chats for**: how many days ERI keeps your chats. Leave the field empty to use the server default, or type `0` to keep
  them forever. This is your own choice; it does not change other people's chats.
- **Download all chats**: one JSON file with every chat and folder you can see. It contains your conversations, so keep it private.
- **Import chats from a file**: pick a file you downloaded here (or the export of a single chat). The page checks the file first and
  tells you how many chats it found. Importing **adds** chats to your personal space; nothing is replaced or merged.

Notes:

- Import always goes to your personal space, even if a work space is open.
- A work space's own retention is set by that space's owner or an administrator.
- These are the same routes the apps use (`GET/PUT /v1/history/settings`, `GET /v1/history/export`, `POST /v1/history/import`),
  so a file exported from the web can be imported on a phone and the other way round.
- Importing the export of another assistant (ChatGPT, Claude, Google) is a different screen: **Settings, Profile, Introduction**.
