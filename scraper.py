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
        print(f"
