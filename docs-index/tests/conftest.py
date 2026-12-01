# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import os
import re
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from docs_index import EMBED_DIM  # noqa: E402


class FakeEmbedder:
    """Deterministic, offline: hashed character trigrams of the text. Similar spellings -> similar vectors."""
    name = "fake-trigram@1"

    def __init__(self):
        self.calls = 0
        self.units = 0

    def vec(self, text: str) -> np.ndarray:
        v = np.zeros(EMBED_DIM, np.float32)
        t = " " + re.sub(r"\W+", " ", text.lower()) + " "
        for i in range(len(t) - 2):
            h = int(hashlib.md5(t[i:i + 3].encode()).hexdigest()[:8], 16)
            v[h % EMBED_DIM] += 1.0
        return v

    def embed(self, texts):
        self.calls += 1
        self.units += len(texts)
        return np.vstack([self.vec(t) for t in texts])

    def embed_one(self, text):
        return self.vec(text)


@pytest.fixture
def fake():
    return FakeEmbedder()


def so_html(qid, title, tags, qtext, answers, qdate="Feb 21 '18 at 09:24"):
    """A page shaped like the sotoki output the real ZIM has (verified against a live page)."""
    tag_html = "".join(f'<a class="post-tag" href="../../questions/tagged/{t}" rel="tag">{t}</a>' for t in tags)
    ans = ""
    for aid, score, accepted, author, body, adate in answers:
        cls = "answer  accepted-answer" if accepted else "answer"
        itemprop = "acceptedAnswer" if accepted else "suggestedAnswer"
        ans += (f'<div class="{cls}" data-answerid="{aid}" data-score="{score}" id="answer-{aid}" itemprop="{itemprop}">'
                f'<div class="postcell"><div class="s-prose js-post-body" itemprop="text">{body}</div>'
                f'<div class="post-signature"><div class="s-user-card"><time class="s-user-card--time" datetime="answered {adate}">answered {adate}</time>'
                f'<a class="s-user-card--link" href="../../users/1/x">{author}</a></div></div></div></div>')
    return (f'<html><head><title>{title} - Stack Overflow</title></head><body><div id="mainbar"><h1>{title}</h1>'
            f'<div class="question" data-questionid="{qid}" data-score="3" id="question"><div class="postcell">'
            f'<div class="s-prose js-post-body" itemprop="text">{qtext}</div>{tag_html}'
            f'<div class="post-signature owner"><div class="s-user-card"><time class="s-user-card--time" datetime="asked {qdate}">asked</time>'
            f'<a class="s-user-card--link" href="../../users/2/y">Asker</a></div></div></div></div>'
            f'<div id="answers">{ans}</div></div></body></html>')
