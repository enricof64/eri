# SPDX-License-Identifier: AGPL-3.0-only
"""Filter + parse a real (tiny) ZIM written on the fly: 200 question pages, a few assets, redirects."""
import pytest

pytest.importorskip("libzim")
from libzim.writer import Creator, Hint, Item, StringProvider  # noqa: E402

from conftest import so_html  # noqa: E402
from docs_index import build as B  # noqa: E402
from docs_index import sources as S  # noqa: E402
from docs_index.search import DocsIndex  # noqa: E402


class Page(Item):
    def __init__(self, path, title, html, mime="text/html"):
        super().__init__()
        self._p, self._t, self._h, self._m = path, title, html, mime

    def get_path(self): return self._p
    def get_title(self): return self._t
    def get_mimetype(self): return self._m
    def get_contentprovider(self): return StringProvider(self._h)
    def get_hints(self): return {Hint.FRONT_ARTICLE: self._m == "text/html"}


def good(i):
    return so_html(str(i), f"Cancel kotlin coroutine {i}", ["kotlin", "kotlin-coroutines"],
                   "<p>how</p>", [(str(i * 10), 7, i % 2 == 0, "Ann", "<p>Call <code>job.cancel()</code></p>", "Jun 1 '20 at 10:00")])


@pytest.fixture
def zim(tmp_path):
    path = tmp_path / "stackoverflow.com_en_all_2099-01.zim"
    with Creator(str(path)).config_indexing(False, "eng").set_mainpath("questions/0") as c:
        for i in range(200):
            if i % 4 == 0:      # wrong tag: not ours
                h = so_html(str(i), f"oracle {i}", ["oracle-database"], "<p>q</p>", [(str(i * 10), 99, True, "Bob", "<p>a</p>", "Jun 1 '20")])
            elif i % 4 == 1:    # right tag, answer too weak
                h = so_html(str(i), f"weak {i}", ["python"], "<p>q</p>", [(str(i * 10), 2, False, "Bob", "<p>a</p>", "Jun 1 '20")])
            else:
                h = good(i)
            c.add_item(Page(f"questions/{i}/slug-{i}", f"Q {i}", h))
        c.add_item(Page("static/css/x.css", "css", "body{}", "text/css"))
    return path


def test_zim_range_filters_to_tag_and_quality(zim):
    n = S.zim_ranges(str(zim), step=60)
    assert len(n) >= 2
    cfg = {"type": "so", "shard": "so", "site": "so", "tag_filter": True, "min_score": 5}
    units = [u for a, b in n for u in S.parse_zim_range((str(zim), a, b, cfg))]
    assert len(units) == 100                                   # i % 4 in (2, 3) -> 100 of 200 pages
    assert all(u["id"].startswith("so:") and u["licence"] == "CC BY-SA 4.0" for u in units)
    assert {u["book"] for u in units} == {"so"}
    # 3.0 post: copy flag would be "no"
    assert units[0]["author"] == "Ann" and units[0]["url_path"].startswith("questions/")


def test_full_build_from_zim_with_parallel_workers_and_search(zim, tmp_path, fake):
    plan = {"shards": {"so": [{"type": "so", "zim": str(zim), "shard": "so", "site": "so", "tag_filter": True, "min_score": 5}]}}
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    rc = B.build_shard("so", plan["shards"]["so"], str(tmp_path / "o"), embedder=E, workers=2, checkpoint_units=20, log=lambda *_: None)
    assert rc == 0
    idx = DocsIndex(tmp_path / "o", embed=fake.embed_one, embed_name=fake.name)
    r = idx.search("cancel kotlin coroutine job.cancel", source="stackoverflow", limit=4)
    assert len(r["results"]) == 4 and all(x["copy"] == "ask" for x in r["results"])
    assert "post" in r["results"][0]["attribution"] and "CC BY-SA 4.0" in r["results"][0]["attribution"]


def test_cluster_order_reader_finds_the_same_units_as_the_entry_reader(zim):
    from docs_index import zimscan
    cfg = {"type": "so", "shard": "so", "site": "so", "tag_filter": True, "min_score": 5}
    by_entry = {u["id"] for a, b in S.zim_ranges(str(zim), step=60) for u in S.parse_zim_range((str(zim), a, b, cfg))}
    by_cluster = {u["id"] for a, b in zimscan.cluster_ranges(str(zim), step=1) for u in S.parse_zim_clusters((str(zim), a, b, cfg))}
    assert len(by_entry) == 100 and by_cluster == by_entry
    z = zimscan.ZimClusters(str(zim))
    assert z.cluster_count >= 1 and sum(len(z.read_cluster(i)) for i in range(z.cluster_count)) >= 200
