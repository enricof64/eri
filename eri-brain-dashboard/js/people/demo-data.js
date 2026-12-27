// SPDX-License-Identifier: MPL-2.0
/**
 * Invented people for the demo source (localhost with `?people-demo=1`) and the tests. Nobody here exists. Dates are offsets from
 * «today» so the screens always have something upcoming, overdue and recent.
 */
import { addDays } from './dates.js';

export const ME = 1;

/** [id, first, last, job, company, description, birthdate (MM-DD, with year), updated days ago] */
const PEOPLE = [
  [1, 'Ada', 'Lindqvist', 'Illustrator', 'Studio Fjord', 'That is me.', '1988-03-14', 2],
  [2, 'Bruno', 'Lindqvist', 'Carpenter', 'Fjord Joinery', 'Partner. Allergic to cats.', '1986-07-02', 1],
  [3, 'Cleo', 'Lindqvist', '', '', 'Our daughter, loves rock pools.', '2016-12-30', 3],
  [4, 'Dora', 'Moretti', 'Retired teacher', '', 'Grandma on mum\'s side. Calls on Sundays.', '1951-01-09', 5],
  [5, 'Gino', 'Ferrante', 'Retired baker', '', 'Dora\'s partner of many years.', '1949-09-21', 40],
  [6, 'Elia', 'Rossi', 'Product designer', 'Kestrel Labs', 'Colleague from the old studio.', '1990-05-18', 9],
  [7, 'Fiona', 'Marchetti', 'Midwife', '', 'Friend since school. Linked in the photo library.', '1988-10-05', 12],
  [8, 'Moretti', 'Dora', '', '', 'Possible duplicate of Dora Moretti.', '', 90],
  [9, 'Hana', 'Okafor', 'Architect', 'Kestrel Labs', 'Neighbour, two doors down.', '1984-11-27', 20],
];

export function people(today) {
  return PEOPLE.map(([id, first, last, job, company, description, birth, ago]) => ({
    id, first_name: first, last_name: last, name: `${first} ${last}`.trim(), complete_name: `${first} ${last}`.trim(),
    job: job || null, company: company || null, description: description || null, birthdate: birth,
    last_updated: `${addDays(today, -ago)}T09:00:00Z`,
  }));
}

/** Edges as stored: «person is type of other» (canonical orientation). */
export function relations() {
  return [
    { id: 1, person_id: 2, other_id: 1, type: 'partner', side: null, source: 'manual' },
    { id: 2, person_id: 1, other_id: 3, type: 'parent', side: null, source: 'manual' },
    { id: 3, person_id: 4, other_id: 1, type: 'grandparent', side: 'maternal', source: 'manual' },
    { id: 4, person_id: 4, other_id: 5, type: 'partner', side: null, source: 'manual' },
    { id: 5, person_id: 6, other_id: 1, type: 'colleague', side: null, source: 'manual' },
    { id: 6, person_id: 7, other_id: 1, type: 'friend', side: null, source: 'manual' },
    { id: 7, person_id: 9, other_id: 1, type: 'neighbour', side: null, source: 'manual' },
    { id: 8, person_id: 6, other_id: 9, type: 'colleague', side: null, source: 'manual' },
    { id: 9, person_id: 5, other_id: 1, type: 'other', side: null, source: 'proposed' },
  ];
}

/** [id, person, daysAgo, kind, source, summary, description?] (a messaging or mail row is the ingest's counts line plus its short text) */
const IX = [
  [1, 4, 3, 'call', 'call_note', 'Sunday call. She wants the pear tart recipe written down.'],
  [2, 4, 17, 'meeting', 'manual', 'Lunch at hers. Gino showed the new greenhouse.'],
  [3, 4, 52, 'message', 'messaging', '×12 (↓8 ↑4)', 'Dora sent photos of the garden and asked which pear tree to prune; agreed to look at it on Saturday.'],
  [12, 4, 5, 'mail', 'mail', '×3 (↓2 ↑1)', 'Thread about the shelves: she prefers the oak, wants delivery before 2026-12-20; open question: who collects the key.'],
  [4, 4, 120, 'call', 'call_note', 'Birthday call, long one.'],
  [5, 6, 9, 'mail', 'mail', '×2 (↓2 ↑0)', 'Feedback on the portfolio; asks for a call next week.'],
  [6, 6, 31, 'meeting', 'manual', 'Coffee, talked about the move to Kestrel.'],
  [7, 7, 6, 'message', 'messaging', '×5 (↓3 ↑2)', 'Planned the weekend by the lake; Fiona books the guesthouse.'],
  [8, 7, 6, 'photo', 'photo', 'Lake day'],
  [9, 7, 40, 'event', 'manual', 'Her birthday dinner.'],
  [10, 2, 1, 'note', 'manual', 'Picked the oak for the shelves.'],
  [11, 9, 20, 'note', 'manual', 'Borrowed the ladder.'],
];

export function interactions(today) {
  return IX.map(([id, person, ago, kind, source, summary, description]) => ({
    id, person_id: person, summary, description: description || '', date: addDays(today, -ago), occurred_at: null, kind, source, external_ref: null, recording_consent: null,
  }));
}

/** [id, person, text, direction, dueOffset|null, status, source] */
const CM = [
  [1, 4, 'Write down the pear tart recipe for Dora', 'owed_by_me', 4, 'open', 'manual'],
  [2, 4, 'Dora wants to be sent the lake photos', 'owed_by_me', -2, 'open', 'manual'],
  [3, 4, 'Dora lends the sewing machine for the costume', 'owed_to_me', 14, 'open', 'manual'],
  [4, 6, 'Send Elia the portfolio template', 'owed_by_me', null, 'proposed', 'agent'],
  [5, 7, 'Fiona asked for the name of the lake guesthouse', 'owed_by_me', 1, 'proposed', 'agent'],
  [6, 9, 'Return the ladder to Hana', 'owed_by_me', null, 'done', 'manual'],
];

export function commitments(today) {
  return CM.map(([id, person, text, direction, off, status, source]) => ({
    id, person_id: person, interaction_id: null, text, direction, due: off === null ? null : addDays(today, off), status, source, needs_confirmation: status === 'proposed',
  }));
}

export const PHOTO_LINKS = [{ id: 1, person_id: 7, provider: 'photo-service', provider_account: 'demo', provider_person_id: 'p-fiona', linked_by: 'ada', created_at: '2026-10-01T10:00:00Z' }];

export function photos(today) {
  return [0, 6, 6, 33, 80].map((ago, i) => ({ id: `demo-asset-${i + 1}`, taken_at: `${addDays(today, -ago)}T15:20:00Z` }));
}

export function reminders(today) {
  return [{ id: 1, title: 'Ask about the greenhouse tomatoes', initial_date: addDays(today, 10), next_expected_date: addDays(today, 10), frequency_type: 'one_time' }];
}

/** The people of the invented photo library a contact can be linked to. */
export const PHOTO_PEOPLE = [{ id: 'p-fiona', name: 'Fiona' }, { id: 'p-gus', name: 'Gus' }, { id: 'p-hana', name: 'Hana' }];
/** Addresses the interactions ingest could not match with certainty (masked label, the contacts it could be). */
export const CANDIDATES = [
  { id: 'c1', source: 'mail', label: 'h***@example.org', why: 'many', first_day: '2026-12-10', last_day: '2026-12-20', n: 6, suggested: [{ person_id: 4, name: 'Dora Moretti' }, { person_id: 8, name: 'Moretti Dora' }] },
];
