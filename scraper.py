import json
import re
import time
from datetime import datetime, date
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8",
}

ONLINE_RELEASED_URL = "https://on-line.1kuji.com/Form/Product/ProductList.aspx"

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


def fetch_product_detail(product_url: str):
    """進入單套一番賞頁面抓取主圖、簡介與各賞縮圖（鎖區或無資料時安全略過）"""
    hero_image = ""
    description = ""
    prizes = []

    if "on-line.1kuji.com" in product_url:
        return hero_image, description, prizes

    try:
        r = requests.get(product_url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        if "僅限日本地區" in r.text or ("日本国内" in r.text and "アクセス" in r.text and len(r.text) < 3000):
            return hero_image, description, prizes

        soup = BeautifulSoup(r.text, "html.parser")

        og_img = soup.select_one("meta[property='og:image']")
        if og_img and og_img.get("content"):
            hero_image = urljoin(product_url, og_img["content"].strip())

        og_desc = soup.select_one("meta[property='og:description']")
        if og_desc and og_desc.get("content"):
            description = " ".join(og_desc["content"].split())

        img_tags = soup.select("img[src*='uploads'], img[src*='product'], img[src*='prize'], img[src*='lineup']")
        ranks = ["A賞", "B賞", "C賞", "Last One"]
        seen_img = {hero_image} if hero_image else set()
        for img in img_tags:
            src = (img.get("src") or "").strip()
            alt = (img.get("alt") or "").strip()
            if not src or any(k in src.lower() for k in ["logo", "icon", "banner", "header", "footer"]):
                continue
            full_src = urljoin(product_url, src)
            if full_src in seen_img:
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
    except Exception as e:
        print(f"明細抓取略過 ({product_url}): {e}")
    return hero_image, description, prizes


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

            seen_urls.add(full_url)

            card_img = a.select_one("img") or (container.select_one("img") if container else None)
            thumb = ""
            if card_img and card_img.get("src"):
                thumb = urljoin(list_url, card_img["src"].strip())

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
            hero_img, detail_desc, prizes = fetch_product_detail(full_url)
            time.sleep(0.6)

            slug = make_slug(full_url, len(items) + 1)
            source_prefix = "online" if "on-line.1kuji.com" in full_url else "1kuji"
            title_clean = text[:90]
            desc_text = detail_desc[:140] if detail_desc else f"{title_clean}（{release_date}）"

            items.append({
                "id": f"{source_prefix}-{slug}",
                "title_jp": title_clean,
                "title_zh": title_clean,
                "description": desc_text,
                "ip": detect_ip(text),
                "status": final_status,
                "release_date": release_date,
                "sort_date": sort_date,
                "price_jpy": parse_price(text),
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
    upcoming = scrape_1kuji_list("https://1kuji.com/products?sale_status=upcoming", "upcoming", seen, max_items=24)
    released_online = scrape_1kuji_list(ONLINE_RELEASED_URL, "released", seen, max_items=24)
    released_main = scrape_1kuji_list("https://1kuji.com/products?sale_status=on_sale", "released", seen, max_items=24)

    released = released_online + released_main
    if not released:
        extra_released = scrape_1kuji_list("https://1kuji.com/products", "released", seen, max_items=24)
        released = [x for x in extra_released if x.get("status") == "released"]

    combined = upcoming + released
    if combined:
        with open("kuji_data.json", "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)
        up_cnt = sum(1 for x in combined if x.get("status") == "upcoming")
        rel_cnt = sum(1 for x in combined if x.get("status") == "released")
        print(f"已更新 {len(combined)} 套資料（即將上市 {up_cnt} / 已上市 {rel_cnt}）")
