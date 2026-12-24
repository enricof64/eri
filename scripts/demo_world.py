# SPDX-License-Identifier: MPL-2.0
"""demo_world: the invented household behind every module of the demo server. Pure: no network, no clock of its own.

    from demo_world import build_world
    world = build_world(anchor=datetime.date(2026, 12, 24))      # the same bytes for the same anchor, always

`build_world(anchor, seed)` is a function of its two arguments and nothing else: a seeded `random.Random`, dates counted
back and forward from `anchor` (the nightly job passes today, the tests pin a day), no `random` module state, no `time`.
It returns plain dicts and bytes; the loaders (`demo-seed.py`, `demo-seed-finance.py`, `demo-seed-files.py`) decide how
each part reaches its module. Standard library only, so the file can be piped into a container next to a loader.

Everything is invented. People are alice, bob and their circle; addresses are `@example.org` / `@example.test` (the
`@eri-demo.example` domain stays the ownership marker of the two accounts); phone numbers are the reserved
`+1 555 01xx` range; money is in EUR with no IBAN; images are generated gradients. No real name, host, address or file.
"""
import csv
import datetime as dt
import hashlib
import io
import json
import random
import struct
import zlib
from email.message import EmailMessage
from email.utils import format_datetime

SEED = 20261224
ALICE, BOB, FAMILY = "demo-alice", "demo-bob", "demo-family"
REVIEWER = "demo-reviewer"         # the throwaway account of the store reviewers (scripts/demo-reviewer.py)
UID_DOMAIN = "eri-demo.example"          # event uids and message ids: not a real host, and our marker

# ── people around the household (contacts) ────────────────────────────────────
# (key, first, last, nickname, birthday MM-DD, birth year, phone suffix, e-mail local, company, job, relation, description)
CIRCLE = [
    ("carla", "Carla", "Verdana", "", "03-14", 1991, "0111", "carla.verdana", "Nordwick Labs", "Designer", "friend", "Friend from university; lives two streets away."),
    ("dario", "Dario", "Selva", "Dari", "07-02", 1988, "0112", "dario.selva", "Quarzo Systems", "Engineer", "friend", "Hiking partner of Bob."),
    ("elena", "Elena", "Marenzo", "", "11-23", 1964, "0113", "elena.marenzo", "", "Retired teacher", "mother", "Alice's mother. Likes the Sunday dinner at 13:00."),
    ("fabio", "Fabio", "Lindenmoor", "", "05-30", 1962, "0114", "fabio.lindenmoor", "", "Retired carpenter", "father", "Alice's father."),
    ("giulia", "Giulia", "Orbit", "", "09-09", 1993, "0115", "giulia.orbit", "Wavecrest Fibre", "Support agent", "colleague", "Bob's contact at the internet provider."),
    ("hugo", "Hugo", "Kestrel", "", "01-19", 1985, "0116", "hugo.kestrel", "Aerolux Heating", "Technician", "service", "Does the yearly boiler inspection."),
    ("irene", "Irene", "Borea", "", "12-31", 1979, "0117", "irene.borea", "", "Neighbour", "neighbour", "Has the spare house key (number 14)."),
    ("luca", "Luca", "Cinevela", "", "04-11", 1995, "0118", "luca.cinevela", "Voltara", "Account manager", "service", "Electricity contract contact."),
    ("marta", "Marta", "Verdana", "", "08-05", 1990, "0119", "marta.verdana", "Nordwick Labs", "Product lead", "colleague", "Alice's manager."),
    ("nico", "Nico", "Selva", "", "02-27", 2012, "0120", "nico.selva", "", "Student", "family", "Dario's son; Bob teaches him to hike."),
    ("olga", "Olga", "Marlin", "", "10-17", 1970, "0121", "olga.marlin", "Marlin Insurance", "Agent", "service", "Car insurance agent."),
    ("pietro", "Pietro", "Roccaverde", "", "06-21", 1983, "0122", "pietro.roccaverde", "", "Hut keeper", "other", "Runs the first hut on the coastal path."),
]
# who of the circle belongs to whom (the shared family book is the union)
OWNER_OF = {"carla": ALICE, "dario": BOB, "elena": ALICE, "fabio": ALICE, "giulia": BOB, "hugo": ALICE,
            "irene": FAMILY, "luca": ALICE, "marta": ALICE, "nico": BOB, "olga": BOB, "pietro": BOB}

INTERACTION_TOPICS = [
    ("Coffee", "Coffee and a long chat; talked about the autumn plans."),
    ("Phone call", "Short call to arrange the weekend."),
    ("Dinner", "Dinner at the usual place; nothing special to remember."),
    ("Lent a book", "Lent the book about the coastal path; to be returned in a month."),
    ("Video call", "Caught up on work; promised to send the photos."),
    ("Walk", "Walked along the river, about 6 km."),
]

TASK_TEMPLATES = {
    ALICE: [
        ("Call Aerolux about the October boiler inspection", 3, 3, ["home"], "Contract DEMO-BM-2041: they write back with a date."),
        ("Renew the library card", 10, 1, ["errands"], ""),
        ("Send the quarterly report draft to Marta", 2, 3, ["work"], "Figures from the Voltara bill are not needed."),
        ("Buy a birthday present for Elena", 20, 2, ["family"], "Something for the garden."),
        ("Book the dentist", 14, 2, ["health"], ""),
        ("Clean the pump filter of the washing machine", 5, 1, ["home"], "Behind the bottom flap (error code F05)."),
        ("Plan the weekend at Lake Verdana", 25, 1, ["travel"], "bookings@verdana-cottage.example.com"),
        ("Read the notes of the product meeting", -1, 2, ["work"], "Overdue on purpose: a demo of the overdue list."),
        ("Water the plants while Irene is away", 6, 0, ["home"], ""),
        ("Archive the 2025 receipts", 40, 0, ["admin"], "Into the blue folder."),
    ],
    BOB: [
        ("Book the first hut on the coastal path", 8, 3, ["travel"], "Tell Pietro about the peanut allergy."),
        ("Pay the internet bill", 4, 2, ["finance"], "Wavecrest Fibre, DEMO-WF-0332."),
        ("Service the bike", 12, 1, ["errands"], ""),
        ("Renew the car insurance (1 January)", 9, 3, ["finance"], "Write to the agent at least 30 days before."),
        ("Return the book to Carla", 30, 0, ["errands"], ""),
        ("Pack the first-aid kit", 18, 1, ["travel"], ""),
        ("Call Dario about the Sunday route", 1, 2, ["friends"], ""),
        ("Check the washing machine warranty receipt", 60, 0, ["home"], "Valid until June 2028."),
        ("Update the CV", 45, 1, ["work"], ""),
        ("Sort the photos of the last trip", -3, 0, ["admin"], "Overdue on purpose."),
    ],
    FAMILY: [
        ("Put the recycling bins out (Wednesday evening)", 1, 1, ["home"], "Recurring: every week."),
        ("Family dinner on Sunday at 13:00", 3, 2, ["family"], ""),
        ("Choose the new streaming plan (Cinevela)", 21, 0, ["admin"], ""),
        ("Fridge Borea F-12: check the compressor warranty", 90, 0, ["home"], "5 years on the compressor."),
        ("Shopping list: pasta, tomatoes, olive oil, coffee", 1, 0, ["shopping"], ""),
    ],
}

NOTE_TEMPLATES = {
    ALICE: [
        ("Product meeting, notes", "Work", "# Product meeting\n\n- Roadmap for the winter: three themes, one owner each.\n- Marta wants a one-page summary by Friday.\n- Open question: who writes the release notes?\n"),
        ("Gift ideas", "Personal", "# Gift ideas\n\n- Elena: a small greenhouse for the balcony\n- Fabio: a good set of chisels\n- Carla: the film festival pass\n"),
        ("Recipe: tomato soup", "Kitchen", "# Tomato soup\n\n1. Roast 1 kg of tomatoes with garlic for 40 minutes.\n2. Blend with basil and a splash of olive oil.\n3. Serve with toasted bread.\n"),
        ("Boiler: what to ask Hugo", "Home", "# Boiler questions\n\n- Is the Selva B-20 still efficient at this age?\n- Annual inspection: one visit, how long?\n- Cancellation: written notice, see the contract.\n"),
        ("Weekend at Lake Verdana", "Travel", "# Lake Verdana\n\nBooking through the cottage page. Bring towels, the board game and the good coffee.\n"),
        ("Reading list", "Personal", "# Reading list\n\n- The coastal path guide (lent by Dario)\n- A book about small gardens\n- Something light for the train\n"),
    ],
    BOB: [
        ("Hiking trip, packing list", "Travel", "# Packing list\n\n- Rain jacket\n- 2 litres of water\n- First-aid kit\n- Snacks without peanuts (allergy!)\n"),
        ("Bike service checklist", "Home", "# Bike service\n\n- Chain and brakes\n- Tyre pressure 4.5 bar\n- New lights\n"),
        ("Ideas for the CV", "Work", "# CV\n\nHighlight the migration project at Quarzo Systems; shorten the first page.\n"),
        ("Washing machine error codes", "Home", "# Orbit WM-2\n\nF02 water inlet, F05 drain pump blocked, F13 door lock.\n"),
        ("Route notes: Roccaverde to Marenzo", "Travel", "# Coastal path\n\n18 km, 6 hours, two huts. Start at 7:30 from the station car park.\n"),
    ],
}

CHAT_SAMPLES = {
    ALICE: [
        ("What does my boiler contract say about cancellation?", [
            ("user", "What does my boiler contract say about cancellation?"),
            ("assistant", "In the Aerolux Heating contract (No. DEMO-BM-2041) you cancel in writing, with the notice written in the contract. I can read the exact clause if you want."),
            ("user", "Yes please, and remind me when the next inspection is due."),
            ("assistant", "The inspection is yearly, in October. I added no reminder: say the word and I will create a task."),
        ]),
        ("Plan a weekend at Lake Verdana", [
            ("user", "Help me plan a quiet weekend at Lake Verdana."),
            ("assistant", "Friday evening arrival, Saturday a walk on the lake path and dinner at the cottage, Sunday slow breakfast and back by 16:00. Do you want a packing list?"),
        ]),
        ("Summarise my week", [
            ("user", "Summarise my week."),
            ("assistant", "Three tasks are open, one is overdue (the product meeting notes). You have the family dinner on Sunday at 13:00."),
        ]),
    ],
    BOB: [
        ("Until when is the washing machine under warranty?", [
            ("user", "Until when is the washing machine under warranty?"),
            ("assistant", "The Orbit WM-2 is covered for 24 months, until June 2028. The receipt is on file."),
        ]),
        ("Hiking trip checklist", [
            ("user", "Make me a checklist for the coastal path."),
            ("assistant", "Rain jacket, 2 litres of water, first-aid kit, snacks without peanuts. Book the first hut by 1 September."),
        ]),
        ("Compare my internet plan", [
            ("user", "Is my internet plan still a good deal after the first year?"),
            ("assistant", "After 12 months the Fibre 500 plan goes from 29.90 to 39.90 euro per month. The notice period is 60 days, by e-mail."),
        ]),
    ],
}

# Calls and message threads: there is NO server-side store for these in the demo (the apps read the phone's own
# call log and message store, or a Matrix homeserver). They are generated so the demo of an app or a screenshot
# tool can load them; the seeder only writes them to the export folder.
CALLS = [("carla", "in", 184), ("elena", "out", 612), ("hugo", "in", 95), ("dario", "missed", 0), ("marta", "out", 240),
         ("irene", "in", 51), ("luca", "out", 133), ("giulia", "missed", 0)]
THREADS = [
    ("carla", [("them", "Are we still on for coffee on Thursday?"), ("me", "Yes! 17:30 at the usual place."), ("them", "Perfect, see you there.")]),
    ("dario", [("them", "Route for Sunday: Roccaverde to Marenzo, 18 km."), ("me", "Count me in, I will bring the first-aid kit.")]),
    ("elena", [("them", "Dinner on Sunday at 13:00, do not be late."), ("me", "Never. Can I bring the dessert?"), ("them", "Of course.")]),
    ("hugo", [("them", "The inspection is booked for the second week of October."), ("me", "Thank you, noted.")]),
]


# ── small deterministic helpers ───────────────────────────────────────────────

def _png(w: int, h: int, c1, c2) -> bytes:
    """A w x h RGB gradient PNG, built by hand (zlib + struct): an invented 'photo'."""
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            t = (x + y) / float(w + h - 2 or 1)
            row += bytes(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _add_months(d: dt.date, n: int) -> dt.date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def _next_birthday(anchor: dt.date, mmdd: str) -> dt.date:
    m, d = int(mmdd[:2]), int(mmdd[3:])
    for y in (anchor.year, anchor.year + 1):
        try:
            c = dt.date(y, m, d)
        except ValueError:
            c = dt.date(y, m, 28)
        if c >= anchor:
            return c
    raise AssertionError


def _iso(d: dt.date) -> str:
    return d.isoformat()


# ── modules ───────────────────────────────────────────────────────────────────

def _contacts(anchor):
    out = []
    for key, first, last, nick, mmdd, year, ph, mail, company, job, rel, desc in CIRCLE:
        out.append({"key": key, "owner": OWNER_OF[key], "first_name": first, "last_name": last, "nickname": nick,
                    "birthdate": f"{year}-{mmdd}", "phone": f"+1 555 {ph}", "email": f"{mail}@example.org",
                    "company": company, "job": job, "relation": rel, "description": desc})
    return out


def _interactions(rng, anchor, contacts):
    """Notes and activities per contact, dated in the last 150 days, plus a reminder for each birthday."""
    notes, acts, reminders = [], [], []
    for c in contacts:
        for i in range(rng.randint(1, 3)):
            ago = rng.randint(3, 150)
            title, body = INTERACTION_TOPICS[rng.randrange(len(INTERACTION_TOPICS))]
            acts.append({"contact": c["key"], "owner": c["owner"], "summary": f"{title} with {c['first_name']}",
                         "description": body, "happened_at": _iso(anchor - dt.timedelta(days=ago))})
        notes.append({"contact": c["key"], "owner": c["owner"],
                      "body": f"{c['first_name']}: {c['description']} Relation: {c['relation']}."})
        reminders.append({"contact": c["key"], "owner": c["owner"], "title": f"Birthday of {c['first_name']} {c['last_name']}",
                          "initial_date": _iso(_next_birthday(anchor, c["birthdate"][5:])), "frequency_type": "year",
                          "frequency_number": 1})
    return notes, acts, reminders


def _events(rng, anchor, contacts):
    ev = []
    n = 0

    def add(owner, summary, day, hh, mm, hours, loc="", desc="", rrule="", all_day=False, alarm=None):
        nonlocal n
        n += 1
        start = dt.datetime.combine(day, dt.time(hh, mm))
        e = {"uid": f"demo-ev-{n:03d}@{UID_DOMAIN}", "owner": owner, "summary": summary, "all_day": all_day,
             "start": _iso(day) if all_day else start.isoformat(), "location": loc, "description": desc}
        if not all_day:
            e["end"] = (start + dt.timedelta(hours=hours)).isoformat()
        if rrule:
            e["rrule"] = rrule
        if alarm is not None:
            e["alarm_minutes"] = alarm
        ev.append(e)

    # the weekly rhythm: family dinner (Sunday 13:00) and bins (Wednesday 20:00), recurring
    sunday = anchor + dt.timedelta(days=(6 - anchor.weekday()) % 7)
    wednesday = anchor + dt.timedelta(days=(2 - anchor.weekday()) % 7)
    add(FAMILY, "Family dinner", sunday, 13, 0, 3, "Home", "The Sunday dinner.", "FREQ=WEEKLY;BYDAY=SU", alarm=60)
    add(FAMILY, "Recycling bins out", wednesday, 20, 0, 1, "", "", "FREQ=WEEKLY;BYDAY=WE")
    # birthdays: all-day, yearly
    for c in contacts:
        add(c["owner"], f"Birthday: {c['first_name']} {c['last_name']}", _next_birthday(anchor, c["birthdate"][5:]), 0, 0, 0,
            rrule="FREQ=YEARLY", all_day=True)
    # one-off events spread over -30 .. +75 days
    singles = [
        (ALICE, "Product meeting", "Nordwick Labs, room 3", 2, 10, 0, 1), (ALICE, "Dentist", "Lindenmoor clinic", 9, 15, 30, 1),
        (ALICE, "Boiler inspection (Aerolux)", "Home", 24, 9, 0, 2), (ALICE, "Coffee with Carla", "The usual place", 4, 17, 30, 1),
        (ALICE, "Quarterly review", "Nordwick Labs", 17, 14, 0, 2), (ALICE, "Yoga", "Studio Borea", 6, 18, 30, 1),
        (BOB, "Hiking trip: Roccaverde to Marenzo", "Station car park, 7:30", 33, 7, 30, 6), (BOB, "Bike service", "Workshop", 7, 11, 0, 1),
        (BOB, "Call with Wavecrest Fibre", "", 5, 16, 0, 1), (BOB, "Dinner with Dario", "Marenzo", 11, 20, 0, 2),
        (BOB, "Car insurance renewal call", "", 15, 10, 0, 1), (BOB, "Quarzo Systems all-hands", "Remote", 3, 15, 0, 1),
        (FAMILY, "Weekend at Lake Verdana", "Lake Verdana cottage", 45, 16, 0, 48), (FAMILY, "Warranty check: Kestrel DW-300", "Home", 52, 18, 0, 1),
        (FAMILY, "Streaming plan review (Cinevela)", "", 21, 21, 0, 1),
    ]
    for owner, summ, loc, ahead, hh, mm, hours in singles:
        add(owner, summ, anchor + dt.timedelta(days=ahead), hh, mm, hours, loc, "")
    # past events, so the calendar is not empty when scrolled back
    for i in range(12):
        ago = rng.randint(2, 28)
        who = (ALICE, BOB, FAMILY)[i % 3]
        add(who, ("Check-in call", "Lunch", "Errands", "Planning hour")[i % 4], anchor - dt.timedelta(days=ago),
            9 + rng.randint(0, 8), (0, 30)[i % 2], 1)
    # an invitation-like event with attendees in the description
    add(ALICE, "Design review (invitation from Marta)", anchor + dt.timedelta(days=8), 11, 0, 1, "Video call", "Organiser: marta.verdana@example.org")
    return ev


def _tasks(anchor):
    out = []
    for owner, rows in TASK_TEMPLATES.items():
        for title, ahead, prio, labels, notes in rows:
            out.append({"owner": owner, "title": title, "due": _iso(anchor + dt.timedelta(days=ahead)), "priority": prio,
                        "labels": labels, "notes": notes})
    return out


def _notes(anchor):
    out = []
    for owner, rows in NOTE_TEMPLATES.items():
        for i, (title, cat, body) in enumerate(rows):
            stamp = dt.datetime.combine(anchor - dt.timedelta(days=3 + 5 * i), dt.time(9, 30), tzinfo=dt.timezone.utc)
            out.append({"owner": owner, "title": title, "category": cat, "content": body, "favorite": i == 0,
                        "modified": int(stamp.timestamp())})
    return out


def _chats(anchor):
    out = []
    for owner, convs in CHAT_SAMPLES.items():
        for ci, (title, turns) in enumerate(convs):
            base = dt.datetime.combine(anchor - dt.timedelta(days=2 + 4 * ci), dt.time(18, 0), tzinfo=dt.timezone.utc).timestamp()
            msgs = [{"client_id": f"demo-{owner[5:]}-{ci}-{ti}", "role": r, "content": t, "created_at": base + 40 * ti}
                    for ti, (r, t) in enumerate(turns)]
            out.append({"owner": owner, "title": title, "messages": msgs})
    return out


# ── mail: ~200 messages in one mbox, per mailbox owner ────────────────────────

MAIL_SENDERS = [
    ("Carla Verdana", "carla.verdana@example.org"), ("Dario Selva", "dario.selva@example.org"), ("Marta Verdana", "marta.verdana@example.org"),
    ("Aerolux Heating", "service@aerolux.example.org"), ("Voltara", "billing@voltara.example.org"), ("Wavecrest Fibre", "support@wavecrest.example.org"),
    ("Lake Verdana Cottage", "bookings@verdana-cottage.example.org"), ("Marlin Insurance", "olga.marlin@example.org"),
    ("Cinevela", "hello@cinevela.example.org"), ("Nordwick Labs HR", "people@nordwick.example.test"),
]
MAIL_SUBJECTS = [
    "Re: weekend plans", "Photos from the coastal path", "Your invoice is ready", "Notes from the meeting", "Quick question about Sunday",
    "Welcome to the new plan", "Reminder: the inspection", "Lunch next week?", "Updated schedule", "Thanks!", "Receipt for your records",
    "Draft for review", "Booking confirmation", "Heads up about the maintenance window", "A small favour",
]
MAIL_BODIES = [
    "Hi,\n\njust checking in about {topic}. No rush, reply when you can.\n\nSee you soon.\n",
    "Hello,\n\nplease find the details about {topic} below. Tell me if anything looks wrong.\n\nBest regards\n",
    "Hi there,\n\nI wrote down {topic} so we do not forget it. Can you have a look?\n\nThanks\n",
]
MAIL_TOPICS = ["the Sunday dinner", "the boiler inspection", "the trip to Lake Verdana", "the product roadmap", "the washing machine",
               "the internet plan", "the car insurance", "the hiking route", "the birthday gift", "the quarterly report"]


def _ics(uid, summary, start, end, organizer, attendee):
    f = "%Y%m%dT%H%M%SZ"
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ERI demo//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
            f"UID:{uid}\r\nDTSTAMP:{start.strftime(f)}\r\nDTSTART:{start.strftime(f)}\r\nDTEND:{end.strftime(f)}\r\n"
            f"SUMMARY:{summary}\r\nORGANIZER;CN=Organiser:mailto:{organizer}\r\nATTENDEE;CN=Guest;RSVP=TRUE:mailto:{attendee}\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n")


def _mail(rng, anchor, owner, n=200):
    """An mbox of `n` invented messages for `owner` (their own demo address as the recipient)."""
    me = f"{owner}@{UID_DOMAIN}"
    myname = owner[5:].capitalize()
    pieces = []
    for i in range(n):
        name, addr = MAIL_SENDERS[rng.randrange(len(MAIL_SENDERS))]
        when = dt.datetime.combine(anchor, dt.time(8, 0), tzinfo=dt.timezone.utc) - dt.timedelta(minutes=rng.randint(30, 60 * 24 * 150))
        subject = MAIL_SUBJECTS[rng.randrange(len(MAIL_SUBJECTS))]
        topic = MAIL_TOPICS[rng.randrange(len(MAIL_TOPICS))]
        m = EmailMessage()
        m["From"] = f"{name} <{addr}>"
        m["To"] = f"{myname} <{me}>"
        m["Subject"] = subject + (f" ({topic})" if i % 3 == 0 else "")
        m["Date"] = format_datetime(when)
        m["Message-ID"] = f"<demo-{owner[5:]}-{i:04d}@{UID_DOMAIN}>"
        m.set_content(MAIL_BODIES[rng.randrange(len(MAIL_BODIES))].format(topic=topic))
        kind = i % 10
        if kind == 3:      # an invitation
            s = when + dt.timedelta(days=rng.randint(3, 40))
            del m["Subject"]
            m["Subject"] = f"Invitation: {topic} ({s.date().isoformat()})"
            m.add_attachment(_ics(f"demo-inv-{owner[5:]}-{i}@{UID_DOMAIN}", topic.capitalize(), s, s + dt.timedelta(hours=1), addr, me).encode(),
                             maintype="text", subtype="calendar", filename="invite.ics", params={"method": "REQUEST"})
        elif kind == 6:    # a text attachment (a "document")
            m.add_attachment(f"Summary of {topic}.\nPrepared for {myname}.\nAll figures are invented.\n".encode(), maintype="text", subtype="plain",
                             filename=f"{topic.replace(' ', '-')}.txt")
        elif kind == 9:    # an image attachment
            m.add_attachment(_png(48, 32, (rng.randrange(256), 90, 160), (30, rng.randrange(256), 120)), maintype="image", subtype="png",
                             filename=f"photo-{i:03d}.png")
        if m.is_multipart():
            m.set_boundary(f"=_demo-{owner[5:]}-{i:04d}")      # the library would pick a random one
        raw = m.as_bytes(policy=m.policy.clone(linesep="\n"))
        text = raw.decode("utf-8", "replace").replace("\nFrom ", "\n>From ")
        pieces.append(f"From {addr} {when.strftime('%a %b %d %H:%M:%S %Y')}\n{text}\n")
    return "".join(pieces).encode("utf-8")


# ── files: spaces with documents, images, a shared folder, a public link ─────

def _files(rng, anchor):
    spaces = {}

    def put(space, path, data):
        spaces.setdefault(space, {})[path] = data if isinstance(data, bytes) else data.encode("utf-8")

    for owner in (ALICE, BOB):
        who = owner[5:]
        put(owner, "Documents/README.txt", f"Documents of {who.capitalize()} (demo). Everything here is invented.\n")
        put(owner, "Documents/Contracts/internet-or-boiler.md",
            "# Contract summary\n\nA short summary of a service contract, written for the demo.\n\n- Term: 24 months\n- Notice: 60 days, in writing\n")
        for m in range(1, 7):
            d = _add_months(anchor.replace(day=1), -m)
            put(owner, f"Documents/Receipts/{d.year}-{d.month:02d}-receipt.txt",
                f"Receipt {d.year}-{d.month:02d}\nShop: Borea Market\nTotal: {rng.randint(1800, 9500) / 100:.2f} EUR\n")
        put(owner, "Documents/Budget/household-budget.csv",
            "month,category,amount_eur\n" + "".join(f"{_add_months(anchor.replace(day=1), -m).isoformat()[:7]},groceries,{rng.randint(250, 480)}\n" for m in range(1, 7)))
        for i, (c1, c2) in enumerate([((20, 90, 160), (240, 190, 80)), ((30, 120, 70), (230, 230, 120)), ((120, 40, 140), (250, 150, 120))]):
            put(owner, f"Photos/walk-{i + 1}.png", _png(160, 100, c1, c2))
        put(owner, "Notes/ideas.md", "# Ideas\n\n- A garden shelf\n- A weekend by the lake\n")
    put(FAMILY, "Family/house-rules.md", "# House rules\n\n- Sunday dinner at 13:00\n- Bins out on Wednesday evening\n- Spare key: neighbour at number 14\n")
    put(FAMILY, "Family/warranties/appliances.md", "# Appliance warranties\n\n- Dishwasher Kestrel DW-300: 24 months\n- Washing machine Orbit WM-2: until June 2028\n- Fridge Borea F-12: 5 years on the compressor\n")
    put(FAMILY, "Shared/Holiday/lake-verdana-plan.md", "# Lake Verdana\n\nArrive Friday evening, back Sunday by 16:00.\n")
    put(FAMILY, "Shared/Holiday/cottage-photo.png", _png(200, 120, (20, 110, 150), (240, 220, 160)))
    return {
        "spaces": spaces,
        # a shared folder: Alice owns the space, Bob is invited to the folder as editor
        "shares": [{"space": ALICE, "path": "Documents/Contracts", "with": BOB, "role": "editor"}],
        # a public link, short-lived, with a password the loader generates (never stored in the repository)
        "public_links": [{"space": FAMILY, "path": "Shared/Holiday", "days": 7}],
    }


# ── finance: accounts, 18 months of movements, recurring items, reserves, a forecast ──

def _finance(seed_base, anchor):
    rng = random.Random(seed_base)
    first = _add_months(anchor.replace(day=1), -18)
    accounts = [
        {"key": "alice-current", "person": ALICE, "name": "Alice Current account", "kind": "bank", "tipo": "personale", "titolari": [ALICE], "opening": 2100.0},
        {"key": "alice-savings", "person": ALICE, "name": "Alice Savings", "kind": "bank", "tipo": "personale", "titolari": [ALICE], "opening": 9500.0},
        {"key": "bob-current", "person": BOB, "name": "Bob Current account", "kind": "bank", "tipo": "personale", "titolari": [BOB], "opening": 1700.0},
        {"key": "joint", "person": ALICE, "name": "Household joint account", "kind": "bank", "tipo": "cointestato", "titolari": [ALICE, BOB], "opening": 3200.0},
    ]
    rows = {a["key"]: [] for a in accounts}

    def tx(key, day, amount, desc):
        rows[key].append((day, round(amount, 2), desc))

    months = []
    d = first
    while d <= anchor.replace(day=1):
        months.append(d)
        d = _add_months(d, 1)
    for m in months:
        rng = random.Random(seed_base + m.year * 12 + m.month)       # per month: sliding the window never changes an old amount
        def day(n):
            return min(m + dt.timedelta(days=n - 1), anchor)
        # payslip-like income: gross, contributions and net, with a raise after a year
        gross = 3400 if m < dt.date(2026, 1, 1) else 3550       # a calendar date, not an index: the window slides
        net = round(gross * 0.74, 2)
        tx("alice-current", day(27), net, f"PAYSLIP Nordwick Labs {m.year}-{m.month:02d} gross {gross:.2f} net {net:.2f}")
        tx("bob-current", day(26), round(3100 * 0.75, 2), f"PAYSLIP Quarzo Systems {m.year}-{m.month:02d} gross 3100.00")
        # recurring items
        tx("alice-current", day(1), -780.00, "Rent Lindenmoor")
        tx("alice-current", day(5), -rng.randint(55, 95) - 0.35, "Voltara electricity")
        tx("bob-current", day(8), -29.90 if m < dt.date(2026, 1, 1) else -39.90, "Wavecrest Fibre internet")
        tx("bob-current", day(9), -0.92 * rng.randint(30, 70), "Aerolux gas")
        tx("alice-current", day(12), -11.99, "Cinevela streaming")
        tx("joint", day(2), -rng.randint(180, 260) - 0.4, "Borea Market groceries")
        tx("joint", day(14), -rng.randint(150, 240) - 0.2, "Borea Market groceries")
        tx("joint", day(22), -rng.randint(60, 140) - 0.6, "Orbit Pharmacy and household")
        tx("joint", day(10), -rng.randint(35, 120) - 0.5, "Dinner out")
        tx("alice-current", day(28), -400.00, "Transfer to Alice Savings (reserve)")
        tx("alice-savings", day(28), 400.00, "Transfer from Alice Current (reserve)")
        tx("joint", day(3), 600.00, "Contribution Alice to the joint account")
        tx("joint", day(3), 500.00, "Contribution Bob to the joint account")
        if m.month in (1, 7):
            tx("bob-current", day(3), -206.00, "Marlin insurance instalment")
        if m.month == 9:
            tx("joint", day(15), -rng.randint(300, 420), "Annual boiler service reserve: Aerolux")
        if m.month == 12:
            tx("joint", day(10), -rng.randint(250, 400), "Gifts")
    for key, items in rows.items():
        items[:] = [t for t in items if t[0] <= anchor]
    csvs = {}
    for a in accounts:
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(["date", "amount", "description"])
        for dte, amt, desc in sorted(rows[a["key"]]):
            w.writerow([_iso(dte), f"{amt:.2f}", desc])
        csvs[a["key"]] = out.getvalue()
        a["balance"] = round(a["opening"] + sum(t[1] for t in rows[a["key"]]), 2)
    recurring = [
        {"name": "Rent Lindenmoor", "amount": -780.0, "every": "month"}, {"name": "Voltara electricity", "amount": -75.0, "every": "month"},
        {"name": "Wavecrest Fibre internet", "amount": -39.9, "every": "month"}, {"name": "Cinevela streaming", "amount": -11.99, "every": "month"},
        {"name": "Marlin insurance instalment", "amount": -206.0, "every": "6 months"},
    ]
    reserves = [
        {"name": "Boiler service and repairs", "target": 600.0, "month": 9, "account": "alice-savings"},
        {"name": "Car insurance", "target": 412.0, "month": 1, "account": "alice-savings"},
        {"name": "Holiday at Lake Verdana", "target": 900.0, "month": 7, "account": "joint"},
    ]
    forecast = {"horizon_months": 6, "assumes": "the recurring items above and the last payslip", "monthly_net_income": round(3550 * 0.74 + 3100 * 0.75, 2)}
    return {"first": _iso(first), "accounts": accounts, "csv": csvs, "recurring": recurring, "reserves": reserves, "forecast": forecast}


def _phone(rng, anchor):
    calls = []
    for i, (who, direction, secs) in enumerate(CALLS):
        c = next(x for x in CIRCLE if x[0] == who)
        calls.append({"contact": who, "number": f"+1 555 {c[6]}", "direction": direction, "seconds": secs,
                      "at": (dt.datetime.combine(anchor, dt.time(9, 0), tzinfo=dt.timezone.utc) - dt.timedelta(hours=7 + 11 * i)).isoformat()})
    threads = []
    for who, msgs in THREADS:
        c = next(x for x in CIRCLE if x[0] == who)
        threads.append({"contact": who, "number": f"+1 555 {c[6]}", "messages": [{"from": f, "text": t} for f, t in msgs]})
    return {"calls": calls, "threads": threads}


def _brain_extra(anchor):
    """More memories and journal lines for the two people (the base ones stay in demo-seed.py)."""
    mem = [
        (ALICE, "Alice prefers a morning meeting slot before 11:00.", "work", ["routine"]),
        (ALICE, "Alice's mother Elena has her birthday on 23 November.", "personal", ["family"]),
        (ALICE, "Alice takes a yoga class on Tuesday evening.", "health", ["routine"]),
        (BOB, "Bob's insurance agent is Olga Marlin; the policy renews on 1 January.", "finance", ["insurance"]),
        (BOB, "Bob hikes with Dario most first weekends of the month.", "personal", ["hobby"]),
        (FAMILY, "The spare house key is with the neighbour at number 14.", "personal", ["home"]),
        (FAMILY, "The holiday cottage near Lake Verdana is booked through its own page.", "travel", ["holiday"]),
    ]
    journal = [
        (ALICE, 9, "Long walk by the river with Carla; we decided to book the film festival pass."),
        (ALICE, 16, "Quarterly review prepared. Marta liked the one-page summary."),
        (BOB, 12, "Bike service done; the chain was the only real problem."),
        (BOB, 20, "Called Pietro about the hut; first night is booked, peanut allergy noted."),
    ]
    return mem, journal


def _add_reviewer(w: dict, anchor: dt.date, seed: int) -> None:
    """The reviewer is Alice's twin: the same believable life under their own account, with their own ids, so that what
    a reviewer adds or deletes never touches Alice's data and the nightly reset can wipe the reviewer alone."""
    def twin(rows):
        out = []
        for r in rows:
            if r.get("owner") == ALICE:
                r = dict(r, owner=REVIEWER)
                if "uid" in r:
                    r["uid"] = r["uid"].replace("demo-ev-", "demo-rv-ev-")
                if "contact" in r:
                    r["contact"] = "rv-" + r["contact"]
                if "key" in r:
                    r["key"] = "rv-" + r["key"]
                if "messages" in r:
                    r["messages"] = [dict(m, client_id=m["client_id"].replace("demo-alice-", "demo-reviewer-")) for m in r["messages"]]
                out.append(r)
        return out
    for k in ("tasks", "notes", "chats", "calendar"):
        w[k] = w[k] + twin(w[k])
    c = w["contacts"]
    for k in ("people", "notes", "activities", "reminders"):
        c[k] = c[k] + twin(c[k])
    w["mail"][REVIEWER] = _mail(random.Random(seed + 8), anchor, REVIEWER)
    w["files"]["spaces"][REVIEWER] = dict(w["files"]["spaces"][ALICE])
    fin = w["finance"]
    for a in [a for a in fin["accounts"] if a["person"] == ALICE]:
        twin_a = dict(a, key=a["key"].replace("alice-", "reviewer-"), person=REVIEWER, titolari=[REVIEWER],
                      name=a["name"].replace("Alice", "Reviewer"))
        fin["accounts"].append(twin_a)
        fin["csv"][twin_a["key"]] = fin["csv"][a["key"]]
    mem, journal = w["brain"]["memories"], w["brain"]["journal"]
    w["brain"] = {"memories": mem + [(REVIEWER,) + m[1:] for m in mem if m[0] == ALICE],
                  "journal": journal + [(REVIEWER,) + j[1:] for j in journal if j[0] == ALICE]}
    w["people"] = [ALICE, BOB, REVIEWER]


def build_world(anchor: dt.date, seed: int = SEED, with_reviewer: bool = False) -> dict:
    """The whole demo household as of `anchor` (a date), deterministic for (anchor, seed). With `with_reviewer` the
    review account gets a twin of Alice's data (only when that account exists)."""
    contacts = _contacts(anchor)
    notes_c, acts, reminders = _interactions(random.Random(seed + 1), anchor, contacts)
    mem, journal = _brain_extra(anchor)
    w = {
        "anchor": _iso(anchor), "seed": seed,
        "brain": {"memories": mem, "journal": journal},
        "tasks": _tasks(anchor),
        "notes": _notes(anchor),
        "chats": _chats(anchor),
        "contacts": {"people": contacts, "notes": notes_c, "activities": acts, "reminders": reminders},
        "calendar": _events(random.Random(seed + 2), anchor, contacts),
        "mail": {ALICE: _mail(random.Random(seed + 3), anchor, ALICE), BOB: _mail(random.Random(seed + 4), anchor, BOB, 120)},
        "files": _files(random.Random(seed + 5), anchor),
        "finance": _finance(seed * 7 + 6, anchor),
        "phone": _phone(random.Random(seed + 7), anchor),
        "people": [ALICE, BOB],
    }
    if with_reviewer:
        _add_reviewer(w, anchor, seed)
    return w


def world_digest(world: dict) -> str:
    """A hash of everything the world holds: two runs for the same (anchor, seed) must print the same."""
    h = hashlib.sha256()

    def feed(x):
        if isinstance(x, bytes):
            h.update(b"b" + x)
        elif isinstance(x, dict):
            for k in sorted(x, key=str):
                h.update(str(k).encode())
                feed(x[k])
        elif isinstance(x, (list, tuple)):
            for y in x:
                feed(y)
        else:
            h.update(json.dumps(x, sort_keys=True, default=str).encode())
    feed(world)
    return h.hexdigest()


def mbox_attachments(mbox: bytes) -> int:
    """How many messages of an mbox carry an attachment (for the tests and the report)."""
    return mbox.count(b"Content-Disposition: attachment")
