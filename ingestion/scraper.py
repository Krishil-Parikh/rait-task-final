"""
╔══════════════════════════════════════════════════════════════╗
║          GOV.UK WEB SCRAPER                                  ║
║          Scrapes UK government website for benefit info       ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import time
import requests
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from datetime import datetime
from pathlib import Path

from utils.styles import AlchemyStyles


def human_size(size_bytes):
    """Convert bytes to human readable format."""
    for unit in ["B", "KiB", "MiB", "GiB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TiB"


def extract_clean_text(url):
    """Extract meaningful text content from page."""
    try:
        resp = requests.get(url, timeout=12)
        resp.raise_for_status()
    except Exception as e:
        AlchemyStyles.error(f"Failed to fetch {url} → {e}")
        return None, 0

    soup = BeautifulSoup(resp.text, "html.parser")

    for tag in soup(["script", "style", "noscript", "iframe", "footer", "header", "nav"]):
        tag.decompose()

    main = soup.select_one("main#content") or soup.select_one("article") or soup.body
    text = (main.get_text(separator="\n", strip=True) if main else
            soup.get_text(separator="\n", strip=True))

    size = len(text.encode("utf-8"))
    return text, size


def discover_links(base_url, html):
    """Find internal links only."""
    soup = BeautifulSoup(html, "html.parser")
    domain = urlparse(base_url).netloc
    found = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue

        full = urljoin(base_url, href)
        parsed = urlparse(full)

        if (parsed.netloc == domain and
            not parsed.fragment and
            not parsed.path.lower().endswith((".pdf", ".jpg", ".png", ".docx"))):
            found.add(full)

    return found


def scrape(start_url, folder="gov-uk-universal-credit", max_depth=3, max_pages=400):
    start_time = time.time()
    visited = set()
    to_visit = [(start_url, 0)]
    saved_count = 0
    total_size = 0
    failed = 0

    os.makedirs(folder, exist_ok=True)
    AlchemyStyles.header("GOV.UK SCRAPER v2.0")
    AlchemyStyles.info(f"Starting at: {start_url}")
    AlchemyStyles.info(f"Output folder: {folder}")
    AlchemyStyles.info(f"Max depth: {max_depth} | Page limit: {max_pages}")
    print()

    processed = 0

    while to_visit and processed < max_pages:
        url, depth = to_visit.pop(0)

        if url in visited:
            continue
        visited.add(url)

        processed += 1
        AlchemyStyles.progress_bar(processed, max_pages)

        AlchemyStyles.info(f"[{depth:>2}] {url}")

        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
        except Exception as e:
            AlchemyStyles.error(f"Request failed → {e}")
            failed += 1
            continue

        content, content_size = extract_clean_text(url)
        if not content:
            failed += 1
            continue

        path = urlparse(url).path.strip("/").replace("/", "--").replace(" ", "-")
        if not path:
            path = "index"
        filename = f"{path}.md"
        filepath = Path(folder) / filename

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(f"# {url}\n\n")
            f.write(f"**Crawled:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"**Depth:** {depth}\n\n")
            f.write("---\n\n")
            f.write(content)

        file_size = filepath.stat().st_size
        total_size += file_size
        saved_count += 1

        AlchemyStyles.success(f"SAVED → {filename} ({human_size(content_size)})")

        if depth < max_depth:
            new_links = discover_links(url, resp.text)
            new_links = [lnk for lnk in new_links if lnk not in visited]
            to_visit.extend((lnk, depth + 1) for lnk in new_links)

            if new_links:
                AlchemyStyles.info(f"Found {len(new_links)} new internal links")

        print()

    duration = time.time() - start_time
    AlchemyStyles.header("SCRAPE COMPLETE")
    AlchemyStyles.info(f"Pages saved: {saved_count}")
    AlchemyStyles.info(f"Failed fetches: {failed}")
    AlchemyStyles.info(f"Total size: {human_size(total_size)}")
    AlchemyStyles.info(f"Time taken: {duration:.1f} seconds")
    AlchemyStyles.info(f"Output folder: {os.path.abspath(folder)}")
    print()


if __name__ == "__main__":
    scrape(
        start_url="https://www.gov.uk/universal-credit",
        folder="universal-credit-scrape-2026",
        max_depth=10,
        max_pages=350,
    )
