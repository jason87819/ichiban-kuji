import difflib
import json
import re
import time
from datetime import date, datetime
from urllib.parse import quote, urljoin
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8",
}

ONLINE_RELEASED_URL = "https://on-line.1kuji.com/Form/Product/ProductList.aspx"

BLOCKED_IMG_KEYWORDS = [
    "logo", "icon", "sprite", "svg", "avatar", "sns", "share", "banner",
    "header", "footer", "twitter", "x-logo", "x_logo", "line", "instagram",
    "facebook", "youtube", "tiktok", "club", "ichibankuji", "common",
    "btn", "button", "arrow", "noimage", "no_image"
]

IP_RULES = [
    ("寶可夢", ["ポケモン", "pokémon", "pokemon", "ピカチュウ"]),
    ("薩爾達傳說", ["ゼルダの伝説"]),
    ("藥師少女", ["薬屋のひとりごと"]),
    ("學園偶像大師", ["学園アイドルマスター"]),
    ("航海王", ["ワンピース", "one piece"]),
    ("鬼滅之刃", ["鬼滅の刃"]),
    ("七龍珠", ["ドラゴンボール", "dragon ball"]),
    ("女神異聞錄", ["ペルソナ"]),
    ("塔麻可吉", ["たまごっち"]),
]


def is_junk_image(url_or_src: str, alt_text: str = "") -> bool:
    s = (url_or_src or "").lower()
    a = (alt_text or "").lower()
    if not s or s.startswith("data:"):
        return True
    if any(k in s for k in BLOCKED_IMG_KEYWORDS):
        return True
    if any(k in a for k in ["x", "twitter", "line", "instagram", "facebook", "youtube", "倶楽部", "ロゴ"]):
        return True
    return False


def clean_title(raw_text: str) -> str:
    t = " ".join((raw_text or "").split())
    t = re.sub(r"^(店頭販売|オンライン販売)\s*\d{4}年\d{1,2}月\d{1,2}日\([一-日]\).*?(一番くじ)", r"\2", t)
    m = re.search(r"(一番くじ.+)", t)
    return (m.group(1) if m else t)[:90].strip()


def normalize_for_match(title: str) -> str:
    s = re.sub(r"一番くじ\s*", "", title)
    s = re.sub(r"[（(].*?[）)]|【.*?】|「|」|『|』|\s+", "", s)
    return s.lower()


def is_title_match(source_title: str, candidate_title: str) -> bool:
    a = normalize_for_match(source_title)
    b = normalize_for_match(candidate_title)
    if not a or not b or len(a) < 4 or len(b) < 4:
        return False
    if a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.65


def detect_ip(title_jp: str) -> str:
    lower = title_jp.lower()
    for ip_name, keywords in IP_RULES:
        if any(kw in lower for kw in keywords):
            return ip_name
    return "其他"


def parse_price(text: str) -> int:
    m = re.search(r"(\d{3,4})\s*円", text.replace(",", ""))
    return int(m.group(1)) if m else 750


def classify_status(text: str, sort_date: str, fallback_status: str) -> str:
    parsed_dt = None
    try:
        parsed_dt = date.fromisoformat(sort_date)
    except ValueError:
        parsed_dt = None

    today = date.today()

    if fallback_status == "released":
        if parsed_dt and parsed_dt > today and not any(k in text for k in ["好評発売中", "発売中", "販売中", "已發售", "已上市"]):
            return "upcoming"
        return "released"

    if parsed_dt and parsed_dt > today:
        return "upcoming"

    if any(k in text for k in ["好評発売中", "発売中", "販売中", "已發售", "已上市"]):
        return "released"

    if parsed_dt and parsed_dt <= today:
        return "released"

    return fallback_status


def extract_detail_from_soup(soup: BeautifulSoup, page_url: str, fallback_hero: str = ""):
    hero_image = fallback_hero if not is_junk_image(fallback_hero) else ""
    description = ""
    prizes = []

    og_img = soup.select_one("meta[property='og:image']")
    if og_img and og_img.get("content"):
        candidate_hero = urljoin(page_url, og_img["content"].strip())
        if not is_junk_image(candidate_hero):
            hero_image = candidate_hero

    for sel in ["meta[property='og:description']", "meta[name='description']"]:
        tag = soup.select_one(sel)
        if tag and tag.get("content"):
            txt = " ".join(tag["content"].split())
            if len(txt) >= 12 and "一番くじ倶楽部" not in txt:
                description = txt
                break

    ranks = ["A賞", "B賞", "C賞", "Last One"]
    seen_img = {hero_image} if hero_image else set()

    for img in soup.select("img"):
        raw_src = (
            img.get("data-src")
            or img.get("data-lazy-src")
            or img.get("data-original")
            or img.get("src")
            or ""
        ).strip()
        alt = " ".join((img.get("alt") or "").split())
        if is_junk_image(raw_src, alt):
            continue

        full_src = urljoin(page_url, raw_src)
        if is_junk_image(full_src, alt) or full_src in seen_img:
            continue

        lower_full = full_src.lower()
        if not any(k in lower_full for k in ["/products/", "/prize", "/item", "/goods", "/upload", "kuji"]):
            continue

        seen_img.add(full_src)
        idx = len(prizes)
        rank_label = ranks[idx] if idx < len(ranks) else f"{chr(65 + idx)}賞"
        clean_alt = alt if alt and not alt.lower().startswith(("img", "image", "賞品")) else f"{rank_label} 賞品"

        prizes.append({
            "rank": rank_label,
            "short": rank_label,
            "name": clean_alt,
            "image": full_src,
        })
        if len(prizes) >= 8:
            break

    return hero_image, description, prizes


def supplement_from_main_site(title_jp: str, fallback_hero: str):
    """從非鎖區的 1kuji.com 主站搜尋並嚴格比對品名，吻合才補齊主圖/簡介/賞項"""
    query_text = re.sub(r"一番くじ\s*", "", title_jp)
    query_text = re.sub(r"[（(].*?[）)]|【.*?】|「|」|『|』", " ", query_text).strip()
    if len(query_text) < 3:
        return fallback_hero, "", []

    search_url = f"https://1kuji.com/products?keyword={quote(query_text)}"
    try:
        r = requests.get(search_url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if "/products/" not in href:
                continue

            container = a.find_parent(["li", "article", "div"])
            link_text = " ".join(a.get_text(" ", strip=True).split())
            container_text = " ".join(container.get_text(" ", strip=True).split()) if container else ""
            candidate_title = clean_title(link_text if len(link_text) >= 6 else container_text)

            if not is_title_match(title_jp, candidate_title):
                continue

            detail_url = urljoin(search_url, href)
            dr = requests.get(detail_url, headers=HEADERS, timeout=15)
            dr.raise_for_status()
            dsoup = BeautifulSoup(dr.text, "html.parser")
            return extract_detail_from_soup(dsoup, detail_url, fallback_hero=fallback_hero)
    except Exception as e:
        print(f"主站補齊略過 ({title_jp}): {e}")

    return fallback_hero, "", []


def fetch_product_detail(product_url: str, title_jp: str, fallback_hero: str):
    hero_image = fallback_hero if not is_junk_image(fallback_hero) else ""
    description = ""
    prizes = []

    if "on-line.1kuji.com" in product_url:
        return supplement_from_main_site(title_jp, hero_image)

    try:
        r = requests.get(product_url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        if "僅限日本地區" in r.text or ("日本国内" in r.text and "アクセス" in r.text and len(r.text) < 3000):
            return supplement_from_main_site(title_jp, hero_image)

        soup = BeautifulSoup(r.text, "html.parser")
        hero_img, desc, prizes = extract_detail_from_soup(soup, product_url, fallback_hero=hero_image)
        if not hero_img and not desc and not prizes:
            return supplement_from_main_site(title_jp, hero_image)
        return hero_img, desc, prizes
    except Exception as e:
        print(f"明細抓取略過 ({product_url}): {e}")
        return supplement_from_main_site(title_jp, hero_image)


def is_product_link(href: str) -> bool:
    h = href.lower()
    if not h or h.startswith(("javascript:", "mailto:", "#")):
        return False
    return any(key in h for key in ["/products/", "productdetail", "pid="])


def make_slug(full_url: str, fallback_idx: int) -> str:
    m_pid = re.search(r"[?&]pid=([^&#]+)", full_url, re.IGNORECASE)
    if m_pid:
        return re.sub(r"[^a-zA-Z0-9_-]", "", m_pid.group(1)) or f"item-{fallback_idx}"
    tail = full_url.rstrip("/").split("/")[-1].split("?")[0]
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", tail)
    return cleaned or f"item-{fallback_idx}"


def scrape_1kuji_list(list_url: str, default_status: str, seen_urls: set, max_items: int = 24):
    items = []
    try:
        res = requests.get(list_url, headers=HEADERS, timeout=20)
        res.raise_for_status()
        soup
