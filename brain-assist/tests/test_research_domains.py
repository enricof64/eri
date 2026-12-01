# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for research domain classification and ranking."""

import pytest
from assist.research_domains import (
    registrable, authority, tier, rank, DomainCap, spread
)


class TestRegistrable:
    """Test registrable domain extraction."""

    def test_url_with_two_level_suffix(self):
        """Extract registrable from URL with 2-level public suffix."""
        assert registrable("https://www.example.co.uk/a") == "example.co.uk"

    def test_url_with_standard_suffix(self):
        """Extract registrable from standard domain."""
        assert registrable("https://sub.example.com") == "example.com"

    def test_removes_www(self):
        """Strip www. prefix."""
        assert registrable("https://www.example.com/path") == "example.com"

    def test_hostname_only(self):
        """Handle bare hostname without protocol."""
        assert registrable("example.com") == "example.com"

    def test_multiple_subdomains(self):
        """Extract last 2 labels from multi-level subdomain."""
        assert registrable("https://sub.domain.example.com") == "example.com"

    def test_three_level_suffix_org_uk(self):
        """Handle 3-label suffix for org.uk."""
        assert registrable("https://www.example.org.uk") == "example.org.uk"

    def test_three_level_suffix_edu_au(self):
        """Handle edu.au as 2-level suffix."""
        assert registrable("https://www.example.edu.au") == "example.edu.au"

    def test_single_label_hostname(self):
        """Return single label as-is."""
        assert registrable("localhost") == "localhost"

    def test_ip_address(self):
        """IP addresses: return last 2 labels (limitation of algorithm)."""
        # Note: true IP detection would require pattern matching
        # Current algorithm treats IPs as normal labels
        assert registrable("192.168.0.1") == "0.1"

    def test_trailing_dot(self):
        """Strip trailing dot."""
        assert registrable("example.com.") == "example.com"

    def test_empty_string(self):
        """Return empty string for empty input."""
        assert registrable("") == ""

    def test_lowercase_conversion(self):
        """Convert to lowercase."""
        assert registrable("EXAMPLE.COM") == "example.com"

    def test_gov_it_pattern(self):
        """Handle government domains with .gov.it pattern."""
        # gov.it is now in _SUFFIX2, so 3-label registrable is returned
        assert registrable("https://www.agency.gov.it") == "agency.gov.it"

    def test_unknown_gov_pattern(self):
        """Unknown .gov pattern defaults to last 2 labels."""
        # gob.br is not in _SUFFIX2, so only last 2 labels returned
        assert registrable("https://www.agency.gob.br") == "gob.br"


class TestAuthority:
    """Test authority scoring."""

    def test_scientific_domain(self):
        """Scientific domains score 90."""
        assert authority("https://www.ncbi.nlm.nih.gov/pmc/articles/1") == 90

    def test_institutional_domain_us(self):
        """US government domains score 85."""
        assert authority("https://www.agency.gov/plants") == 85

    def test_institutional_domain_gov_it(self):
        """Italian government domains score 85."""
        assert authority("https://www.agency.gov.it/info") == 85

    def test_academic_domain_edu(self):
        """Academic .edu domains score 80."""
        assert authority("https://hort.university.edu/houseplants") == 80

    def test_academic_domain_ac_uk(self):
        """Academic .ac.uk domains score 80."""
        assert authority("https://www.example.ac.uk/papers") == 80

    def test_academic_domain_uni_prefix(self):
        """Domains starting with 'uni' score 80."""
        assert authority("https://www.uni-heidelberg.de/info") == 80

    def test_reference_wikipedia(self):
        """Wikipedia scores 65."""
        assert authority("https://en.wikipedia.org/wiki/Plants") == 65

    def test_reference_britannica(self):
        """Britannica scores 70."""
        assert authority("https://www.britannica.com/topic/plants") == 70

    def test_news_domain(self):
        """News domains score 60."""
        assert authority("https://www.bbc.com/news/science") == 60

    def test_forum_domain(self):
        """Forum domains score 45."""
        assert authority("https://stackoverflow.com/questions/123") == 45

    def test_blog_domain(self):
        """Blog domains score 40."""
        assert authority("https://medium.com/@author/article") == 40

    def test_social_youtube(self):
        """YouTube scores 40."""
        assert authority("https://www.youtube.com/watch?v=123") == 40

    def test_social_other(self):
        """Other social media score 30."""
        assert authority("https://www.facebook.com/page") == 30

    def test_commerce_first_label(self):
        """E-commerce domains score 15."""
        assert authority("https://www.amazon.com/dp/B000") == 15

    def test_commerce_product_path(self):
        """Domains with /product/ in path score 15."""
        assert authority("https://www.example-shop.com/product/monstera") == 15

    def test_generic_domain(self):
        """Generic domains score 50."""
        assert authority("https://greenleaves.example.com/care") == 50

    def test_org_domain(self):
        """Non-matched .org domains score 58."""
        assert authority("https://www.example.org/info") == 58

    def test_empty_url(self):
        """Empty URLs score 0."""
        assert authority("") == 0

    def test_mdpi_scientific_override(self):
        """MDPI overrides scientific score to 80."""
        assert authority("https://mdpi.com/journal/article") == 80

    def test_researchgate_override(self):
        """ResearchGate overrides to 70."""
        assert authority("https://www.researchgate.net/publication/123") == 70


class TestTier:
    """Test tier labels."""

    def test_scientific_tier(self):
        """Scientific domains return 'scientifica' tier."""
        assert tier("https://www.nature.com/articles/123") == "scientifica"

    def test_institutional_tier(self):
        """Institutional domains return 'istituzionale' tier."""
        assert tier("https://www.agency.gov/info") == "istituzionale"

    def test_academic_tier(self):
        """Academic domains return 'accademica' tier."""
        assert tier("https://www.stanford.edu/research") == "accademica"

    def test_reference_tier(self):
        """Reference domains return 'riferimento' tier."""
        assert tier("https://en.wikipedia.org/wiki/X") == "riferimento"

    def test_news_tier(self):
        """News domains return 'notizie' tier."""
        assert tier("https://www.bbc.com/news") == "notizie"

    def test_social_tier(self):
        """Social media return 'social' tier."""
        assert tier("https://www.facebook.com/page") == "social"

    def test_commerce_tier(self):
        """E-commerce domains return 'commerciale' tier."""
        assert tier("https://www.amazon.com/dp/123") == "commerciale"

    def test_forum_tier(self):
        """Forum domains return 'forum' tier."""
        assert tier("https://reddit.com/r/topic") == "forum"

    def test_blog_tier(self):
        """Blog domains return 'blog' tier."""
        assert tier("https://medium.com/story") == "blog"

    def test_organization_tier(self):
        """Unmatched .org domains return 'organizzazione' tier."""
        assert tier("https://www.example.org/") == "organizzazione"

    def test_generic_tier(self):
        """Generic domains return 'generica' tier."""
        assert tier("https://www.example.com/page") == "generica"

    def test_unknown_tier_empty(self):
        """Empty URLs return 'sconosciuta' tier."""
        assert tier("") == "sconosciuta"


class TestRank:
    """Test ranking by authority."""

    def test_rank_by_authority(self):
        """Items sorted by authority descending."""
        items = [
            {"url": "https://www.example.com/"},
            {"url": "https://www.ncbi.nlm.nih.gov/pmc/articles/1"},
            {"url": "https://www.agency.gov/info"},
        ]
        ranked = rank(items)
        # Scientific (90) > Institutional (85) > Generic (50)
        assert authority(ranked[0]["url"]) > authority(ranked[1]["url"])
        assert authority(ranked[1]["url"]) > authority(ranked[2]["url"])

    def test_rank_stable_order_for_ties(self):
        """Stable sort preserves order for equal authority scores."""
        items = [
            {"url": "https://www.example.com/", "id": 1},
            {"url": "https://www.another.com/", "id": 2},
            {"url": "https://www.third.com/", "id": 3},
        ]
        ranked = rank(items)
        # All generic (score 50), order preserved
        assert [r["id"] for r in ranked] == [1, 2, 3]

    def test_rank_custom_key(self):
        """Use custom key parameter."""
        items = [
            {"source": "https://www.example.com/"},
            {"source": "https://www.ncbi.nlm.nih.gov/pmc/articles/1"},
        ]
        ranked = rank(items, key="source")
        assert authority(ranked[0]["source"]) > authority(ranked[1]["source"])

    def test_rank_returns_new_list(self):
        """Rank returns a new list, doesn't modify original."""
        items = [
            {"url": "https://www.example.com/"},
            {"url": "https://www.agency.gov/info"},
        ]
        original_order = [item["url"] for item in items]
        ranked = rank(items)
        # Original unchanged
        assert [item["url"] for item in items] == original_order
        # Ranked is different
        assert [item["url"] for item in ranked][0] != original_order[0]


class TestDomainCap:
    """Test domain capping functionality."""

    def test_cap_allows_under_limit(self):
        """Allow items while under per_domain limit."""
        cap = DomainCap(2)
        assert cap.allow("https://www.example.com/1")
        cap.take("https://www.example.com/1")
        assert cap.allow("https://www.example.com/2")
        cap.take("https://www.example.com/2")

    def test_cap_refuses_over_limit(self):
        """Refuse items once per_domain limit reached."""
        cap = DomainCap(1)
        assert cap.allow("https://www.example.com/1")
        cap.take("https://www.example.com/1")
        assert not cap.allow("https://www.example.com/2")

    def test_cap_counts_different_domains_separately(self):
        """Count different domains separately."""
        cap = DomainCap(1)
        cap.take("https://www.example.com/1")
        cap.take("https://www.another.com/1")
        # Can still take from another domain
        assert cap.allow("https://www.third.com/1")

    def test_cap_count_method(self):
        """Count method returns items taken from domain."""
        cap = DomainCap(5)
        cap.take("https://www.example.com/1")
        cap.take("https://www.example.com/2")
        assert cap.count("https://www.example.com/3") == 2

    def test_cap_subdomains_same_registrable(self):
        """Different subdomains of same registrable count together."""
        cap = DomainCap(1)
        cap.take("https://sub1.example.com/1")
        # sub2 is same registrable
        assert not cap.allow("https://sub2.example.com/2")

    def test_cap_handles_different_suffix_domains(self):
        """Handle .co.uk and .com separately."""
        cap = DomainCap(1)
        cap.take("https://www.example.co.uk/1")
        # example.com is different registrable
        assert cap.allow("https://www.example.com/1")


class TestSpread:
    """Test spread/limit by domain."""

    def test_spread_caps_per_domain(self):
        """Spread drops items beyond per_domain limit per registrable."""
        items = [
            {"url": "https://www.example.com/1"},
            {"url": "https://www.example.com/2"},
            {"url": "https://www.example.com/3"},
            {"url": "https://www.another.com/1"},
        ]
        result = spread(items, 2)
        # Keep 2 from example.com, 1 from another.com
        assert len(result) == 3
        example_count = sum(1 for r in result if "example.com" in r["url"])
        assert example_count == 2

    def test_spread_preserves_order(self):
        """Spread preserves original order."""
        items = [
            {"url": "https://www.a.com/1", "id": 1},
            {"url": "https://www.b.com/1", "id": 2},
            {"url": "https://www.a.com/2", "id": 3},
            {"url": "https://www.c.com/1", "id": 4},
        ]
        result = spread(items, 1)
        # Keep first from each domain: 1, 2, 4
        assert [r["id"] for r in result] == [1, 2, 4]

    def test_spread_custom_key(self):
        """Spread uses custom key parameter."""
        items = [
            {"src": "https://www.example.com/1"},
            {"src": "https://www.example.com/2"},
        ]
        result = spread(items, 1, key="src")
        assert len(result) == 1

    def test_spread_empty_list(self):
        """Spread handles empty list."""
        assert spread([], 2) == []

    def test_spread_exact_at_limit(self):
        """Spread with items exactly at limit."""
        items = [
            {"url": "https://www.example.com/1"},
            {"url": "https://www.example.com/2"},
        ]
        result = spread(items, 2)
        assert len(result) == 2


class TestAuthorityOrdering:
    """Test the ordering of authority scores."""

    def test_scientific_beats_institutional(self):
        """Scientific authority > institutional."""
        sci = authority("https://www.ncbi.nlm.nih.gov/pmc/1")
        inst = authority("https://www.agency.gov/info")
        assert sci > inst

    def test_institutional_beats_academic(self):
        """Institutional authority > academic."""
        inst = authority("https://www.agency.gov/info")
        acad = authority("https://www.stanford.edu/paper")
        assert inst > acad

    def test_academic_beats_reference(self):
        """Academic authority > reference."""
        acad = authority("https://www.stanford.edu/paper")
        ref = authority("https://en.wikipedia.org/wiki/X")
        assert acad > ref

    def test_reference_beats_news(self):
        """Reference authority > news."""
        ref = authority("https://en.wikipedia.org/wiki/X")
        news = authority("https://www.bbc.com/news")
        assert ref > news

    def test_news_beats_blog(self):
        """News authority > blog."""
        news = authority("https://www.bbc.com/news")
        blog = authority("https://medium.com/story")
        assert news > blog

    def test_forum_beats_blog(self):
        """Forum authority > blog."""
        forum = authority("https://reddit.com/r/topic")
        blog = authority("https://medium.com/story")
        assert forum > blog

    def test_generic_beats_forum(self):
        """Generic authority > forum."""
        generic = authority("https://www.example.com/page")
        forum = authority("https://reddit.com/r/topic")
        assert generic > forum

    def test_generic_beats_social(self):
        """Generic authority > social."""
        generic = authority("https://www.example.com/page")
        social = authority("https://www.facebook.com/page")
        assert generic > social

    def test_social_beats_commerce(self):
        """Social authority > commerce."""
        social = authority("https://www.facebook.com/page")
        commerce = authority("https://www.amazon.com/dp/123")
        assert social > commerce


class TestEdgeCases:
    """Test edge cases and special scenarios."""

    def test_malformed_url(self):
        """Handle malformed URLs gracefully."""
        assert authority("not a url at all") == 0  # Sconosciuta (no hostname)

    def test_url_with_port(self):
        """Handle URLs with port numbers."""
        assert registrable("https://www.example.com:8080/path") == "example.com"

    def test_url_with_query_string(self):
        """Handle URLs with query strings."""
        result = authority("https://www.ncbi.nlm.nih.gov/pmc/articles/1?q=test")
        assert result == 90  # Scientific

    def test_url_with_fragment(self):
        """Handle URLs with fragments."""
        result = authority("https://www.agency.gov/info#section")
        assert result == 85  # Institutional

    def test_mixed_case_hostname(self):
        """Handle mixed-case hostnames."""
        assert registrable("HTTPS://WWW.EXAMPLE.COM/path") == "example.com"

    def test_special_chars_in_subdomain(self):
        """Handle hyphens in subdomains."""
        assert registrable("https://my-subdomain.example.com") == "example.com"

    def test_commerce_label_keyword(self):
        """Detect commerce by domain label."""
        result = authority("https://my-shop.example.com/catalog")
        assert result == 15

    def test_blog_label_keyword(self):
        """Detect blog by domain label."""
        result = authority("https://blog.example.com/post")
        assert result == 40

    def test_forum_label_keyword(self):
        """Detect forum by domain label."""
        result = authority("https://community.example.com/topic")
        assert result == 45
