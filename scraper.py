"""Scraper Detik.com untuk dataset klasifikasi berita.

Output: dataset_detik.csv dengan kolom judul, teks, kategori, url, tanggal.

Mode transparan: setiap langkah (fetch indeks, ekstrak link, fetch artikel,
ekstrak field) dicetak ke stdout supaya alur scraping mudah diaudit.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup

RUBRIK = {
    "news":     "https://news.detik.com/indeks",
    "finance":  "https://finance.detik.com/indeks",
    "inet":     "https://inet.detik.com/indeks",
    "sport":    "https://sport.detik.com/indeks",
    "health":   "https://health.detik.com/indeks",
    "otomotif": "https://oto.detik.com/indeks",
}

SUBDOMAIN_TO_LABEL = {
    "news": "news", "finance": "finance", "inet": "inet",
    "sport": "sport", "health": "health", "oto": "otomotif",
}

# Selector listing artikel per rubrik. inet pakai class tailwind yang berbeda.
LISTING_TITLE_CLASS = {
    "default": "media__title",
    "inet": re.compile(r"group-hover:text-purple-light-1"),
}

# Selector judul & tanggal pada halaman detail per rubrik.
DETAIL_TITLE_CLASS = {
    "default": "detail__title",
    "inet": re.compile(r"text-2xl.*font-semibold"),
}
DETAIL_DATE_CLASS = {
    "default": "detail__date",
    "inet": re.compile(r"text-black-light3.*text-xs"),
}
# Body selector — semua rubrik (termasuk inet "detail__body-text mt-4 itp_bodycontent")
# masih mengandung token "detail__body-text", jadi cukup satu selector.
DETAIL_BODY_CLASS = re.compile(r"\bdetail__body-text\b")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

TARGET_PER_RUBRIK = 5
SLEEP_ARTICLE = 1.0
SLEEP_PAGE = 2.0
MAX_PAGES = 60
AD_KEYWORDS = ("ADVERTISEMENT", "SCROLL TO CONTINUE", "Baca juga", "Baca Juga")
FAIL_LOG = "scrape_failed.log"


def log(msg: str) -> None:
    """Cetak log step-by-step ke stdout untuk transparansi."""
    print(msg, flush=True)


def fetch(url: str, retries: int = 2) -> str | None:
    for attempt in range(retries + 1):
        try:
            log(f"    HTTP GET  {url}  (try {attempt + 1}/{retries + 1})")
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            log(f"    HTTP OK   status={r.status_code} bytes={len(r.text)}")
            return r.text
        except requests.RequestException as e:
            log(f"    HTTP FAIL {e}")
            if attempt == retries:
                log_fail(url, f"fetch: {e}")
                return None
            time.sleep(2)
    return None


def log_fail(url: str, reason: str) -> None:
    with open(FAIL_LOG, "a", encoding="utf-8") as f:
        f.write(f"{url}\t{reason}\n")


def category_from_url(url: str) -> str | None:
    host = urlparse(url).hostname or ""
    sub = host.split(".")[0]
    return SUBDOMAIN_TO_LABEL.get(sub)


def get_article_links(label: str, indeks_url: str, page: int) -> list[str]:
    url = f"{indeks_url}?page={page}"
    log(f"  > Ambil listing rubrik='{label}' page={page}")
    html = fetch(url)
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")

    title_class = LISTING_TITLE_CLASS.get(label, LISTING_TITLE_CLASS["default"])
    title_elements = soup.find_all(class_=title_class)
    log(f"    Ditemukan {len(title_elements)} elemen judul di listing "
        f"(selector={title_class!r})")

    links: list[str] = []
    for title_el in title_elements:
        a = title_el if title_el.name == "a" else title_el.find_parent("a") or title_el.find("a")
        if a and a.get("href"):
            href = a["href"].split("?")[0]
            if href.startswith("http"):
                links.append(href)

    seen: set[str] = set()
    unique = [u for u in links if not (u in seen or seen.add(u))]
    log(f"    Link unik diekstrak: {len(unique)}")
    return unique


def _find_first(soup: BeautifulSoup, selector):
    return soup.find(class_=selector)


def parse_article(url: str, label: str, idx: int, total_target: int) -> dict | None:
    log(f"  > [{label} {idx}/{total_target}] Parse artikel: {url}")
    html = fetch(url)
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")

    title_sel = DETAIL_TITLE_CLASS.get(label, DETAIL_TITLE_CLASS["default"])
    date_sel = DETAIL_DATE_CLASS.get(label, DETAIL_DATE_CLASS["default"])

    title_el = _find_first(soup, title_sel)
    date_el = _find_first(soup, date_sel)
    body_el = _find_first(soup, DETAIL_BODY_CLASS)

    log(f"    judul-found={bool(title_el)}  tanggal-found={bool(date_el)}  body-found={bool(body_el)}")
    if not (title_el and date_el and body_el):
        log_fail(url, "missing detail elements")
        return None

    paragraphs: list[str] = []
    skipped_ads = 0
    for node in body_el.find_all(["p", "strong"]):
        text = node.get_text(" ", strip=True)
        if not text:
            continue
        if any(kw in text for kw in AD_KEYWORDS):
            skipped_ads += 1
            continue
        paragraphs.append(text)
        if len(paragraphs) >= 3:
            break
    log(f"    paragraf diambil={len(paragraphs)}  iklan/baca-juga di-skip={skipped_ads}")

    if not paragraphs:
        log_fail(url, "empty body")
        return None

    final_label = category_from_url(url) or label
    judul = title_el.get_text(" ", strip=True)
    log(f"    OK  kategori={final_label}  judul={judul[:80]!r}")

    return {
        "judul":    judul,
        "teks":     "\n".join(paragraphs),
        "kategori": final_label,
        "url":      url,
        "tanggal":  date_el.get_text(" ", strip=True),
    }


def scrape_rubrik(label: str, indeks_url: str, target: int) -> list[dict]:
    collected: list[dict] = []
    seen_urls: set[str] = set()
    page = 1
    while len(collected) < target and page <= MAX_PAGES:
        links = get_article_links(label, indeks_url, page)
        new_links = [u for u in links if u not in seen_urls]
        log(f"    Link baru (belum dikunjungi): {len(new_links)}")
        if not new_links:
            log(f"  [{label}] page={page} no new links, stop")
            break
        for url in new_links:
            seen_urls.add(url)
            url_cat = category_from_url(url)
            if url_cat != label:
                log(f"    Skip (kategori URL='{url_cat}' != '{label}'): {url}")
                continue
            row = parse_article(url, label, len(collected) + 1, target)
            if row:
                collected.append(row)
            time.sleep(SLEEP_ARTICLE)
            if len(collected) >= target:
                break
        log(f"  [{label}] page={page} collected={len(collected)}/{target}")
        page += 1
        time.sleep(SLEEP_PAGE)
    return collected


def main() -> None:
    open(FAIL_LOG, "w", encoding="utf-8").close()
    all_rows: list[dict] = []
    for label, indeks_url in RUBRIK.items():
        log(f"\n=== Scraping rubrik: {label}  (target={TARGET_PER_RUBRIK}) ===")
        rows = scrape_rubrik(label, indeks_url, TARGET_PER_RUBRIK)
        all_rows.extend(rows)
        log(f"=== Done {label}: {len(rows)} artikel ===")

    df = pd.DataFrame(all_rows, columns=["judul", "teks", "kategori", "url", "tanggal"])
    df.drop_duplicates(subset=["url"], inplace=True)
    df.to_csv("dataset_detik_revisi.csv", index=False, encoding="utf-8-sig")
    log(f"\nTotal: {len(df)} artikel disimpan ke dataset_detik.csv")
    log(str(df["kategori"].value_counts()))


if __name__ == "__main__":
    main()
