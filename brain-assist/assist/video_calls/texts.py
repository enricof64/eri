# SPDX-License-Identifier: MPL-2.0
"""Strings of the public guest page of a video call, in `en`, `it` and `fr` (same convention as `booking/texts.py`).

The language is the visitor's (`?lang=` or `Accept-Language`) among the supported ones, else the server's default. Nothing here
is built from a visitor's text or from the call's title: the page shows those through `textContent` only."""
from __future__ import annotations

from typing import Any, Dict

from ..lang import SUPPORTED, default_lang

T: Dict[str, Dict[str, str]] = {
    'page_title': {"en": 'Video call', "it": 'Videochiamata', "fr": 'Appel vidéo'},
    'join_h': {"en": 'Join the call', "it": 'Entra nella chiamata', "fr": "Rejoindre l'appel"},
    'name_label': {"en": 'Your name (optional)', "it": 'Il tuo nome (facoltativo)', "fr": 'Votre nom (facultatif)'},
    'password_label': {"en": 'Call password', "it": 'Password della chiamata', "fr": "Mot de passe de l'appel"},
    'join': {"en": 'Join', "it": 'Entra', "fr": 'Rejoindre'},
    'join_audio': {"en": 'Join with audio only', "it": "Entra solo con l'audio", "fr": 'Rejoindre avec le son seul'},
    'checking': {"en": 'Checking the link…', "it": 'Controllo del link…', "fr": 'Vérification du lien…'},
    'waiting': {"en": 'Waiting for the host to let you in…', "it": "In attesa che l'organizzatore ti faccia entrare…", "fr": "En attente que l'organisateur vous laisse entrer…"},
    'denied': {"en": 'The host did not let you in.', "it": "L'organizzatore non ti ha fatto entrare.", "fr": "L'organisateur ne vous a pas laissé entrer."},
    'ended': {"en": 'This call has ended or the link has expired.', "it": 'Questa chiamata è finita o il link è scaduto.', "fr": 'Cet appel est terminé ou le lien a expiré.'},
    'replaced': {"en": 'This link was replaced by a newer one. Ask the host for the new link.', "it": "Questo link è stato sostituito da uno nuovo. Chiedi il nuovo link all'organizzatore.", "fr": "Ce lien a été remplacé par un plus récent. Demandez le nouveau lien à l'organisateur."},
    'invalid': {"en": 'This link is not valid.', "it": 'Questo link non è valido.', "fr": "Ce lien n'est pas valide."},
    'incomplete': {"en": 'This link is incomplete: the encryption key is missing. Ask the host to send the whole link again.', "it": "Questo link è incompleto: manca la chiave di cifratura. Chiedi all'organizzatore di rimandarlo intero.", "fr": "Ce lien est incomplet : la clé de chiffrement manque. Demandez à l'organisateur de renvoyer le lien entier."},
    'e_password': {"en": 'Wrong password.', "it": 'Password sbagliata.', "fr": 'Mot de passe incorrect.'},
    'e_rate': {"en": 'Too many attempts. Wait a little and try again.', "it": "Troppi tentativi. Attendi un po' e riprova.", "fr": 'Trop de tentatives. Patientez un peu puis réessayez.'},
    'e_full': {"en": 'This call is full.', "it": 'Questa chiamata è al completo.', "fr": 'Cet appel est complet.'},
    'e_generic': {"en": 'Something went wrong. Please try again.', "it": 'Qualcosa è andato storto. Riprova.', "fr": 'Une erreur est survenue. Réessayez.'},
    'e_unavailable': {"en": 'Video calls are not available right now.', "it": 'Le videochiamate non sono disponibili al momento.', "fr": 'Les appels vidéo ne sont pas disponibles pour le moment.'},
    'e_browser': {"en": 'This browser cannot do encrypted calls. Try a recent Chrome, Firefox or Safari.', "it": 'Questo browser non supporta le chiamate cifrate. Prova una versione recente di Chrome, Firefox o Safari.', "fr": 'Ce navigateur ne gère pas les appels chiffrés. Essayez une version récente de Chrome, Firefox ou Safari.'},
    'e_media': {"en": 'Camera or microphone access is blocked. Allow it in your browser settings, or join without it.', "it": "L'accesso a fotocamera o microfono è bloccato. Consentilo nelle impostazioni del browser, oppure entra senza.", "fr": "L'accès à la caméra ou au micro est bloqué. Autorisez-le dans les réglages du navigateur, ou rejoignez sans."},
    'e_nojs': {"en": 'This page needs JavaScript to run the call.', "it": 'Questa pagina ha bisogno di JavaScript per fare la chiamata.', "fr": "Cette page a besoin de JavaScript pour passer l'appel."},
    'connecting': {"en": 'Connecting…', "it": 'Connessione…', "fr": 'Connexion…'},
    'reconnecting': {"en": 'Connection lost, reconnecting…', "it": 'Connessione persa, riconnessione…', "fr": 'Connexion perdue, reconnexion…'},
    'alone': {"en": 'You are the only one here for now.', "it": 'Per ora ci sei solo tu.', "fr": 'Vous êtes seul(e) pour le moment.'},
    'count': {"en": '{n} in the call', "it": '{n} nella chiamata', "fr": "{n} dans l'appel"},
    'you': {"en": 'You', "it": 'Tu', "fr": 'Vous'},
    'mic_on': {"en": 'Mute microphone', "it": 'Disattiva il microfono', "fr": 'Couper le micro'},
    'mic_off': {"en": 'Turn microphone on', "it": 'Attiva il microfono', "fr": 'Activer le micro'},
    'cam_on': {"en": 'Turn camera off', "it": 'Spegni la fotocamera', "fr": 'Couper la caméra'},
    'cam_off': {"en": 'Turn camera on', "it": 'Accendi la fotocamera', "fr": 'Activer la caméra'},
    'audio_only': {"en": 'Audio only', "it": 'Solo audio', "fr": 'Son seul'},
    'low_bw': {"en": 'Low bandwidth', "it": 'Poca banda', "fr": 'Faible débit'},
    'leave': {"en": 'Leave', "it": 'Esci', "fr": 'Quitter'},
    'left': {"en": 'You left the call.', "it": 'Sei uscito dalla chiamata.', "fr": "Vous avez quitté l'appel."},
    'rejoin': {"en": 'Join again', "it": 'Rientra', "fr": 'Rejoindre à nouveau'},
    'recording': {"en": 'The host is recording this call.', "it": "L'organizzatore sta registrando questa chiamata.", "fr": "L'organisateur enregistre cet appel."},
    'e2ee_on': {"en": 'End-to-end encrypted', "it": 'Cifrata end-to-end', "fr": 'Chiffré de bout en bout'},
    'e2ee_off': {"en": 'Not end-to-end encrypted', "it": 'Non cifrata end-to-end', "fr": 'Non chiffré de bout en bout'},
    'network_bad': {"en": 'Your connection is weak. Audio only may help.', "it": 'La tua connessione è debole. Il solo audio può aiutare.', "fr": 'Votre connexion est faible. Le son seul peut aider.'},
    'rec_start': {"en": 'Start recording', "it": 'Avvia la registrazione', "fr": "Démarrer l'enregistrement"},
    'rec_stop': {"en": 'Stop recording', "it": 'Ferma la registrazione', "fr": "Arrêter l'enregistrement"},
    'e2ee_note_on': {"en": 'This call is end-to-end encrypted: the key is in your link and never leaves your browser.', "it": 'Questa chiamata è cifrata end-to-end: la chiave è nel tuo link e non lascia mai il browser.', "fr": 'Cet appel est chiffré de bout en bout : la clé est dans votre lien et ne quitte jamais votre navigateur.'},
    'e2ee_note_off': {"en": 'This call is not end-to-end encrypted.', "it": 'Questa chiamata non è cifrata end-to-end.', "fr": "Cet appel n'est pas chiffré de bout en bout."},
}


def pick(raw: Any) -> str:
    """The language for a visitor: `?lang=xx`, else the first supported tag of `Accept-Language`, else the server's."""
    s = str(raw or "").lower()
    for part in s.replace(";", ",").split(","):
        tag = part.strip()[:2]
        if tag in SUPPORTED:
            return tag
    return default_lang()


def bundle(lang: str) -> Dict[str, str]:
    """Every string of the page in one language (English where one is missing): the page reads it as JSON."""
    return {k: (row.get(lang) or row["en"]) for k, row in T.items()}
