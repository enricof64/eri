<!-- SPDX-License-Identifier: MPL-2.0 -->
# ERI Files: asking questions about the content (`ask`)

`POST /v1/files/ask` and `POST /v1/files/{space}/ask` answer a question from the text of the files a person may read, with
citations. It is **off** unless `ERI_FILES_ASK=1` (and `ERI_FILES_RAG_URL` is set); off, the routes answer `404` like any
route that does not exist.

## What it uses

The text of every file is already in the Brain's document index once stage 6 is on (`source=files`,
`doc_id=/files/<scope>/<href>`, the hash of the content that was read, the pages of a PDF). `ask` indexes nothing: it
searches that index and checks every answer against the file store.

## Request and answer

```json
{"query": "What is the Northwind budget?", "space": "personal-alice", "limit": 8, "answer": true}
```

`space` (only on `/v1/files/ask`) narrows to one space; without it every space the caller can read is searched.
`limit` is 1 to 20 (default 8). `answer: false` skips the written answer.

```json
{"query": "...", "answer": "The budget is 4200 units [1].",
 "sources": [{"n": 1, "space": "personal-alice", "item": "<uuid>", "path": "Work/budget.pdf", "title": "budget.pdf",
              "page": 3, "page_end": 3, "score": 0.91, "snippet": "..."}]}
```

* `sources` are the citations: path (relative to the granted folder, with `root`, for a person who has only a folder),
  page when the file has pages, and the passage. `[n]` in `answer` points at `n`.
* `answer` is written by the model service of the pipeline (`ERI_FILES_LLM_URL`) from those passages only. Without that
  service, or when it fails, `answer` is `null` and the sources are still returned.
* `502 index_unavailable`: the document index did not answer. `400 bad_request`: empty or too long a question.

## Who sees what

Two separate checks, so a fault in one does not open a door:

1. **The search is narrowed first.** A person with the space gets the prefix of the space; a person with only a granted
   folder gets the prefix of that folder (it ends in `/`, so `Tax` never matches `Tax2`). Other people's passages are not
   even fetched.
2. **Every passage is judged again against the store**, at the moment of the question: the file must still exist in that
   space, be visible to the caller (the same rule as every other route: grants, read-only or not), must not be under a
   `.nobrain` marker (also one added after the indexing), and its **current hash must equal the hash that was indexed**.
   A passage of an older version of a file is dropped, never shown as today's text.

A person whose grant is removed loses the passages on the very next question. A space the caller cannot read is
`404 not_found`, as everywhere.

## Tests

`cargo test -p eri-files-server --test ask`: a stand-in index that is deliberately careless (it returns everything it
holds, whatever it is asked) proves the second check; the recorded request proves the first.
