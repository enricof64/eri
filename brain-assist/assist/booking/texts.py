# SPDX-License-Identifier: MPL-2.0
"""Strings of the public booking pages and of the visitor mails, in `it`, `en` and `fr` (same convention as `server_texts`).

The language is the visitor's (`?lang=` or `Accept-Language`) among the supported ones, else the server's default. A mail is
written in the language the visitor used when booking. Nothing here is ever built from visitor text: the templates take only
values the OWNER wrote (the type's title, the place, the owner's display name) and values the server computed (times, URLs).
"""
from __future__ import annotations

from typing import Any, Dict

from ..lang import SUPPORTED, default_lang

T: Dict[str, Dict[str, str]] = {
    "profile_title": {"en": "Book a time with {name}", "it": "Prenota un appuntamento con {name}", "fr": "Prendre rendez-vous avec {name}"},
    "no_types": {"en": "There is nothing to book here right now.", "it": "Al momento non c'è nulla da prenotare.", "fr": "Il n'y a rien à réserver ici pour le moment."},
    "minutes": {"en": "{n} min", "it": "{n} min", "fr": "{n} min"},
    "pick_day": {"en": "Pick a day", "it": "Scegli un giorno", "fr": "Choisissez un jour"},
    "pick_time": {"en": "Pick a time", "it": "Scegli un orario", "fr": "Choisissez une heure"},
    "tz_note": {"en": "Times are shown in", "it": "Gli orari sono mostrati nel fuso", "fr": "Les heures sont affichées en"},
    "no_slots": {"en": "No free time in this period. Try another day.", "it": "Nessun orario libero in questo periodo. Prova un altro giorno.", "fr": "Aucun créneau libre sur cette période. Essayez un autre jour."},
    "loading": {"en": "Loading…", "it": "Caricamento…", "fr": "Chargement…"},
    "prev": {"en": "Previous", "it": "Precedente", "fr": "Précédent"},
    "next": {"en": "Next", "it": "Successivo", "fr": "Suivant"},
    "f_name": {"en": "Your name", "it": "Il tuo nome", "fr": "Votre nom"},
    "f_email": {"en": "Your email", "it": "La tua email", "fr": "Votre e-mail"},
    "f_note": {"en": "Anything to add? (optional)", "it": "Vuoi aggiungere qualcosa? (facoltativo)", "fr": "Quelque chose à ajouter ? (facultatif)"},
    "optional": {"en": "optional", "it": "facoltativo", "fr": "facultatif"},
    "submit_auto": {"en": "Book this time", "it": "Prenota questo orario", "fr": "Réserver ce créneau"},
    "submit_manual": {"en": "Request this time", "it": "Richiedi questo orario", "fr": "Demander ce créneau"},
    "privacy": {"en": "Your name, email and message are used only to arrange this appointment. They are visible to {name} only and are deleted {days} days after it. You can delete them yourself from the page you get after booking.",
                "it": "Il tuo nome, la tua email e il tuo messaggio servono solo a organizzare questo appuntamento. Li vede solo {name} e vengono cancellati {days} giorni dopo. Puoi cancellarli tu stesso dalla pagina che ricevi dopo la prenotazione.",
                "fr": "Votre nom, votre e-mail et votre message ne servent qu'à organiser ce rendez-vous. Seul(e) {name} les voit et ils sont supprimés {days} jours après. Vous pouvez les supprimer vous-même depuis la page obtenue après la réservation."},
    "human_check": {"en": "Checking that you are a person…", "it": "Verifico che tu sia una persona…", "fr": "Vérification que vous êtes une personne…"},
    "noscript": {"en": "This page needs JavaScript to show the free times.", "it": "Questa pagina ha bisogno di JavaScript per mostrare gli orari liberi.", "fr": "Cette page a besoin de JavaScript pour afficher les créneaux libres."},
    "e_taken": {"en": "That time was just taken. Please pick another.", "it": "Quell'orario è appena stato preso. Scegline un altro.", "fr": "Ce créneau vient d'être pris. Choisissez-en un autre."},
    "e_later": {"en": "Booking is temporarily unavailable. Please try again in a few minutes.", "it": "La prenotazione non è disponibile al momento. Riprova tra qualche minuto.", "fr": "La réservation est momentanément indisponible. Réessayez dans quelques minutes."},
    "e_rate": {"en": "Too many attempts. Please wait a little and try again.", "it": "Troppi tentativi. Attendi un po' e riprova.", "fr": "Trop de tentatives. Patientez un peu puis réessayez."},
    "e_invalid": {"en": "Please check your details and try again.", "it": "Controlla i tuoi dati e riprova.", "fr": "Vérifiez vos informations puis réessayez."},
    "e_generic": {"en": "Something went wrong. Please try again.", "it": "Qualcosa è andato storto. Riprova.", "fr": "Une erreur est survenue. Réessayez."},
    "notfound_title": {"en": "Not found", "it": "Non trovato", "fr": "Introuvable"},
    "notfound_body": {"en": "This page does not exist or is no longer available.", "it": "Questa pagina non esiste o non è più disponibile.", "fr": "Cette page n'existe pas ou n'est plus disponible."},
    "st_confirmed": {"en": "You are booked", "it": "Prenotazione confermata", "fr": "Réservation confirmée"},
    "st_pending": {"en": "Request sent", "it": "Richiesta inviata", "fr": "Demande envoyée"},
    "st_pending_body": {"en": "{name} will confirm it. Keep this page: it shows the answer.", "it": "{name} la confermerà. Conserva questa pagina: mostra la risposta.", "fr": "{name} la confirmera. Gardez cette page : elle affiche la réponse."},
    "st_declined": {"en": "Not accepted", "it": "Non accettata", "fr": "Non acceptée"},
    "st_cancelled": {"en": "Cancelled", "it": "Annullata", "fr": "Annulée"},
    "st_expired": {"en": "Expired", "it": "Scaduta", "fr": "Expirée"},
    "st_failed": {"en": "Could not be booked", "it": "Non è stato possibile prenotare", "fr": "Réservation impossible"},
    "when": {"en": "When", "it": "Quando", "fr": "Quand"},
    "where": {"en": "Where", "it": "Dove", "fr": "Où"},
    "keep_link": {"en": "Keep this page's address: it is the only way to change or cancel.", "it": "Conserva l'indirizzo di questa pagina: è l'unico modo per modificare o annullare.", "fr": "Gardez l'adresse de cette page : c'est le seul moyen de modifier ou d'annuler."},
    "download_ics": {"en": "Add to my calendar (.ics)", "it": "Aggiungi al mio calendario (.ics)", "fr": "Ajouter à mon agenda (.ics)"},
    "cancel": {"en": "Cancel this booking", "it": "Annulla la prenotazione", "fr": "Annuler la réservation"},
    "reschedule": {"en": "Pick another time", "it": "Scegli un altro orario", "fr": "Choisir un autre créneau"},
    "forget": {"en": "Delete my data", "it": "Cancella i miei dati", "fr": "Supprimer mes données"},
    "forget_sure": {"en": "This cancels the booking and deletes your name, email and message now.", "it": "Annulla la prenotazione e cancella subito nome, email e messaggio.", "fr": "Cela annule la réservation et supprime immédiatement votre nom, e-mail et message."},
    "purged": {"en": "Your details have been deleted.", "it": "I tuoi dati sono stati cancellati.", "fr": "Vos informations ont été supprimées."},
    "done": {"en": "Done.", "it": "Fatto.", "fr": "C'est fait."},
    # mails: fixed texts, never built from what a visitor typed
    "m_subject_confirmed": {"en": "Booking confirmed: {title}", "it": "Prenotazione confermata: {title}", "fr": "Réservation confirmée : {title}"},
    "m_subject_declined": {"en": "Booking not accepted: {title}", "it": "Prenotazione non accettata: {title}", "fr": "Réservation non acceptée : {title}"},
    "m_subject_cancelled": {"en": "Booking cancelled: {title}", "it": "Prenotazione annullata: {title}", "fr": "Réservation annulée : {title}"},
    "m_confirmed": {"en": "Your booking is confirmed.\n\n{title}\n{when}\n{where}\nWith: {name}\n\nChange or cancel it here:\n{url}\n\nThe attached file adds it to your calendar.\n\nThis message was sent automatically because someone entered this address in a booking form. If it was not you, ignore it: nothing else will be sent.",
                    "it": "La tua prenotazione è confermata.\n\n{title}\n{when}\n{where}\nCon: {name}\n\nModificala o annullala qui:\n{url}\n\nIl file allegato la aggiunge al tuo calendario.\n\nQuesto messaggio è automatico: qualcuno ha inserito questo indirizzo in un modulo di prenotazione. Se non sei stato tu, ignoralo: non riceverai altro.",
                    "fr": "Votre réservation est confirmée.\n\n{title}\n{when}\n{where}\nAvec : {name}\n\nModifiez-la ou annulez-la ici :\n{url}\n\nLe fichier joint l'ajoute à votre agenda.\n\nCe message est automatique : quelqu'un a saisi cette adresse dans un formulaire de réservation. Si ce n'était pas vous, ignorez-le : rien d'autre ne sera envoyé."},
    "m_declined": {"en": "Your booking request was not accepted.\n\n{title}\n{when}\nWith: {name}\n\nYou are welcome to pick another time:\n{url}\n\nThis message was sent automatically because someone entered this address in a booking form. If it was not you, ignore it.",
                   "it": "La tua richiesta di prenotazione non è stata accettata.\n\n{title}\n{when}\nCon: {name}\n\nPuoi scegliere un altro orario:\n{url}\n\nQuesto messaggio è automatico: qualcuno ha inserito questo indirizzo in un modulo di prenotazione. Se non sei stato tu, ignoralo.",
                   "fr": "Votre demande de réservation n'a pas été acceptée.\n\n{title}\n{when}\nAvec : {name}\n\nVous pouvez choisir un autre créneau :\n{url}\n\nCe message est automatique : quelqu'un a saisi cette adresse dans un formulaire de réservation. Si ce n'était pas vous, ignorez-le."},
    "m_cancelled": {"en": "Your booking was cancelled.\n\n{title}\n{when}\nWith: {name}\n\nPick another time if you like:\n{url}\n\nThis message was sent automatically because someone entered this address in a booking form. If it was not you, ignore it.",
                    "it": "La tua prenotazione è stata annullata.\n\n{title}\n{when}\nCon: {name}\n\nSe vuoi, scegli un altro orario:\n{url}\n\nQuesto messaggio è automatico: qualcuno ha inserito questo indirizzo in un modulo di prenotazione. Se non sei stato tu, ignoralo.",
                    "fr": "Votre réservation a été annulée.\n\n{title}\n{when}\nAvec : {name}\n\nChoisissez un autre créneau si vous le souhaitez :\n{url}\n\nCe message est automatique : quelqu'un a saisi cette adresse dans un formulaire de réservation. Si ce n'était pas vous, ignorez-le."},
    # owner pushes (about a visitor, but never with the visitor's text)
    "p_new_title": {"en": "New booking request", "it": "Nuova richiesta di prenotazione", "fr": "Nouvelle demande de réservation"},
    "p_new_body": {"en": "{title} on {when}: approve or decline it.", "it": "{title} il {when}: approvala o rifiutala.", "fr": "{title} le {when} : acceptez-la ou refusez-la."},
    "p_booked_title": {"en": "New booking", "it": "Nuova prenotazione", "fr": "Nouvelle réservation"},
    "p_booked_body": {"en": "{title} on {when}.", "it": "{title} il {when}.", "fr": "{title} le {when}."},
    "p_cancel_title": {"en": "Booking cancelled by the visitor", "it": "Prenotazione annullata dal visitatore", "fr": "Réservation annulée par le visiteur"},
    "p_cancel_body": {"en": "{title} on {when}.", "it": "{title} il {when}.", "fr": "{title} le {when}."},
    "p_conflict_title": {"en": "Booking overlaps another event", "it": "La prenotazione si sovrappone a un altro evento", "fr": "La réservation chevauche un autre événement"},
    "p_conflict_body": {"en": "{title} on {when}: someone added an event at the same time. Check your calendar.", "it": "{title} il {when}: qualcuno ha aggiunto un evento alla stessa ora. Controlla l'agenda.", "fr": "{title} le {when} : un événement a été ajouté au même moment. Vérifiez votre agenda."},
    "p_failed_title": {"en": "A booking could not be written to your calendar", "it": "Una prenotazione non è stata scritta nel calendario", "fr": "Une réservation n'a pas pu être écrite dans l'agenda"},
    "p_failed_body": {"en": "{title} on {when}: the visitor was asked to pick another time.", "it": "{title} il {when}: al visitatore è stato chiesto di scegliere un altro orario.", "fr": "{title} le {when} : le visiteur a été invité à choisir un autre créneau."},
}


def pick(raw: Any) -> str:
    """The language for a visitor: `?lang=xx`, else the first supported tag of `Accept-Language`, else the server's."""
    s = str(raw or "").lower()
    for part in s.replace(";", ",").split(","):
        tag = part.strip()[:2]
        if tag in SUPPORTED:
            return tag
    return default_lang()


def t(key: str, lang: str, **kw: Any) -> str:
    row = T[key]
    s = row.get(lang) or row["en"]
    return s.format(**kw) if kw else s


def page_strings(lang: str) -> Dict[str, str]:
    """What the browser script needs (a small subset, JSON in a data attribute)."""
    keys = ("minutes", "pick_day", "pick_time", "no_slots", "loading", "prev", "next", "human_check", "e_taken", "e_later",
            "e_rate", "e_invalid", "e_generic", "tz_note", "done", "f_name", "f_email", "f_note", "submit_auto", "submit_manual")
    return {k: t(k, lang) for k in keys}
