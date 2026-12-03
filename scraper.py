import difflib
import json
import re
import time
from datetime import date, datetime
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8",
}

MANUAL_RELEASED_URLS = [
    "https://1kuji.com/products/db_fa3",
    "https://1kuji.com/products/myhero46",
]

BLOCKED_IMG_KEYWORDS = [
    "logo", "icon", "sprite", "svg", "avatar", "sns", "share", "banner",
    "header", "footer", "twitter", "x-logo", "x_logo", "line", "instagram",
    "facebook", "youtube", "tiktok", "club", "ichibankuji", "common",
    "btn", "button", "arrow", "noimage", "no_image", "ogp"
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
    t = re.split(r"\s*[|｜]\s*一番くじ倶楽部", t)[0].strip()
    t = re.sub(r"^(店頭販売|オンライン販売)\s*\d{4}年\d{1,2}月\d{1,2}日\([一-日]\).*?(一番くじ)", r"\2", t)
    m = re.search(r"(一番くじ.+)", t)
    result = (m.group(1) if m else t)[:90].strip()
    if "一番くじ倶楽部" in result or "BANDAI SPIRITS" in result:
        return ""
    return result


def normalize_for_match(title: str) -> str:
    s = re.sub(r"一番くじ\s*", "", title)
    s = re.sub(r"[（(].*?[）)]|【.*?】|「|」|『|』|\s+", "", s)
    return s.lower()


def is_same_set(title_a: str, title_b: str) -> bool:
    a = normalize_for_match(title_a)
    b = normalize_for_match(title_b)
    if not a or not b or len(a) < 4 or len(b) < 4:
        return False
    if a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.72


def detect_ip(title_jp: str) -> str:
    lower = title_jp.lower()
    for ip_name, keywords in IP_RULES:
        if any(kw in lower for kw in keywords):
            return ip_name
    return "其他"


def parse_price(text: str) -> int:
    m = re.search(r"(\d{3,4})\s*円", text.replace(",", ""))
    return int(m.group(1)) if m else 750


def parse_release_info(text: str, default_status: str, fallback_ym=None):
    date_m = re.search(r"(202\d)年(\d{1,2})月(\d{1,2})日", text)
    today = date.today()
    if date_m:
        y, m, d = date_m.groups()
        release_date = f"{y}年{int(m):02d}月{int(d):02d}日"
        sort_date = f"{y}-{int(m):02d}-{int(d):02d}"
        year_month = f"{y}-{int(m):02d}"
        parsed_dt = date(int(y), int(m), int(d))
        if any(k in text for k in ["好評発売中", "発売中", "販売中"]):
            status = "released"
        elif parsed_dt > today:
            status = "upcoming"
        else:
            status = "released"
        return release_date, sort_date, year_month, status

    ym = re.search(r"(202\d)年(\d{1,2})月", text)
    if ym:
        y, m = int(ym.group(1)), int(ym.group(2))
    elif fallback_ym:
        y, m = fallback_ym
    else:
        y, m = 0, 0

    if y and m:
        release_date = f"{y}年{m:02d}月"
        sort_date = f"{y}-{m:02d}-01"
        year_month = f"{y}-{m:02d}"
        if any(k in text for k in ["好評発売中", "発売中", "販売中"]):
            status = "released"
        elif (y, m) > (today.year, today.month):
            status = "upcoming"
        elif (y, m) < (today.year, today.month):
            status = "released"
        else:
            status = default_status
        return release_date, sort_date, year_month, status

    today_str = today.strftime("%Y-%m-%d")
    current_ym = today.strftime("%Y-%m")
    if default_status == "released" or any(k in text for k in ["好評発売中", "発売中", "販売中"]):
        return "発売中", today_str, current_ym, "released"

    return "官網公告", today_str, current_ym, default_status


def shift_ym(base_year: int, base_month: int, offset: int):
    total_months = (base_year * 12 + (base_month - 1)) + offset
    return total_months // 12, (total_months % 12) + 1


def build_month_targets():
    """
    優先順序：
    1. 最近已上市月份：當月（12月已開賣）、11月、10月、9月、8月、7月
    2. 往前 6 個月內剩餘月份（例如 6月）
    3. 未來月份（+1 ~ +3 個月）
    """
    today = date.today()
    targets = []
    seen_ym = set()

    # 優先抓取：當月及最近 5 個月（以 2026/12 為例即 12, 11, 10, 9, 8, 7 月）
    priority_offsets = [0, -1, -2, -3, -4, -5]
    for offset in priority_offsets:
        y, m = shift_ym(today.year, today.month, offset)
        if (y, m) not in seen_ym:
            seen_ym.add((y, m))
            targets.append((y, m, "released"))

    # 補齊往前 6 個月（-6）與往後 3 個月（+1 ~ +3）
    remaining_offsets = [-6, 1, 2, 3]
    for offset in remaining_offsets:
        y, m = shift_ym(today.year, today.month, offset)
        if (y, m) not in seen_ym:
            seen_ym.add((y, m))
            default_status = "released" if offset <= 0 else "upcoming"
            targets.append((y, m, default_status))

    return targets


def fetch_1kuji_product_page(product_url: str, fallback_title: str = "", default_status: str = "released", fallback_ym=None):
    r = requests.get(product_url, headers=HEADERS, timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    raw_candidates = []
    if soup.title and soup.title.string:
        raw_candidates.append(soup.title.string)
    for h in soup.select("h1, h2"):
        raw_candidates.append(h.get_text(" ", strip=True))
    if fallback_title:
        raw_candidates.append(fallback_title)

    title_clean = ""
    for cand in raw_candidates:
        cleaned = clean_title(cand)
        if cleaned:
            title_clean = cleaned
            break
    if not title_clean:
        title_clean = product_url.rstrip("/").split("/")[-1]

    page_text = " ".join(soup.get_text(" ", strip=True).split())
    release_date, sort_date, year_month, status = parse_release_info(page_text, default_status, fallback_ym=fallback_ym)
    price_jpy = parse_price(page_text)

    valid_imgs = []
    seen_img = set()

    og_img = soup.select_one("meta[property='og:image']")
    if og_img and og_img.get("content"):
        og_url = urljoin(product_url, og_img["content"].strip())
        if not is_junk_image(og_url):
            valid_imgs.append((og_url, ""))
            seen_img.add(og_url)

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

        full_src = urljoin(product_url, raw_src)
        if is_junk_image(full_src, alt) or full_src in seen_img:
            continue

        lower_full = full_src.lower()
        if not any(k in lower_full for k in ["/products/", "/prize", "/item", "/goods", "/upload", "kuji"]):
            continue

        seen_img.add(full_src)
        valid_imgs.append((full_src, alt))
        if len(valid_imgs) >= 10:
            break

    hero_image = valid_imgs[0][0] if valid_imgs else ""
    prize_imgs = valid_imgs[1:9] if len(valid_imgs) > 1 else []

    ranks = ["A賞", "B賞", "C賞", "Last One"]
    prizes = []
    for idx, (img_url, alt) in enumerate(prize_imgs):
        rank_label = ranks[idx] if idx < len(ranks) else f"{chr(65 + idx)}賞"
        clean_alt = alt if alt and not alt.lower().startswith(("img", "image", "賞品")) else f"{rank_label} 賞品"
        prizes.append({
            "rank": rank_label,
            "short": rank_label,
            "name": clean_alt,
            "image": img_url,
        })

    slug = re.sub(r"[^a-zA-Z0-9_-]", "", product_url.rstrip("/").split("/")[-1].split("?")[0]) or "item"

    return {
        "id": f"1kuji-{slug}",
        "title_jp": title_clean,
        "title_zh": title_clean,
        "description": f"{title_clean}（發售：{release_date}｜{price_jpy}円／抽）",
        "ip": detect_ip(title_clean),
        "status": status,
        "release_date": release_date,
        "sort_date": sort_date,
        "year_month": year_month,
        "price_jpy": price_jpy,
        "stores": "日本全國便利商店 / 書店 / 模型店 / 一番賞官方通路",
        "url": product_url,
        "hero_image": hero_image,
        "prizes": prizes,
    }


def scrape_1kuji_list(list_url: str, default_status: str, seen_urls: set, seen_titles: list, fallback_ym=None, max_items: int = 25):
    items = []
    try:
        res = requests.get(list_url, headers=HEADERS, timeout=15)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if "/products/" not in href:
                continue

            full_url = urljoin("https://1kuji.com", href).split("?")[0].rstrip("/")
            if full_url in seen_urls or full_url.endswith("/products"):
                continue

            seen_urls.add(full_url)
            link_text = " ".join(a.get_text(" ", strip=True).split())

            try:
                item = fetch_1kuji_product_page(
                    full_url,
                    fallback_title=link_text,
                    default_status=default_status,
                    fallback_ym=fallback_ym,
                )
                if any(is_same_set(item["title_jp"], t) for t in seen_titles):
                    continue
                seen_titles.append(item["title_jp"])
                items.append(item)
                time.sleep(0.2)
            except Exception as e:
                print(f"單品抓取略過 ({full_url}): {e}")

            if len(items) >= max_items:
                break
    except Exception as e:
        print(f"列表抓取錯誤 ({list_url}): {e}")
    return items


if __name__ == "__main__":
    seen_urls = set()
    seen_titles = []
    all_items = []
    max_total_items = 200

    for url in MANUAL_RELEASED_URLS:
        clean_u = url.split("?")[0].rstrip("/")
        if clean_u in seen_urls:
            continue
        seen_urls.add(clean_u)
        try:
            item = fetch_1kuji_product_page(clean_u, default_status="released")
            seen_titles.append(item["title_jp"])
            all_items.append(item)
            time.sleep(0.2)
        except Exception as e:
            print(f"指定網址略過 ({clean_u}): {e}")

    for y, m, default_status in build_month_targets():
        if len(all_items) >= max_total_items:
            break
        month_url = f"https://1kuji.com/products?sale_month={m}&sale_year={y}"
        remain = max_total_items - len(all_items)
        fetched = scrape_1kuji_list(
            month_url,
            default_status=default_status,
            seen_urls=seen_urls,
            seen_titles=seen_titles,
            fallback_ym=(y, m),
            max_items=min(25, remain),
        )
        all_items.extend(fetched)
        time.sleep(0.25)

    if all_items:
        with open("kuji_data.json", "w", encoding="utf-8") as f:
            json.dump(all_items, f, ensure_ascii=False, indent=2)
        up_cnt = sum(1 for x in all_items if x.get("status") == "upcoming")
        rel_cnt = sum(1 for x in all_items if x.get("status") == "released")
        print(f"已更新 {len(all_items)} 套資料（即將上市 {up_cnt} / 已上市 {rel_cnt}）")
    else:
        print("本次未抓到新資料，保留既有 kuji_data.json")
