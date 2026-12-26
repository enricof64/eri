# The assistant and its name

You can call your assistant anything you like. **ERI** stays the name of the software and its apps (ERI Chat, ERI Files, ERI
Code). The **assistant** is the one who talks to you. Its name is yours.

## Choose or change the name

On the web:

1. Open **Settings**, then **Chat**.
2. Find **Assistant name**.
3. Type the name. A preview shows how it greets you.
4. Choose **Save name**.

In the Android app:

1. Open the chat **Settings**.
2. Find **Assistant name**.
3. Type the name and choose **Save**.

To go back, choose **Back to the default** (web) or **Use the default** (app). The first-run screen of the web app also asks
once, and you can skip it and keep ERI.

### What is allowed

| Rule | Detail |
|---|---|
| Length | 1 to 24 characters |
| Characters | letters (any alphabet), digits, spaces, hyphens and apostrophes |
| At least | one letter |
| Not allowed | markup, quotes, braces, invisible or control characters, and a short list of reserved words |

If a name is refused, the message says why: too long, no letter, wrong character, reserved.

## What the default is

ERI looks for a name in this order:

1. Your own name for the assistant.
2. The name your administrator set for the whole server.
3. **ERI**.

Each person on the server can have a different name for their own assistant.

## One name everywhere

The name you pick is used in:

- the chat and the voice pill
- notifications ("Assistant is thinking", "Assistant is listening")
- replies the assistant writes for you by mail or WhatsApp, and their signature
- the prompts the assistant works from
- the apps and the web

Places that talk about the **software** keep the word ERI: ERI Brain, ERI Code, "authorize ERI on GitHub", the ERI command line.
The fixed words "Hey ERI" and "Ehi ERI" stay as they are (see below).

Your administrator can set the default name for the whole server.

## Say its name: the wake word (Android)

The wake word starts a voice session without touching the phone. It lives in the Android app.

### The built-in word

- The built-in wake words are **Hey ERI** and **Ehi ERI**. Pick one in the voice settings.
- They are heard less well than a common English word. The phone's model is English, and "ERI" is recognised about one time in
  three. If it does not answer, say it again.
- The bare word "ERI" alone is never used. It would fire in any chat that mentions it.

### Your own wake word from the assistant's name (experimental)

You say "**Hey** *name*". It is made from your assistant's name.

You need:

- a name with **3 to 20 letters**, Latin letters only. No digits.
- the **wake-word package** downloaded in the app.
- the microphone permission.

Steps:

1. Give your assistant a name (above).
2. Open the voice settings, then **Wake word from my assistant's name**.
3. Choose **Set up my wake word**.
4. Read the consent text and choose **I understand, start**.
5. Record the phrase **three times**. Press **Record**, say it, wait.
6. The phone checks the recordings and shows the result:

| Result | What it means |
|---|---|
| **Heard 3 of 3** | Ready. Choose **Use it** |
| **Heard 2 of 3** | It may need repeating. Use it, or try again |
| Less | Not stored. "Hey ERI" stays active. Try again closer, or choose a longer name |

7. Choose **Say it now** to test it.

Good to know:

- The three recordings are analysed **on the phone** and deleted at once. Only the name and two tuning numbers are kept. **No audio
  and no voice print.**
- **Use it on my other devices** is optional and off by default. It sends the name and the two numbers to your server, for your
  account only. Never audio. It is never added to your memory.
- If you rename the assistant, your wake word goes stale. "Hey ERI" is used again until you set the new one up.
- **Delete my wake word** removes it from the phone and, if you sent it, from the server.
- Short names fire by mistake, so a name under 3 letters is refused. Longer names work better.
- It is **not yet measured** on real voices. The settings for medium and long names are starting points still to confirm in
  the field. If it does not answer, repeat it.

The custom wake word is built for the Android app.
