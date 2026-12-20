"""Read public articles into memory, grouped and paced by host."""

import collections
import concurrent.futures as futures
import ipaddress
import re
import socket
import time
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser

import urllib3
from requests import Request

BOT = "GNewsBRBot"
HEADERS = {
    "User-Agent": "GNewsBRBot/0.1 (+https://github.com/WittmannF/gnewsbr)",
    "Accept-Language": "pt-BR,pt;q=0.9",
}


def parse_url(url):
    p = urlsplit(url)
    if (
        p.scheme not in ("http", "https")
        or not p.hostname
        or p.username is not None
        or p.port not in (None, 80, 443)
        or "\\" in url
        or "%" in p.netloc
    ):
        raise ValueError("bad URL")
    return p


def get(url, cap=3500000):
    # Pin the validated address for this connection, retaining the publisher's
    # Host header, TLS SNI and certificate check. Never forward credentials.
    p = parse_url(url)
    port = p.port or (443 if p.scheme == "https" else 80)
    ips = [
        ipaddress.ip_address(row[4][0])
        for row in socket.getaddrinfo(p.hostname, port, type=socket.SOCK_STREAM)
    ]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ValueError("non-public host")
    addr = str(min(ips, key=lambda ip: ip.version))
    if p.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(
            addr, port, server_hostname=p.hostname, assert_hostname=p.hostname
        )
    else:
        pool = urllib3.HTTPConnectionPool(addr, port)
    path = Request("GET", url).prepare().path_url
    with (
        pool,
        pool.urlopen(
            "GET",
            path,
            headers={**HEADERS, "Host": p.netloc},
            retries=False,
            redirect=False,
            preload_content=False,
            timeout=urllib3.Timeout(connect=4, read=7),
        ) as r,
    ):
        if r.status != 200:
            return r.status, b"", r.headers
        data = r.read(cap + 1)
        if len(data) > cap:
            return 413, b"", r.headers
        return r.status, data, r.headers


def robots(origin):
    status, data, _ = get(origin + "/robots.txt", 1000000)
    if status in (404, 410):
        return None
    if status != 200:
        raise ValueError("robots unavailable")
    rp = RobotFileParser()
    rp.parse(data.decode("utf-8", "replace").splitlines())
    return rp


def norm(s):
    return " ".join(re.findall(r"\w+", s.casefold()))


def extract(raw, title):
    from lxml import html
    import trafilatura

    tree = html.fromstring(raw)
    if re.search(rb'["\']isAccessibleForFree["\']\s*:\s*["\']?false', raw, re.I):
        return "restricted", ""
    text = (
        trafilatura.extract(
            raw, include_tables=False, include_comments=False, favor_precision=True, deduplicate=True
        )
        or ""
    )
    lines = [
        l.strip()
        for l in text.splitlines()
        if len(l.split()) >= 6
        and not re.search(
            r"^(publicidade|leia (também|mais)|assine |siga (o|a) |compartilhe|receba |clique aqui|veja (ainda|também)|inscreva-se)",
            l,
            re.I,
        )
    ]
    text = "\n".join(lines)
    if re.search(
        r"exclusiv[oa] para assinantes|assine para (ler|continuar)|faça login para continuar|acesso exclusivo aos assinantes",
        text,
        re.I,
    ):
        return "restricted", ""
    if len(text.split()) < 120:
        return "short", ""
    if len(text.split()) > 5000:
        return "oversize", ""

    def terms(t):
        return {w for w in norm(t).split() if len(w) >= 4}

    keywords = terms(title)
    if keywords and len(terms(text) & keywords) < min(2, len(keywords)):
        return "off_topic", ""
    if not tree.xpath("//article|//main|//p"):
        return "no_article", ""
    return "usable", text


def host_group(items):
    rules = {}
    next_request = 0
    for a in items:
        status, body = "redirect", ""
        url = a["url"]
        try:
            for _ in range(4):
                p = parse_url(url)
                if p.hostname.removeprefix("www.") != parse_url(a["url"]).hostname.removeprefix("www."):
                    break
                origin = f"{p.scheme}://{p.netloc}"
                if origin not in rules:
                    rules[origin] = False
                    try:
                        rules[origin] = robots(origin)
                    except Exception:
                        pass
                rp = rules[origin]
                if rp is False or (rp and not rp.can_fetch(BOT, url)):
                    status = "robots_unavailable" if rp is False else "robots_disallow"
                    break
                delay = (rp.crawl_delay(BOT) if rp else None) or 1
                if delay > 10:
                    status = "robots_delay"
                    break
                time.sleep(max(0, next_request - time.monotonic()))
                next_request = time.monotonic() + delay
                code, raw, headers = get(url)
                if code in (301, 302, 303, 307, 308) and headers.get("Location"):
                    url = urljoin(url, headers["Location"])
                    continue
                if code != 200:
                    status = f"http_{code}"
                    if code == 429:
                        rules[origin] = False
                elif "html" not in headers.get("Content-Type", "").lower():
                    status = "not_html"
                else:
                    status, body = extract(raw, a["title"])
                break
        except Exception as exc:
            status = type(exc).__name__
        a.update(status=status, text=body, words=len(body.split()))

    return items


def crawl(articles):
    groups = collections.defaultdict(list)
    for article in articles:
        groups[parse_url(article["url"]).hostname].append(article)
    queue = sorted(groups.values(), key=len, reverse=True)
    # Isolate native HTML parsers in separate processes.
    with futures.ProcessPoolExecutor(6) as pool:
        return {a["url"]: a for group in pool.map(host_group, queue) for a in group}
