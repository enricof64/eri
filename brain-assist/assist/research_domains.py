# SPDX-License-Identifier: AGPL-3.0-only
"""Web research domain classification and ranking.

Provides authority-based ranking of URLs for source prioritization.
"""

import re
from urllib.parse import urlsplit

# Two-level public suffixes that require 3-label registrable domains
_SUFFIX2 = {
    'co.uk', 'org.uk', 'ac.uk', 'gov.uk', 'nhs.uk',
    'com.au', 'org.au', 'edu.au', 'gov.au',
    'co.jp', 'ac.jp', 'go.jp',
    'co.nz', 'govt.nz',
    'com.br', 'gov.br',
    'co.in', 'gov.in', 'ac.in', 'edu.in',
    'com.mx', 'gob.mx',
    'gob.es',
    'gouv.fr',
    'gc.ca',
    'com.cn', 'edu.cn', 'gov.cn',
    'co.za', 'ac.za', 'gov.za',
    'com.tr', 'gov.tr',
    'gov.it', 'ac.it', 'edu.it',
}

_SCIENTIFIC_DOMAINS = {
    'ncbi.nlm.nih.gov', 'nih.gov', 'doi.org', 'arxiv.org', 'nature.com',
    'science.org', 'sciencedirect.com', 'springer.com', 'link.springer.com',
    'wiley.com', 'onlinelibrary.wiley.com', 'cochranelibrary.com', 'jstor.org',
    'plos.org', 'frontiersin.org', 'mdpi.com', 'biorxiv.org', 'ssrn.com',
    'researchgate.net', 'semanticscholar.org', 'scholar.archive.org',
    'iso.org', 'ieee.org', 'acm.org', 'cell.com', 'tandfonline.com',
    'sagepub.com', 'oup.com', 'academic.oup.com', 'cambridge.org',
    'bmj.com', 'thelancet.com', 'nejm.org', 'jamanetwork.com',
}

_SCIENTIFIC_SCORES = {
    'mdpi.com': 80,
    'researchgate.net': 70,
    'semanticscholar.org': 75,
}

_INSTITUTIONAL_DOMAINS = {
    'europa.eu', 'who.int', 'un.org', 'oecd.org', 'worldbank.org',
    'imf.org', 'fao.org', 'unesco.org', 'istat.it', 'governo.it',
    'salute.gov.it', 'ec.europa.eu', 'admin.ch', 'bund.de', 'gov.uk',
}

_NEWS_DOMAINS = {
    'reuters.com', 'apnews.com', 'bbc.co.uk', 'bbc.com',
    'theguardian.com', 'nytimes.com', 'ft.com',
    'economist.com', 'lemonde.fr', 'ansa.it',
    'corriere.it', 'repubblica.it', 'ilsole24ore.com',
    'lastampa.it', 'elpais.com', 'spiegel.de',
    'npr.org', 'aljazeera.com', 'wsj.com', 'bloomberg.com',
}

_REFERENCE_DOMAINS = {
    'wikipedia.org': 65, 'britannica.com': 70, 'treccani.it': 70,
    'larousse.fr': 70, 'merriam-webster.com': 70, 'oxfordreference.com': 70,
    'wikimedia.org': 60,
}

_SOCIAL_DOMAINS = {
    'facebook.com': 30, 'instagram.com': 30, 'tiktok.com': 30,
    'x.com': 30, 'twitter.com': 30, 'pinterest.com': 30,
    'linkedin.com': 30, 'youtube.com': 40, 'threads.net': 30,
}

_COMMERCE_FIRST_LABELS = {
    'amazon', 'ebay', 'aliexpress', 'alibaba', 'etsy', 'temu', 'shein',
    'zalando', 'walmart', 'target', 'bestbuy', 'idealo', 'trovaprezzi',
    'kelkoo', 'manomano', 'leroymerlin', 'ikea', 'mediaworld', 'unieuro',
    'cdiscount', 'otto', 'rakuten', 'wish',
}

_BLOG_DOMAINS = {
    'medium.com', 'substack.com', 'blogspot.com',
    'wordpress.com', 'tumblr.com',
}

_FORUM_DOMAINS = {
    'reddit.com', 'stackexchange.com', 'stackoverflow.com',
    'quora.com',
}


def registrable(host_or_url: str) -> str:
    """Extract the registrable domain from a URL or hostname.

    Handles public suffixes like .co.uk, strips www., and returns
    the appropriate domain suffix. IP addresses and single labels
    are returned as-is.
    """
    if not host_or_url:
        return ""

    # If it looks like a URL, extract hostname
    if "://" in host_or_url:
        try:
            parts = urlsplit(host_or_url)
            hostname = parts.netloc
        except Exception:
            return ""
    else:
        hostname = host_or_url

    if not hostname:
        return ""

    # Lowercase and strip whitespace
    hostname = hostname.lower().strip()

    # Remove port if present
    if ':' in hostname:
        hostname = hostname.split(':')[0]

    # Remove trailing dot
    if hostname.endswith('.'):
        hostname = hostname[:-1]

    # Remove leading www.
    if hostname.startswith('www.'):
        hostname = hostname[4:]

    # Split into labels
    labels = hostname.split('.')

    # Handle IP addresses and single labels
    if len(labels) == 1:
        return labels[0]

    # Check for known 2-level suffixes
    if len(labels) >= 2:
        suffix = '.'.join(labels[-2:])
        if suffix in _SUFFIX2:
            # Return last 3 labels if available
            if len(labels) >= 3:
                return '.'.join(labels[-3:])
            else:
                return suffix

    # Default: return last 2 labels
    return '.'.join(labels[-2:])


def _classify(url: str) -> tuple[int, str]:
    """Classify a URL and return (score, tier_label).

    Implements the tier classification rules in order.
    """
    if not url or not url.strip():
        return (0, "sconosciuta")

    try:
        parts = urlsplit(url)
        hostname = (parts.hostname or "").lower().rstrip('.')
        path = parts.path.lower() if parts.path else ""
    except Exception:
        return (0, "sconosciuta")

    if not hostname:
        return (0, "sconosciuta")

    reg = registrable(url)

    # Rule 1: Scientifica (90, with per-domain overrides)
    for domain in _SCIENTIFIC_DOMAINS:
        if hostname == domain or hostname.endswith('.' + domain):
            score = _SCIENTIFIC_SCORES.get(domain, 90)
            return (score, "scientifica")

    # Rule 2: Istituzionale (85)
    if hostname.endswith('.gov') or hostname.endswith('.mil') or hostname.endswith('.int'):
        return (85, "istituzionale")

    # Check for .gov., .gob., .gouv. patterns
    if '.gov.' in hostname or '.gob.' in hostname or '.gouv.' in hostname:
        return (85, "istituzionale")

    for domain in _INSTITUTIONAL_DOMAINS:
        if hostname == domain or hostname.endswith('.' + domain):
            return (85, "istituzionale")

    # Rule 3: Accademica (80)
    if hostname.endswith('.edu'):
        return (80, "accademica")

    labels = hostname.split('.')
    # Check for ac/edu before country code
    if len(labels) >= 3:
        if labels[-2] in {'ac', 'edu'}:
            return (80, "accademica")

    # Check for uni/univ/specific institutions
    for label in labels[:-1]:  # Exclude TLD
        # "univ…" or a short Italian-style acronym (unimi, unibo, unipd); a bare
        # "uni" prefix would also catch shops and banks (unieuro, unicredit).
        if 'univ' in label or re.fullmatch(r"uni([a-z]{2,3}|-[a-z-]+)", label):
            return (80, "accademica")
        if label in {'polimi', 'polito', 'ethz', 'epfl', 'mit', 'caltech', 'stanford', 'harvard', 'ox', 'cam'}:
            return (80, "accademica")

    # Rule 4: Riferimento (70/65)
    for domain, score in _REFERENCE_DOMAINS.items():
        if hostname == domain or hostname.endswith('.' + domain):
            return (score, "riferimento")

    # Rule 5: Notizie (60)
    for domain in _NEWS_DOMAINS:
        if hostname == domain or hostname.endswith('.' + domain):
            return (60, "notizie")

    # Rule 6: Commerciale (15)
    # Check first label of registrable
    reg_labels = reg.split('.')
    if reg_labels[0] in _COMMERCE_FIRST_LABELS:
        return (15, "commerciale")

    # Check for commerce keywords in any label (substring match)
    commerce_keywords = {'shop', 'store', 'negozio', 'outlet', 'coupon', 'offerte', 'deals', 'deal'}
    for label in labels:
        if any(kw in label for kw in commerce_keywords):
            return (15, "commerciale")

    # Check path for commerce patterns
    commerce_patterns = ['/product/', '/products/', '/prodotto/', '/prodotti/', '/shop/', '/p/', '/dp/', '/cart', '/checkout', '/buy/']
    for pattern in commerce_patterns:
        if pattern in path:
            return (15, "commerciale")

    # Rule 7: Social (30)
    for domain in _SOCIAL_DOMAINS:
        if hostname == domain or hostname.endswith('.' + domain):
            return (_SOCIAL_DOMAINS[domain], "social")

    # Rule 8: Forum (45)
    if hostname == 'reddit.com' or hostname.endswith('.reddit.com'):
        return (45, "forum")
    for domain in ['stackexchange.com', 'stackoverflow.com', 'quora.com']:
        if hostname == domain or hostname.endswith('.' + domain):
            return (45, "forum")

    for label in labels:
        if label in {'forum', 'community'}:
            return (45, "forum")

    # Rule 9: Blog (40)
    for domain in _BLOG_DOMAINS:
        if hostname == domain or hostname.endswith('.' + domain):
            return (40, "blog")

    for label in labels:
        if label == 'blog':
            return (40, "blog")

    # Rule 10: Organizzazione (58)
    if reg.endswith('.org') or '.org.' in reg:
        return (58, "organizzazione")

    # Rule 11: Generica (50)
    return (50, "generica")


def authority(url: str) -> int:
    """Return authority score 0-100 for a URL."""
    score, _ = _classify(url)
    return score


def tier(url: str) -> str:
    """Return tier label for a URL."""
    _, label = _classify(url)
    return label


def rank(items: list[dict], key: str = "url") -> list[dict]:
    """Sort items by authority descending (stable sort)."""
    return sorted(items, key=lambda x: authority(x[key]), reverse=True)


class DomainCap:
    """Track and limit counts per registrable domain."""

    def __init__(self, per_domain: int):
        """Initialize with maximum items per domain."""
        self.per_domain = per_domain
        self.counts = {}

    def count(self, url: str) -> int:
        """Get current count for a domain."""
        reg = registrable(url)
        return self.counts.get(reg, 0)

    def allow(self, url: str) -> bool:
        """Check if we can take another item from this domain."""
        return self.count(url) < self.per_domain

    def take(self, url: str) -> None:
        """Increment count for domain."""
        reg = registrable(url)
        self.counts[reg] = self.counts.get(reg, 0) + 1


def spread(items: list[dict], per_domain: int, key: str = "url") -> list[dict]:
    """Keep order, drop items beyond per_domain for the same registrable."""
    cap = DomainCap(per_domain)
    result = []
    for item in items:
        if cap.allow(item[key]):
            result.append(item)
            cap.take(item[key])
    return result
