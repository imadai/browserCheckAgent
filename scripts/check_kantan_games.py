import os
import csv
import math
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple, Dict

from PIL import Image
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout


BASE_URL = "https://kantan.game"
LIST_URL = f"{BASE_URL}/easygame/list"


@dataclass
class Measure:
    game_w: int
    game_h: int
    container_w: int
    container_h: int
    black_ratio: float
    screenshot_path: str


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def extract_id(url: str) -> Optional[str]:
    m = re.search(r"/easygame/game/([^/?#]+)", url)
    return m.group(1) if m else None


def black_ratio_from_png(path: str, threshold: int = 10) -> float:
    """Return ratio of nearly-black pixels in [0,1]. threshold is 0..255."""
    with Image.open(path) as img:
        # Convert to luminance (grayscale)
        g = img.convert("L")
        # Using histogram for speed
        hist = g.histogram()
        black = sum(hist[: threshold + 1])
        total = sum(hist)
        if total == 0:
            return 0.0
        return black / total


def find_game_element(page):
    """Heuristically find the main game element (canvas/iframe/object/embed)."""
    selectors = (
        "canvas, iframe, object, embed, #unity-canvas, div[id*='game' i], div[class*='game' i]"
    )
    cands = page.query_selector_all(selectors)
    best = None
    best_area = 0
    for el in cands:
        try:
            box = el.bounding_box()
        except Exception:
            box = None
        if not box:
            continue
        area = max(0, box.get("width", 0)) * max(0, box.get("height", 0))
        if area > best_area and box.get("width", 0) >= 100 and box.get("height", 0) >= 100:
            best_area = area
            best = el
    return best


def measure_game(page, game_el, screenshots_dir: str, game_id: str) -> Optional[Measure]:
    if not game_el:
        return None
    try:
        game_el.scroll_into_view_if_needed()
        game_box = game_el.bounding_box()
        # Use parent as container if possible; otherwise the element itself
        try:
            parent = game_el.evaluate_handle("el => el.parentElement")
            container_box = parent.as_element().bounding_box() if parent else None
        except Exception:
            container_box = None
        if not container_box:
            container_box = game_box

        # Screenshot container element for black-area analysis
        ss_path = os.path.join(screenshots_dir, f"{game_id}.png")
        ensure_dir(os.path.dirname(ss_path))
        # Prefer container screenshot
        try:
            parent_el = parent.as_element() if parent else None
        except Exception:
            parent_el = None
        target_el = parent_el or game_el
        target_el.scroll_into_view_if_needed()
        target_el.screenshot(path=ss_path)

        black_ratio = black_ratio_from_png(ss_path)

        return Measure(
            game_w=int(game_box["width"]),
            game_h=int(game_box["height"]),
            container_w=int(container_box["width"]),
            container_h=int(container_box["height"]),
            black_ratio=black_ratio,
            screenshot_path=ss_path,
        )
    except Exception:
        return None


def classify(measure: Measure) -> Tuple[str, str]:
    """Return (label, reason). Label in {"正常","異常"}."""
    if not measure:
        return "異常", "測定不可"

    # Ratios of game element within its container
    wr = measure.game_w / max(1, measure.container_w)
    hr = measure.game_h / max(1, measure.container_h)

    # Thresholds (tunable)
    MIN_OK = 0.9  # nearly fills container
    MIN_BAD = 0.75  # clearly small
    BLACK_BAD = 0.5  # mostly black bars
    BLACK_OK = 0.3

    # Primary signals
    size_ok = (wr >= MIN_OK) and (hr >= MIN_OK)
    size_bad = (wr < MIN_BAD) or (hr < MIN_BAD)
    black_bad = measure.black_ratio >= BLACK_BAD
    black_ok = measure.black_ratio <= BLACK_OK

    if size_ok and black_ok:
        return "正常", f"size_ok wr={wr:.2f} hr={hr:.2f}, black={measure.black_ratio:.2f}"
    if size_bad or black_bad:
        return "異常", f"size_bad wr={wr:.2f} hr={hr:.2f} or black={measure.black_ratio:.2f}"
    # Ambiguous -> lean to abnormal to be safe
    return "異常", f"曖昧 wr={wr:.2f} hr={hr:.2f}, black={measure.black_ratio:.2f}"


def safe_click_center(page, el, times: int = 2, delay_ms: int = 600):
    try:
        el.scroll_into_view_if_needed()
        box = el.bounding_box()
        if not box:
            return
        cx = box["x"] + box["width"] / 2
        cy = box["y"] + box["height"] / 2
        for _ in range(times):
            page.mouse.click(cx, cy)
            page.wait_for_timeout(delay_ms)
    except Exception:
        return


def collect_game_urls(page, limit: Optional[int] = None) -> List[str]:
    urls: List[str] = []
    seen: set = set()
    stable_iters = 0
    last_count = 0
    while True:
        anchors = page.eval_on_selector_all(
            "a[href^='/easygame/game/']",
            "els => els.map(e => e.href)",
        )
        for u in anchors:
            if u not in seen:
                seen.add(u)
                urls.append(u)
        if limit and len(urls) >= limit:
            return urls[:limit]
        # Scroll to bottom
        prev_h = page.evaluate("document.body.scrollHeight")
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(800)
        new_h = page.evaluate("document.body.scrollHeight")
        if len(urls) == last_count and new_h == prev_h:
            stable_iters += 1
        else:
            stable_iters = 0
        last_count = len(urls)
        if stable_iters >= 3:
            break
    return urls


def run(limit: Optional[int] = None, headless: bool = True, out_dir: str = "reports"):
    ensure_dir(out_dir)
    screenshots_dir = os.path.join(out_dir, "screenshots")
    ensure_dir(screenshots_dir)
    csv_path = os.path.join(out_dir, "results.csv")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()

        page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1000)

        urls = collect_game_urls(page, limit)
        print(f"Collected {len(urls)} game URLs")

        rows: List[Dict[str, str]] = []
        for idx, url in enumerate(urls, 1):
            gid = extract_id(url) or f"unknown_{idx}"
            print(f"[{idx}/{len(urls)}] {gid} -> {url}")
            label = "異常"
            reason = "未実行"
            measure: Optional[Measure] = None
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1200)

                game_el = find_game_element(page)
                if game_el:
                    safe_click_center(page, game_el, times=3)
                    page.wait_for_timeout(1200)
                    measure = measure_game(page, game_el, screenshots_dir, gid)
                else:
                    reason = "ゲーム要素未検出"

                label, reason = classify(measure)
            except PWTimeout:
                label, reason = "異常", "タイムアウト"
            except Exception as e:
                label, reason = "異常", f"例外: {type(e).__name__}"

            row = {
                "id": gid,
                "url": url,
                "判定": label,
                "理由": reason,
                "canvas_w": str(measure.game_w if measure else ""),
                "canvas_h": str(measure.game_h if measure else ""),
                "container_w": str(measure.container_w if measure else ""),
                "container_h": str(measure.container_h if measure else ""),
                "黒率": f"{measure.black_ratio:.3f}" if measure else "",
                "スクショ": measure.screenshot_path if measure else "",
            }
            rows.append(row)

        # Write CSV (UTF-8 with BOM for Excel friendliness)
        fieldnames = [
            "id",
            "url",
            "判定",
            "理由",
            "canvas_w",
            "canvas_h",
            "container_w",
            "container_h",
            "黒率",
            "スクショ",
        ]
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        print(f"Report written: {csv_path}")
        browser.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Kantan games responsive check")
    parser.add_argument("--limit", type=int, default=None, help="Max games to check")
    parser.add_argument(
        "--headful", action="store_true", help="Run with browser window visible"
    )
    parser.add_argument(
        "--out", type=str, default="reports", help="Output directory for reports"
    )
    args = parser.parse_args()

    run(limit=args.limit, headless=not args.headful, out_dir=args.out)

