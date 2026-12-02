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

# 手動指定的現正販售主站商品頁（日後找到新的直接往這裡加）
MANUAL_RELEASED_URLS = [
    "https://1kuji.com/products/db_fa3",
    "https://1kuji.com/products/myhero46",
]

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
    ("我的英雄學院", ["僕のヒーローアカデミア", "ヒロアカ"]),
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


def scrape_direct_product_urls(urls: list, default_status: str, seen_urls: set):
    """直接抓取指定的主站商品頁清單"""
    items = []
    for url in urls:
        if not url or url in seen_urls:
            continue
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "html.parser")
            seen_urls.add(url)

            h1 = soup.select_one("h1")
            og_title = soup.select_one("meta[property='og:title']")
            raw_title = (
                (h1.get_text(" ", strip=True) if h1 else "")
                or (og_title.get("content") if og_title else "")
                or url.rstrip("/").split("/")[-1]
            )
            title_clean = clean_title(raw_title)

            page_text = " ".join(soup.get_text(" ", strip=True).split())
            date_m = re.search(r"(202\d)年(\d{1,2})月(\d{1,2})日", page_text)
            if date_m:
                y, m, d = date_m.groups()
                release_date = f"{y}年{int(m):02d}月{int(d):02d}日"
                sort_date = f"{y}-{int(m):02d}-{int(d):02d}"
            else:
                release_date = "発売中"
                sort_date = datetime.now().strftime("%Y-%m-%d")

            hero_img, detail_desc, prizes = extract_detail_from_soup(soup, url)
            price_jpy = parse_price(page_text)
            slug = make_slug(url, len(items) + 1)

            items.append({
                "id": f"1kuji-{slug}",
                "title_jp": title_clean,
                "title_zh": title_clean,
                "description": detail_desc[:160] if detail_desc else f"{title_clean}（發售：{release_date}｜{price_jpy}円／抽）",
                "ip": detect_ip(title_clean),
                "status": default_status,
                "release_date": release_date,
                "sort_date": sort_date,
                "price_jpy": price_jpy,
                "stores": "一番賞 ONLINE / 日本合作通路",
                "url": url,
                "hero_image": hero_img,
                "prizes": prizes,
            })
            time.sleep(0.5)
        except Exception as e:
            print(f"指定網址抓取略過 ({url}): {e}")
    return items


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


def scrape_1kuji_list(list_url: str, default_status: str, seen_urls: set, existing_titles: list, max_items: int = 24):
    items = []
    try:
        res = requests.get(list_url, headers=HEADERS, timeout=20)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not is_product_link(href):
                continue

            full_url = urljoin(list_url, href)
            if full_url in seen_urls:
                continue

            container = a.find_parent(["li", "article", "div"])
            container_text = " ".join(container.get_text(" ", strip=True).split()) if container else ""
            link_text = " ".join(a.get_text(" ", strip=True).split())
            text = link_text if len(link_text) >= 6 else container_text
            if len(text) < 4:
                continue

            title_clean = clean_title(text)
            if any(is_title_match(title_clean, ex_t) for ex_t in existing_titles):
                seen_urls.add(full_url)
                continue

            seen_urls.add(full_url)

            card_img = a.select_one("img") or (container.select_one("img") if container else None)
            thumb = ""
            if card_img:
                raw_thumb = (
                    card_img.get("data-src")
                    or card_img.get("data-lazy-src")
                    or card_img.get("data-original")
                    or card_img.get("src")
                    or ""
                ).strip()
                alt_thumb = " ".join((card_img.get("alt") or "").split())
                if not is_junk_image(raw_thumb, alt_thumb):
                    candidate = urljoin(list_url, raw_thumb)
                    if not is_junk_image(candidate, alt_thumb):
                        thumb = candidate

            date_m = re.search(r"(202\d)年(\d{1,2})月(\d{1,2})日", text)
            if date_m:
                y, m, d = date_m.groups()
                release_date = f"{y}年{int(m):02d}月{int(d):02d}日"
                sort_date = f"{y}-{int(m):02d}-{int(d):02d}"
            else:
                ym = re.search(r"(202\d)年(\d{1,2})月", text)
                if ym:
                    release_date = f"{ym.group(1)}年{int(ym.group(2)):02d}月"
                    sort_date = f"{ym.group(1)}-{int(ym.group(2)):02d}-01"
                elif default_status == "released" or any(k in text for k in ["好評発売中", "発売中", "販売中", "已發售"]):
                    release_date = "発売中"
                    sort_date = datetime.now().strftime("%Y-%m-%d")
                else:
                    release_date = "官網公告"
                    sort_date = datetime.now().strftime("%Y-%m-%d")

            final_status = classify_status(text, sort_date, default_status)
            price_jpy = parse_price(text)
            is_online = "on-line.1kuji.com" in full_url

            hero_img, detail_desc, prizes = fetch_product_detail(full_url, title_clean, thumb)
            time.sleep(0.6)

            slug = make_slug(full_url, len(items) + 1)
            source_prefix = "online" if is_online else "1kuji"
            fallback_desc = f"{title_clean}（發售：{release_date}｜{price_jpy}円／抽）"
            desc_text = detail_desc[:160] if detail_desc else fallback_desc

            existing_titles.append(title_clean)
            items.append({
                "id": f"{source_prefix}-{slug}",
                "title_jp": title_clean,
                "title_zh": title_clean,
                "description": desc_text,
                "ip": detect_ip(text),
                "status": final_status,
                "release_date": release_date,
                "sort_date": sort_date,
                "price_jpy": price_jpy,
                "stores": "一番賞 ONLINE / 日本合作通路",
                "url": full_url,
                "hero_image": hero_img or thumb,
                "prizes": prizes,
            })
            if len(items) >= max_items:
                break
    except Exception as e:
        print(f"列表抓取錯誤 ({list_url}): {e}")
    return items


if __name__ == "__main__":
    seen = set()
    existing_titles = []

    manual_released = scrape_direct_product_urls(MANUAL_RELEASED_URLS, "released", seen)
    existing_titles.extend(x["title_jp"] for x in manual_released)

    upcoming = scrape_1kuji_list("https://1kuji.com/products?sale_status=upcoming", "upcoming", seen, existing_titles, max_items=24)
    released_online = scrape_1kuji_list(ONLINE_RELEASED_URL, "released", seen, existing_titles, max_items=24)
    released_main = scrape_1kuji_list("https://1kuji.com/products?sale_status=on_sale", "released", seen, existing_titles, max_items=24)

    released = manual_released + released_online + released_main
    if not released:
        extra_released = scrape_1kuji_list("https://1kuji.com/products", "released", seen, existing_titles, max_items=24)
        released = [x for x in extra_released if x.get("status") == "released"]

    combined = upcoming + released
    if combined:
        with open("kuji_data.json", "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)
        up_cnt = sum(1 for x in combined if x.get("status") == "upcoming")
        rel_cnt = sum(1 for x in combined if x.get("status") == "released")
        print(f"已更新 {len(combined)} 套資料（即將上市 {up_cnt} / 已上市 {rel_cnt}）")
    else:
        print("本次未抓到新資料，保留既有 kuji_data.json")
