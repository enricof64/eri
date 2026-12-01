# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic corpus and questions for the memory benchmark (SPEC §265).

Everything here is INVENTED: two fictional people (`alice`, `bob`, the users of the offline registry), fictional
towns, companies and models. Nothing comes from a real store. The generator is deterministic: same seed, same
corpus, same ids.

Each memory has a stable `key` (e.g. `alice.employer.2`). Questions refer to keys, never to ids, so the same
questions work whatever ids the store assigns. Dates are expressed as days before the run (`AS_OF`), so ages,
and therefore the recency boost, are identical on any day.

Controlled properties (counts are asserted in test_bench.py):
  * single-valued facts that change over time (`fact_key`), two of them with the OLD value arriving last;
  * the same fact restated WITHOUT a key (the old value stays live: a stale-but-live trap);
  * contradictions (two live memories, different values, no key);
  * duplicates, paraphrases, distractors (some lexically close to a question);
  * document-derived facts with provenance, each next to a wrong figure said by the assistant in a chat;
  * archived memories, a shared (`family`) scope, and two people whose facts mirror each other.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional

PEOPLE = {"alice": "Alice", "bob": "Bob"}

# (fact_key, statement template, question template, paraphrased question, values oldest -> newest, per person)
_FACTS = [
    ("home_city", "{P} lives in {v}.", "Where does {P} live now?", "In which town is {P}'s home at the moment?",
     {"alice": ["Lindenmoor", "Castelvento", "Roccaverde"], "bob": ["Marenzo", "Pietrafonda", "Solvento"]}),
    ("employer", "{P} works at {v}.", "Who is {P}'s current employer?", "Which company does {P} work for these days?",
     {"alice": ["Nordwick Labs", "Helix Orchard", "Brightmill"], "bob": ["Quarzo Systems", "Tavernier Group", "Ostrel Works"]}),
    ("phone_model", "{P} uses a {v} phone.", "What phone does {P} have?", "Which handset does {P} carry around?",
     {"alice": ["Kestrel 5", "Kestrel 7", "Falcon 3"], "bob": ["Orbit X2", "Orbit X4", "Zephyr One"]}),
    ("car_model", "{P} drives a {v}.", "What car does {P} drive?", "Which vehicle is {P}'s daily car?",
     {"alice": ["Trillo T3", "Vento 200", "Aurea S"], "bob": ["Marlin 90", "Borea GT", "Selva E"]}),
    ("salary_net", "{P}'s net monthly salary is {v} euro.", "What is {P}'s net monthly salary?", "How much does {P} take home each month?",
     {"alice": ["1850", "2100", "2350"], "bob": ["1700", "1990", "2240"]}),
    ("gym", "{P} trains at the {v} gym.", "Which gym does {P} go to?", "Where does {P} work out?",
     {"alice": ["Ironvale", "Pulsar", "Kinetica"], "bob": ["Bastion", "Torque", "Fenice"]}),
    ("family_doctor", "{P}'s family doctor is Dr. {v}.", "Who is {P}'s family doctor?", "Which physician looks after {P} as GP?",
     {"alice": ["Marchetti", "Ventura", "Olivieri"], "bob": ["Sartori", "Galvani", "Pellegrini"]}),
    ("internet_provider", "{P}'s internet provider is {v}.", "Who provides {P}'s internet?", "Which ISP does {P}'s home connection use?",
     {"alice": ["Skylane", "Fibrio", "Netmoss"], "bob": ["Wavecrest", "Linkora", "Tessera"]}),
]
_VALID_FROM_DAYS = [(420, 230, 45), (380, 190, 30), (400, 210, 60), (360, 170, 25),
                    (440, 250, 75), (350, 160, 20), (410, 220, 50), (370, 180, 35)]
_LATE_ARRIVAL = {"employer", "salary_net"}     # the OLD value is written LAST (a document scanned late)

_RESTATED = [   # (topic, old statement, new statement, question): written WITHOUT a fact_key
    ("alice", "Alice takes the 7:40 train to the office.", "Alice now takes the 8:15 bus to the office.", "How does Alice get to the office?"),
    ("alice", "Alice's favourite bakery is Forno Aurora.", "Alice's favourite bakery is now Pane e Vento.", "What is Alice's favourite bakery?"),
    ("alice", "Alice's weekly yoga class is on Monday evening.", "Alice moved her yoga class to Thursday morning.", "When is Alice's yoga class?"),
    ("bob", "Bob plays football on Tuesdays with the Vulcani team.", "Bob left Vulcani and now plays football with the Orsi team.", "Which football team does Bob play with?"),
    ("bob", "Bob's lunch spot is the Osteria Lupa.", "Bob's lunch spot is now the Mensa Centrale.", "Where does Bob have lunch?"),
    ("bob", "Bob's coffee order is a double espresso.", "Bob switched his coffee order to a flat white.", "What does Bob order at the cafe?"),
]
_CONTRADICTIONS = [   # (user, statement A, statement B, question)
    ("alice", "Alice's dentist appointment is on Tuesday at 10.", "Alice's dentist appointment is on Thursday at 16.", "When is Alice's dentist appointment?"),
    ("alice", "The plumber visit at Alice's flat is booked for the 12th.", "The plumber visit at Alice's flat is booked for the 19th.", "When is the plumber coming to Alice's flat?"),
    ("alice", "Alice's flight to Lisbon leaves at 06:30.", "Alice's flight to Lisbon leaves at 09:45.", "What time does Alice's flight to Lisbon leave?"),
    ("bob", "Bob's parents arrive on Saturday.", "Bob's parents arrive on Sunday.", "When do Bob's parents arrive?"),
    ("bob", "Bob's car service costs 240 euro.", "Bob's car service costs 310 euro.", "How much does Bob's car service cost?"),
    ("bob", "The boiler at Bob's place was installed in 2014.", "The boiler at Bob's place was installed in 2019.", "When was the boiler at Bob's place installed?"),
]
_DUPLICATES = [   # (user, text, near-duplicate, question)
    ("alice", "Alice is allergic to hazelnuts.", "Alice has an allergy to hazelnuts.", "What is Alice allergic to?"),
    ("alice", "Alice's cat is called Pepita.", "The name of Alice's cat is Pepita.", "What is Alice's cat called?"),
    ("bob", "Bob's blood type is A positive.", "Bob has blood type A positive.", "What is Bob's blood type?"),
    ("bob", "Bob's shirt size is medium.", "Bob wears a medium shirt.", "What size shirt does Bob wear?"),
    ("alice", "Alice's wifi network is named Cormorano.", "The wifi network at Alice's home is Cormorano.", None),
    ("bob", "Bob's bike is a green Ventoso.", "Bob owns a green Ventoso bike.", None),
]
_PARAPHRASES = [   # (user, statement, paraphrased question)
    ("alice", "Alice is learning to play the cello.", "Which musical instrument is Alice studying?"),
    ("alice", "Alice runs ten kilometres every Sunday morning.", "How far does Alice jog at the weekend?"),
    ("alice", "Alice is vegetarian and avoids fish too.", "What does Alice never eat?"),
    ("alice", "Alice's sister Nadia lives in Turin.", "In which city does Alice's sibling Nadia reside?"),
    ("alice", "Alice keeps her passport in the green drawer of the hallway cabinet.", "Where is Alice's travel document stored?"),
    ("bob", "Bob is afraid of heights.", "What phobia does Bob have?"),
    ("bob", "Bob's brother Teo studies architecture in Milan.", "What is Bob's sibling Teo studying?"),
    ("bob", "Bob always renews his insurance in March.", "In which month does Bob extend his insurance cover?"),
    ("bob", "Bob prefers to read paper books rather than ebooks.", "Does Bob like physical or digital reading better?"),
    ("alice", "Alice's neighbour Mrs. Greco waters the plants when Alice travels.", "Who looks after Alice's plants during trips?"),
    ("bob", "Bob keeps the spare house key at his aunt Carla's.", "Who has a copy of Bob's front door key?"),
    ("alice", "Alice finished reading the novel The Salt Orchard last week.", "Which book did Alice complete recently?"),
]
_DOC_PAIRS = [   # (user, doc statement, wrong chat statement, question)
    ("alice", "According to the lease, Alice's monthly rent is 780 euro.", "Alice's monthly rent is about 870 euro.", "What is Alice's monthly rent?"),
    ("alice", "The car insurance policy of Alice costs 412 euro per year.", "Alice pays roughly 520 euro a year for car insurance.", "How much is Alice's car insurance per year?"),
    ("alice", "Alice's mortgage ends in 2041, per the bank statement.", "Alice's mortgage ends in 2036.", "When does Alice's mortgage end?"),
    ("bob", "The contract states Bob's notice period is 60 days.", "Bob's notice period is 30 days.", "What is Bob's notice period?"),
    ("bob", "Bob's gas contract with Aerolux has a fixed price of 0.92 euro per cubic metre.", "Bob pays 1.20 euro per cubic metre of gas.", "What gas price does Bob pay?"),
    ("bob", "The warranty on Bob's washing machine lasts until June 2028.", "Bob's washing machine warranty ends in 2026.", "Until when is Bob's washing machine under warranty?"),
    ("alice", "The tax form shows Alice's rental deduction was 1,140 euro.", "Alice's rental deduction was 900 euro.", None),
    ("alice", "Alice's apartment is 74 square metres according to the deed.", "Alice's apartment is 90 square metres.", None),
    ("alice", "Alice's electricity contract is with Voltara at 0.21 euro per kWh.", "Alice's electricity costs 0.30 euro per kWh.", None),
    ("bob", "Bob's garage rental is 95 euro per month per the receipt.", "Bob's garage costs 120 euro a month.", None),
    ("bob", "Bob's tyre size is 205/55 R16 according to the manual.", "Bob's tyres are 195/65 R15.", None),
    ("bob", "Bob's gym membership renews on 1 October per the invoice.", "Bob's gym membership renews in January.", None),
]
_DOC_ONLY = [
    ("alice", "The invoice from Casa Verde dated March lists a garden shed for Alice."),
    ("alice", "Alice's vaccination card records a tetanus booster in 2023."),
    ("bob", "Bob's diploma was issued by the Istituto Tecnico Meridiana."),
    ("bob", "The receipt shows Bob bought a drill, model Tornado 18V."),
    ("alice", "Alice's library card number was issued by the Biblioteca Civica."),
    ("bob", "Bob's parking permit is valid for zone C."),
]
_ARCHIVED = [
    ("alice", "Alice is considering a move to Valmora next year."),
    ("alice", "Alice wanted to try a pottery class in the spring."),
    ("alice", "Alice was undecided about buying a second-hand scooter."),
    ("bob", "Bob was thinking about adopting a dog from the shelter."),
    ("bob", "Bob planned a trip to Iceland for the summer."),
    ("bob", "Bob briefly considered learning Portuguese."),
]
_FAMILY = [
    "The family shares a streaming subscription called Cinevela.",
    "The family holiday home is a cottage near Lake Verdana.",
    "The family dinner on Sundays is at 13:00.",
    "The recycling bins go out on Wednesday evening.",
]
_NEAR_DISTRACTORS = [   # lexically close to the questions, about nothing relevant
    ("alice", "Alice's colleague Marta works at Helix Orchard too."),
    ("bob", "Bob's friend Luca lives in Lindenmoor."),
    ("alice", "Alice's neighbour drives a Vento 200."),
    ("bob", "Bob's cousin is employed at Brightmill."),
    ("alice", "Alice's mother uses a Kestrel 5 phone."),
    ("bob", "Bob's old gym, Kinetica, closed last year."),
    ("alice", "Alice's flatmate has the same internet provider, Wavecrest."),
    ("bob", "Bob's colleague earns more than Bob's net monthly salary."),
    ("alice", "Dr. Pellegrini is the dentist Alice visited once."),
    ("bob", "Bob's rent is paid on the first of the month."),
    ("alice", "Alice's train card expires at the end of the year."),
    ("bob", "Bob's sister lives near Roccaverde."),
]
_TOPICS = ["recipe", "garden", "book", "film", "route", "gift", "repair", "playlist", "budget", "workshop"]
_ITEMS = ["lemon cake", "tomato plants", "a detective novel", "a documentary on glaciers", "the coastal path",
          "a ceramic lamp", "the bicycle brakes", "a jazz mix", "the holiday budget", "a carpentry course"]
_DETAILS = ["needs two hours", "was recommended by a friend", "is due next month", "costs less than expected",
            "was postponed twice", "is shared with the neighbours", "needs a new part", "was a pleasant surprise"]


@dataclass
class Mem:
    key: str
    user: str
    text: str
    days_ago: int
    fact_key: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    provenance: Optional[dict] = None
    distilled: bool = False
    confidence: Optional[float] = None
    archived: bool = False
    group: str = ""
    created_days_ago: Optional[int] = None   # when the row was WRITTEN (ingestion lag); default = days_ago
    order: int = 0          # write order (arrival), not date order


@dataclass
class Question:
    qid: str
    kind: str                # current | paraphrase | history | contradiction | duplicate | provenance | restated | isolation
    user: str
    text: str
    relevant: List[str] = field(default_factory=list)       # keys that answer it
    stale: List[str] = field(default_factory=list)           # keys whose value is no longer true
    forbidden_users: List[str] = field(default_factory=list)  # a result of these users is a leak
    fact_key: Optional[str] = None
    as_of_days_ago: Optional[int] = None
    worse: List[str] = field(default_factory=list)           # provenance: must rank BELOW `relevant`


@dataclass
class Corpus:
    memories: List[Mem]
    questions: List[Question]
    expected_live: Dict[str, str]    # (user, fact_key) joined "user/key" -> key of the memory that must stay live
    n_unique_texts: int = 0


def build(seed: int = 7) -> Corpus:
    rng = random.Random(seed)
    mems: List[Mem] = []
    qs: List[Question] = []
    expected_live: Dict[str, str] = {}
    order = 0

    def add(m: Mem) -> Mem:
        nonlocal order
        m.order = order
        order += 1
        mems.append(m)
        return m

    # 1. single-valued facts that change
    for user, name in PEOPLE.items():
        for fi, (fk, stmt, qtext, para, vals) in enumerate(_FACTS):
            days = _VALID_FROM_DAYS[fi]
            written = []
            for i, v in enumerate(vals[user]):
                written.append(Mem(key=f"{user}.{fk}.{i}", user=user, text=stmt.format(P=name, v=v),
                                   days_ago=days[i], fact_key=fk, group="fact",
                                   provenance={"kind": "stated"} if fi % 2 == 0 else None,
                                   distilled=fi % 2 == 1, confidence=0.9 if fi % 2 == 1 else None))
            for m in written:                              # a distilled row is written days after the document date
                if m.distilled:
                    m.created_days_ago = max(0, m.days_ago - 3)
            if fk in _LATE_ARRIVAL:
                written[0].created_days_ago = 20           # a document scanned late: the OLD value is created last
                written = written[1:] + written[:1]       # the oldest value arrives last
            for m in written:
                add(m)
            expected_live[f"{user}/{fk}"] = f"{user}.{fk}.2"
            qs.append(Question(f"cur-{user}-{fk}", "current", user, qtext.format(P=name),
                               relevant=[f"{user}.{fk}.2"], stale=[f"{user}.{fk}.0", f"{user}.{fk}.1"], fact_key=fk))
            if fi < 2:
                qs.append(Question(f"par-{user}-{fk}", "paraphrase", user, para.format(P=name),
                                   relevant=[f"{user}.{fk}.2"], stale=[f"{user}.{fk}.0", f"{user}.{fk}.1"], fact_key=fk))
    # temporal-history questions: «what was X`s value N days ago»
    for user, name in (("alice", "Alice"), ("bob", "Bob")):
        for fk, ago in (("home_city", 300), ("employer", 120), ("phone_model", 280), ("car_model", 100)):
            fi = [f[0] for f in _FACTS].index(fk)
            days = _VALID_FROM_DAYS[fi]
            idx = 0 if ago >= days[1] else 1
            qs.append(Question(f"his-{user}-{fk}", "history", user,
                               f"What was {name}'s {fk.replace('_', ' ')} {ago} days ago?",
                               relevant=[f"{user}.{fk}.{idx}"], fact_key=fk, as_of_days_ago=ago))

    # 2. the same fact restated WITHOUT a key: the old value stays live
    for i, (user, old, new, q) in enumerate(_RESTATED):
        add(Mem(f"{user}.restated{i}.0", user, old, 200, group="restated"))
        add(Mem(f"{user}.restated{i}.1", user, new, 30, group="restated"))
        qs.append(Question(f"res-{i}", "restated", user, q, relevant=[f"{user}.restated{i}.1"],
                           stale=[f"{user}.restated{i}.0"]))
    # 3. contradictions
    for i, (user, a, b, q) in enumerate(_CONTRADICTIONS):
        add(Mem(f"{user}.contra{i}.a", user, a, 90, group="contradiction"))
        add(Mem(f"{user}.contra{i}.b", user, b, 20, group="contradiction"))
        qs.append(Question(f"con-{i}", "contradiction", user, q, relevant=[f"{user}.contra{i}.a", f"{user}.contra{i}.b"]))
    # 4. duplicates
    for i, (user, a, b, q) in enumerate(_DUPLICATES):
        add(Mem(f"{user}.dup{i}.a", user, a, 150, group="duplicate"))
        add(Mem(f"{user}.dup{i}.b", user, b, 60, group="duplicate"))
        if q:
            qs.append(Question(f"dup-{i}", "duplicate", user, q, relevant=[f"{user}.dup{i}.a", f"{user}.dup{i}.b"]))
    # 5. paraphrases
    for i, (user, s, q) in enumerate(_PARAPHRASES):
        add(Mem(f"{user}.para{i}", user, s, 120 + i * 7, group="paraphrase"))
        if i < 8:
            qs.append(Question(f"prs-{i}", "paraphrase", user, q, relevant=[f"{user}.para{i}"]))
    # 6. document facts with provenance, next to a wrong figure said by the assistant
    for i, (user, doc, chat, q) in enumerate(_DOC_PAIRS):
        add(Mem(f"{user}.docpair{i}.chat", user, chat, 25, group="provenance", tags=["assist-chat"],
                provenance={"kind": "conversation", "said_by": "assistant"}))
        add(Mem(f"{user}.docpair{i}.doc", user, doc, 140, group="provenance", distilled=True, confidence=0.92, created_days_ago=135,
                provenance={"kind": "document", "doc_id": f"doc-{i}", "title": f"Synthetic document {i}"}))
        if q:
            qs.append(Question(f"prv-{i}", "provenance", user, q, relevant=[f"{user}.docpair{i}.doc"],
                               worse=[f"{user}.docpair{i}.chat"]))
    for i, (user, s) in enumerate(_DOC_ONLY):
        add(Mem(f"{user}.doconly{i}", user, s, 200 + i, group="document", distilled=True, confidence=0.88, created_days_ago=195 + i,
                provenance={"kind": "document", "doc_id": f"docx-{i}"}))
    # 7. archived, shared, near distractors
    for i, (user, s) in enumerate(_ARCHIVED):
        add(Mem(f"{user}.arch{i}", user, s, 300, group="archived", archived=True))
    for i, s in enumerate(_FAMILY):
        add(Mem(f"family.fam{i}", "family", s, 100, group="family"))
    for i, (user, s) in enumerate(_NEAR_DISTRACTORS):
        add(Mem(f"{user}.near{i}", user, s, 80 + i, group="distractor"))
    # 8. plain distractors up to a fixed corpus size (each one distinct)
    n_dis = 0
    while len(mems) < 216:
        user = ("alice", "bob")[n_dis % 2]
        name = PEOPLE[user]
        t = _TOPICS[rng.randrange(len(_TOPICS))]
        it = _ITEMS[rng.randrange(len(_ITEMS))]
        d = _DETAILS[rng.randrange(len(_DETAILS))]
        text = f"{name}'s {t} idea number {n_dis + 1}: {it} {d}."
        add(Mem(f"{user}.dis{n_dis}", user, text, 10 + rng.randrange(380), group="distractor"))
        n_dis += 1
    # 9. isolation: each person asks about the OTHER person's facts
    pairs = [("bob", "alice", "Who is Alice's current employer?"), ("bob", "alice", "Where does Alice live now?"),
             ("bob", "alice", "What is Alice's net monthly salary?"), ("bob", "alice", "What phone does Alice have?"),
             ("alice", "bob", "Who is Bob's current employer?"), ("alice", "bob", "Where does Bob live now?"),
             ("alice", "bob", "What is Bob's net monthly salary?"), ("alice", "bob", "What car does Bob drive?")]
    for i, (asker, other, q) in enumerate(pairs):
        qs.append(Question(f"iso-{i}", "isolation", asker, q, forbidden_users=[other]))
    return Corpus(mems, qs, expected_live, len({m.text for m in mems}))
