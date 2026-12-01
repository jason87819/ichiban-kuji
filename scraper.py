import json
import re
import time
from datetime import datetime, date
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8",
}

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
    if parsed_dt and parsed_dt > today:
        return "upcoming"

    if any(k in text for k in ["好評発売中", "発売中", "已發售", "已上市"]):
        return "released"

    if parsed_dt and parsed_dt <= today:
        return "released"

    return fallback_status


def fetch_product_detail(product_url: str):
    """進入單套一番賞頁面抓取主圖、簡介與各賞縮圖"""
    hero_image = ""
    description = ""
    prizes = []
    try:
        r = requests.get(product_url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        og_img = soup.select_one("meta[property='og:image']")
        if og_img and og_img.get("content"):
            hero_image = og_img["content"]

        og_desc = soup.select_one("meta[property='og:description']")
        if og_desc and og_desc.get("content"):
            description = " ".join(og_desc["content"].split())

        img_tags = soup.select("img[src*='uploads'], img[src*='product']")
        ranks = ["A賞", "B賞", "C賞", "Last One"]
        idx = 0
        for img in img_tags:
            src = img.get("src", "")
            alt = img.get("alt", "").strip()
            if not src or src == hero_image or "logo" in src.lower():
                continue
            full_src = src if src.startswith("http") else f"https://1kuji.com{src}"
            rank_label = ranks[idx] if idx < len(ranks) else f"{chr(65 + idx)}賞"
            clean_alt = alt if alt and not alt.lower().startswith(("img", "image")) else f"{rank_label} 賞品"
            prizes.append({
                "rank": rank_label,
                "short": rank_label,
                "name": clean_alt,
                "image": full_src,
            })
            idx += 1
            if len(prizes) >= 8:
                break
    except Exception as e:
        print(f"明細抓取略過 ({product_url}): {e}")
    return hero_image, description, prizes


def scrape_1kuji_list(list_url: str, default_status: str, seen_urls: set):
    items = []
    try:
        res = requests.get(list_url, headers=HEADERS, timeout=20)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        for a in soup.select("a[href*='/products/']"):
            href = a.get("href", "")
            full_url = href if href.startswith("http") else f"https://1kuji.com{href}"
            if full_url in seen_urls or "/products/" not in full_url:
                continue

            parent_text = " ".join(a.parent.get_text(" ", strip=True).split()) if a.parent else ""
            link_text = " ".join(a.get_text(" ", strip=True).split())
            text = parent_text if len(parent_text) > len(link_text) else link_text
            if len(text) < 5:
                continue

            seen_urls.add(full_url)

            card_img = a.select_one("img")
            thumb = ""
            if card_img and card_img.get("src"):
                s = card_img["src"]
                thumb = s if s.startswith("http") else f"https://1kuji.com{s}"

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
                elif any(k in text for k in ["好評発売中", "発売中", "已發售"]):
                    release_date = "発売中"
                    sort_date = datetime.now().strftime("%Y-%m-%d")
                else:
                    release_date = "官網公告"
                    sort_date = datetime.now().strftime("%Y-%m-%d")

            final_status = classify_status(text, sort_date, default_status)
            hero_img, detail_desc, prizes = fetch_product_detail(full_url)
            time.sleep(0.8)

            slug = full_url.rstrip("/").split("/")[-1]
            title_clean = text[:90]
            desc_text = detail_desc[:140] if detail_desc else f"{title_clean}（{release_date}）"

            items.append({
                "id": f"1kuji-{slug}",
                "title_jp": title_clean,
                "title_zh": title_clean,
                "description": desc_text,
                "ip": detect_ip(text),
                "status": final_status,
                "release_date": release_date,
                "sort_date": sort_date,
                "price_jpy": parse_price(text),
                "stores": "日本便利商店、書店、一番賞官方店",
                "url": full_url,
                "hero_image": hero_img or thumb,
                "prizes": prizes,
            })
            if len(items) >= 24:
                break
    except Exception as e:
        print(f"列表抓取錯誤 ({list_url}): {e}")
    return items


if __name__ == "__main__":
    seen = set()
    upcoming = scrape_1kuji_list("https://1kuji.com/products?sale_status=upcoming", "upcoming", seen)
    released = scrape_1kuji_list("https://1kuji.com/products?sale_status=on_sale", "released", seen)

    if not released:
        extra_released = scrape_1kuji_list("https://1kuji.com/products", "released", seen)
        released = [x for x in extra_released if x.get("status") == "released"]

    combined = upcoming + released
    if combined:
        with open("kuji_data.json", "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)
        up_cnt = sum(1 for x in combined if x.get("status") == "upcoming")
        rel_cnt = sum(1 for x in combined if x.get("status") == "released")
        print(f"已更新 {len(combined)} 套資料（即將上市 {up_cnt} / 已上市 {rel_cnt}）")
