# SPDX-License-Identifier: AGPL-3.0-only
"""Generates the test set: Italian sentences (Kokoro) + noise at various SNRs, 16 kHz mono."""
import io, json, os, wave
import numpy as np, httpx

OUT = "/tmp/stt-noise-test"
os.makedirs(OUT + "/clean", exist_ok=True)
os.makedirs(OUT + "/mix", exist_ok=True)
TTS = "http://localhost:8885/v1/audio/speech"
KOK = "speaches-ai/Kokoro-82M-v1.0-ONNX"

SENT = [
    "Eri, spegni tutte le luci del soggiorno e accendi la lampada dello studio.",
    "Aggiungi al calendario di famiglia il dodici marzo alle venti cena da Bob.",
    "Quali sono le previsioni meteo per domani a Bologna?",
    "Ricordami di controllare i backup del server domattina.",
    "Carica le foto di ieri su Immich e mandami il link su Nextcloud.",
    "Manda un messaggio ad Alice: arrivo tra dieci minuti, sono in metro.",
    "Metti un po' di musica rilassante su Navidrome in salotto.",
    "Che temperatura c'è in camera da letto adesso?",
    "Imposta una sveglia alle sette meno un quarto per domani mattina.",
    "Cerca sul web gli orari del treno da Milano a Napoli di venerdì.",
    "Aggiungi latte, uova e pane alla lista della spesa su Vikunja.",
    "Eri, quanto spazio libero resta sul disco del server?",
]
BABBLE = [
    ("im_nicola", "Allora ci vediamo domani sera al ristorante, porto anche mia sorella."),
    ("if_sara", "No guarda, il treno era in ritardo di mezz'ora e nessuno diceva niente."),
    ("ff_siwis", "Je pense qu'on devrait partir plus tot pour eviter les bouchons du matin."),
    ("am_adam", "I told him the meeting was moved to Thursday but he never listens."),
    ("bf_emma", "Two cappuccinos and a croissant please, and can I have the receipt."),
    ("im_nicola", "Hai visto la partita ieri? Che rigore assurdo all'ultimo minuto."),
]


def tts(voice, text):
    r = httpx.post(TTS, json={"model": KOK, "voice": voice, "input": text, "response_format": "wav", "speed": 1.05}, timeout=120)
    r.raise_for_status()
    with wave.open(io.BytesIO(r.content)) as w:
        sr = w.getframerate(); x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    n = int(len(x) * 16000 / sr)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def save(path, x):
    x = np.clip(x, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((x * 32767).astype(np.int16).tobytes())


def rms(x):
    return float(np.sqrt(np.mean(x ** 2)) + 1e-9)


def pink(n, rng):
    w = rng.standard_normal(n)
    f = np.fft.rfft(w); k = np.arange(len(f)); k[0] = 1
    return np.fft.irfft(f / np.sqrt(k), n).astype(np.float32)


rng = np.random.default_rng(7)
babble_src = [tts(v, t) for v, t in BABBLE]


def babble(n):
    out = np.zeros(n, np.float32)
    for s in babble_src:
        rep = np.tile(s, int(np.ceil(n / len(s))) + 1)
        off = rng.integers(0, len(s))
        out += rep[off:off + n] * rng.uniform(0.6, 1.0)
    return out


def street(n):
    # rumore di traffico: rosa filtrato basso + rombo modulato
    p = pink(n, rng)
    t = np.arange(n) / 16000
    return p * (0.7 + 0.3 * np.sin(2 * np.pi * 0.2 * t))


refs = {}
for i, s in enumerate(SENT):
    v = "if_sara" if i % 2 == 0 else "im_nicola"
    x = tts(v, s)
    # 400 ms before and 500 ms after, like the VAD pre-roll and tail
    x = np.concatenate([np.zeros(6400, np.float32), x, np.zeros(8000, np.float32)])
    x = x / rms(x) * 0.08
    save(f"{OUT}/clean/s{i:02d}.wav", x)
    refs[f"s{i:02d}"] = s
    for kind in ("babble", "street"):
        nz = babble(len(x)) if kind == "babble" else street(len(x))
        speech_rms = rms(x[x != 0])
        for snr in (15, 5, 0):
            mix = x + nz / rms(nz) * speech_rms / (10 ** (snr / 20))
            save(f"{OUT}/mix/s{i:02d}_{kind}_{snr}.wav", mix)
# solo rumore (nessuna parola): cosa inventa Whisper?
for j in range(6):
    n = 16000 * 2
    nz = babble(n) if j % 2 == 0 else street(n)
    save(f"{OUT}/mix/noise{j}_{'babble' if j % 2 == 0 else 'street'}.wav", nz / rms(nz) * 0.03)
json.dump(refs, open(f"{OUT}/refs.json", "w"), ensure_ascii=False, indent=1)
print("ok", len(os.listdir(OUT + "/mix")))
