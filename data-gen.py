import os
import time
import requests
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from datetime import datetime
from pathlib import Path

# ────────────────────────────────────────────────
#   Fancy colorful logging (no external libs needed)
# ────────────────────────────────────────────────
class Log:
    """Ultra-satisfying colorful logger"""
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"

    @staticmethod
    def header(msg):
        print(f"\n{Log.BOLD}{Log.CYAN}═══════ {msg.upper()} ═══════{Log.RESET}")

    @staticmethod
    def success(msg):
        print(f"{Log.GREEN}✓ {msg}{Log.RESET}")

    @staticmethod
    def info(msg):
        print(f"{Log.BLUE}ℹ  {msg}{Log.RESET}")

    @staticmethod
    def warn(msg):
        print(f"{Log.YELLOW}⚠  {msg}{Log.RESET}")

    @staticmethod
    def error(msg):
        print(f"{Log.RED}✗ {msg}{Log.RESET}")

    @staticmethod
    def link(msg, url):
        print(f"{Log.MAGENTA}→ {msg}: {Log.CYAN}{url}{Log.RESET}")

    @staticmethod
    def stat(key, value):
        print(f"  {Log.DIM}{key:<18}{Log.RESET}{Log.WHITE}{value}{Log.RESET}")

    @staticmethod
    def progress(current, total, bar_length=40):
        percent = current / total if total > 0 else 0
        filled = int(bar_length * percent)
        bar = f"{Log.GREEN}{'█' * filled}{Log.DIM}{'░' * (bar_length - filled)}{Log.RESET}"
        print(f"\r  {Log.CYAN}[{bar}] {current}/{total}  {percent:>5.1f}%{Log.RESET}", end="")


def human_size(size_bytes):
    """Convert bytes to human readable format"""
    for unit in ["B", "KiB", "MiB", "GiB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TiB"


def extract_clean_text(url):
    """Extract meaningful text content from page"""
    try:
        resp = requests.get(url, timeout=12)
        resp.raise_for_status()
    except Exception as e:
        Log.error(f"Failed to fetch {url} → {e}")
        return None, 0

    soup = BeautifulSoup(resp.text, "html.parser")

    # Remove noise
    for tag in soup(["script", "style", "noscript", "iframe", "footer", "header", "nav"]):
        tag.decompose()

    # Try to find main content areas (common gov.uk patterns)
    main = soup.select_one("main#content") or soup.select_one("article") or soup.body
    text = (main.get_text(separator="\n", strip=True) if main else
            soup.get_text(separator="\n", strip=True))

    size = len(text.encode("utf-8"))
    return text, size


def discover_links(base_url, html):
    """Find internal links only"""
    soup = BeautifulSoup(html, "html.parser")
    domain = urlparse(base_url).netloc
    found = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue

        full = urljoin(base_url, href)
        parsed = urlparse(full)

        # Stay on same domain, no fragments, no query params that look like files
        if (parsed.netloc == domain and
            not parsed.fragment and
            not parsed.path.lower().endswith((".pdf", ".jpg", ".png", ".docx"))):
            found.add(full)

    return found


def scrape_cool(start_url, folder="gov-uk-universal-credit", max_depth=3, max_pages=400):
    start_time = time.time()
    visited = set()
    to_visit = [(start_url, 0)]          # (url, depth)
    saved_count = 0
    total_size = 0
    failed = 0

    os.makedirs(folder, exist_ok=True)
    Log.header("UNIVERSAL CREDIT SCRAPER v2.0  🔥")
    Log.link("Starting at", start_url)
    Log.stat("Output folder", folder)
    Log.stat("Max depth", max_depth)
    Log.stat("Page limit", max_pages)
    print()

    processed = 0

    while to_visit and processed < max_pages:
        url, depth = to_visit.pop(0)  # BFS

        if url in visited:
            continue
        visited.add(url)

        processed += 1
        Log.progress(processed, max_pages)

        Log.info(f"[{depth:>2}] {url}")

        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
        except Exception as e:
            Log.error(f"Request failed → {e}")
            failed += 1
            continue

        content, content_size = extract_clean_text(url)
        if not content:
            failed += 1
            continue

        # Filename from path
        path = urlparse(url).path.strip("/").replace("/", "--").replace(" ", "-")
        if not path:
            path = "index"
        filename = f"{path}.md"
        filepath = Path(folder) / filename

        # Save
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(f"# {url}\n\n")
            f.write(f"**Crawled:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"**Depth:** {depth}\n\n")
            f.write("---\n\n")
            f.write(content)

        file_size = filepath.stat().st_size
        total_size += file_size

        Log.success(f"SAVED → {filename}")
        Log.stat("Content size", human_size(content_size))
        Log.stat("Disk size   ", human_size(file_size))

        # Discover children if not too deep
        if depth < max_depth:
            new_links = discover_links(url, resp.text)
            new_links = [lnk for lnk in new_links if lnk not in visited]
            to_visit.extend((lnk, depth + 1) for lnk in new_links)

            if new_links:
                Log.info(f"Found {len(new_links)} new internal links")

        print()  # spacing

    # ──────────────── SUMMARY ────────────────
    duration = time.time() - start_time
    Log.header("SCRAPE COMPLETE  🚀")
    Log.stat("Pages saved", saved_count)
    Log.stat("Failed fetches", failed)
    Log.stat("Total size", human_size(total_size))
    Log.stat("Time taken", f"{duration:.1f} seconds")
    Log.stat("Average speed", f"{saved_count / duration:.1f} pages/sec" if duration > 0 else "—")
    Log.link("Output folder", f"file://{os.path.abspath(folder)}")
    print()


if __name__ == "__main__":
    scrape_cool(
        start_url="https://www.gov.uk/universal-credit",
        folder="universal-credit-scrape-2026",
        max_depth=10,
        max_pages=350          # safety limit — gov.uk has thousands of pages
    )