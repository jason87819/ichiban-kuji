import difflib
import json
import re
import time
from datetime import date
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

RANK_PATTERN = re.compile(
    r"(?:ラストワン賞|ラストワン|LAST\s*ONE|最後賞|([A-Za-z])\s*賞)",
    re.IGNORECASE,
)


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


def extract_img_src(img_tag, base_url: str) -> str:
    raw_src = (
        img_tag.get("data-src")
        or img_tag.get("data-lazy-src")
        or img_tag.get("data-original")
        or img_tag.get("src")
        or ""
    ).strip()
    if not raw_src:
        return ""
    return urljoin(base_url, raw_src)


def normalize_rank_label(text: str) -> str:
    t = " ".join((text or "").split()).strip()
    if not t:
        return ""
    if re.search(r"ラストワン|LAST\s*ONE|最後賞", t, re.IGNORECASE):
        return "Last One"
    m = re.search(r"(?:^|[\s【\[(（・\-])([A-Za-z])\s*賞?(?:$|[\s】\])）・\-:：])", t)
    if m:
        return f"{m.group(1).upper()}賞"
    return ""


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
    today = date.today()
    targets = []
    seen_ym = set()

    priority_offsets = [0, -1, -2, -3, -4, -5]
    for offset in priority_offsets:
        y, m = shift_ym(today.year, today.month, offset)
        if (y, m) not in seen_ym:
            seen_ym.add((y, m))
            targets.append((y, m, "released"))

    remaining_offsets = [-6, 1, 2, 3]
    for offset in remaining_offsets:
        y, m = shift_ym(today.year, today.month, offset)
        if (y, m) not in seen_ym:
            seen_ym.add((y, m))
            default_status = "released" if offset <= 0 else "upcoming"
            targets.append((y, m, default_status))

    return targets


def extract_prizes_from_soup(soup: BeautifulSoup, product_url: str, hero_image: str):
    """
    優先從包含賞級（A賞、B賞、Last One 等）的區塊或標籤提取對應圖片，
    避免把無賞級的雜圖硬套成 A/B/C 賞。
    """
    prizes = []
    seen_ranks = set()
    seen_imgs = {hero_image} if hero_image else set()

    # 1. 尋找賞項相關卡片/區塊（class/id 含 prize / lineup / reward，或包含賞級文字的容器）
    candidate_blocks = []
    for el in soup.select("[class*='prize'], [class*='lineup'], [id*='prize'], [id*='lineup'], section, li, article, div"):
        imgs = el.find_all("img")
        if not imgs or len(imgs) > 6:
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if len(txt) > 220:
            continue
        if RANK_PATTERN.search(txt) or any(RANK_PATTERN.search((im.get("alt") or "")) for im in imgs):
            candidate_blocks.append(el)

    # 由最內層區塊優先處理
    candidate_blocks.sort(key=lambda el: len(el.find_all("img")))

    for blk in candidate_blocks:
        blk_text = " ".join(blk.get_text(" ", strip=True).split())
        blk_rank = normalize_rank_label(blk_text)

        for img in blk.find_all("img"):
            alt = " ".join((img.get("alt") or "").split())
            full_src = extract_img_src(img, product_url)
            if not full_src or full_src in seen_imgs or is_junk_image(full_src, alt):
                continue

            rank_label = normalize_rank_label(alt) or blk_rank
            if not rank_label or rank_label in seen_ranks:
                continue

            seen_ranks.add(rank_label)
            seen_imgs.add(full_src)
            clean_name = alt if alt and not alt.lower().startswith(("img", "image", "賞品")) else (blk_text[:45] or f"{rank_label} 賞品")
            prizes.append({
                "rank": rank_label,
                "short": rank_label,
                "name": clean_name,
                "image": full_src,
            })

    # 2. 若結構較扁平，退一步從全頁 img 的 alt 或父層文字找明確賞級
    if not prizes:
        for img in soup.select("img"):
            alt = " ".join((img.get("alt") or "").split())
            full_src = extract_img_src(img, product_url)
            if not full_src or full_src in seen_imgs or is_junk_image(full_src, alt):
                continue

            parent_txt = ""
            if img.parent:
                parent_txt = " ".join(img.parent.get_text(" ", strip=True).split())[:80]

            rank_label = normalize_rank_label(alt) or normalize_rank_label(parent_txt)
            if not rank_label or rank_label in seen_ranks:
                continue

            seen_ranks.add(rank_label)
            seen_imgs.add(full_src)
            clean_name = alt if alt and not alt.lower().startswith(("img", "image", "賞品")) else f"{rank_label} 賞品"
            prizes.append({
                "rank": rank_label,
                "short": rank_label,
                "name": clean_name,
                "image": full_src,
            })

    return prizes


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

    hero_image = ""
    og_img = soup.select_one("meta[property='og:image']")
    if og_img and og_img.get("content"):
        og_url = urljoin(product_url, og_img["content"].strip())
        if not is_junk_image(og_url):
            hero_image = og_url

    if not hero_image:
        for img in soup.select("img"):
            alt = " ".join((img.get("alt") or "").split())
            full_src = extract_img_src(img, product_url)
            if full_src and not is_junk_image(full_src, alt):
                hero_image = full_src
                break

    prizes = extract_prizes_from_soup(soup, product_url, hero_image)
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
