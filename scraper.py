import json
import re
import time
from datetime import datetime
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8"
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

def fetch_product_detail(product_url: str):
    """進入單套一番賞頁面抓取主圖與各賞縮圖"""
    hero_image = ""
    prizes = []
    try:
        r = requests.get(product_url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        og_img = soup.select_one("meta[property='og:image']")
        if og_img and og_img.get("content"):
            hero_image = og_img["content"]

        # 嘗試抓取頁面上各賞圖片與名稱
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
            prizes.append({
                "rank": rank_label,
                "short": rank_label,
                "name": alt if alt else f"{rank_label} 賞品",
                "image": full_src
            })
            idx += 1
            if len(prizes) >= 8:
                break
    except Exception as e:
        print(f"明細抓取略過 ({product_url}): {e}")
    return hero_image, prizes

def scrape_1kuji_list(list_url: str, status: str):
    items = []
    try:
        res = requests.get(list_url, headers=HEADERS, timeout=20)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        seen = set()
        for a in soup.select("a[href*='/products/']"):
            href = a.get("href", "")
            full_url = href if href.startswith("http") else f"https://1kuji.com{href}"
            if full_url in seen or "/products/" not in full_url:
                continue
            seen.add(full_url)

            text = " ".join(a.get_text(" ", strip=True).split())
            if len(text) < 5:
                continue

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
                release_date = f"{ym.group(1)}年{int(ym.group(2)):02d}月" if ym else "官網公告"
                sort_date = f"{ym.group(1)}-{int(ym.group(2)):02d}-01" if ym else datetime.now().strftime("%Y-%m-%d")

            hero_img, prizes = fetch_product_detail(full_url)
            time.sleep(0.8)

            slug = full_url.rstrip("/").split("/")[-1]
            items.append({
                "id": f"1kuji-{slug}",
                "title_jp": text[:90],
                "title_zh": text[:90],
                "ip": detect_ip(text),
                "status": status,
                "release_date": release_date,
                "sort_date": sort_date,
                "price_jpy": parse_price(text),
                "stores": "日本便利商店、書店、一番賞官方店",
                "url": full_url,
                "hero_image": hero_img or thumb,
                "prizes": prizes
            })
            if len(items) >= 24:
                break
    except Exception as e:
        print(f"列表抓取錯誤 ({list_url}): {e}")
    return items

if __name__ == "__main__":
    upcoming = scrape_1kuji_list("https://1kuji.com/products?sale_status=upcoming", "upcoming")
    released = scrape_1kuji_list("https://1kuji.com/products?sale_status=on_sale", "released")
    combined = upcoming + released
    if combined:
        with open("kuji_data.json", "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)
        print(f"已更新 {len(combined)} 套含圖片的一番賞資料")
