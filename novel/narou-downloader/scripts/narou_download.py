#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小説家になろう（syosetu.com）小说下载器。

从日本「成为小说家吧」抓取小说正文，按章节输出 TXT 文件：
  <小说名>/章节/1_<小说名>.txt           普通章节：编号_小说名
  <小说名>/章节/外伝_201_<小说名>.txt    外传/if 分组：分组名_编号_小说名
  <小说名>/原文/全本_<小说名>.txt        整本合并文件

编号直接使用网站话数（正文页 URL 中的数字），不补零。

用法：
  narou_download.py "<书名|URL|ncode>" [-o 输出目录] [--start N --end N]
                      [--pick N] [--cookie "k=v; ..."] [--cookie-file 路径]
                      [--free-only] [--delay 秒]

纯 Python 标准库实现，无第三方依赖。
"""

import argparse
import html as html_mod
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.syosetu.com/novelapi/api/"
BASE_URL = "https://ncode.syosetu.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 narou-downloader/1.0"
)
DEFAULT_DELAY = 1.5  # 符合 robots.txt 的 Crawl-delay: 1
SIDE_KEYWORDS = ("外伝", "外传")
MAX_RETRIES = 3

NCODE_IN_URL_RE = re.compile(r"(?:ncode|novel18|nocode)\.syosetu\.com/(n\d+)/?", re.I)
NCODE_ONLY_RE = re.compile(r"^(n\d+)$", re.I)

TOKEN_RE = re.compile(
    r'<div class="p-eplist__chapter-title">(.*?)</div>'
    r'|<a href="/([a-z0-9]+)/(\d+)/" class="p-eplist__subtitle">(.*?)</a>',
    re.S,
)
TITLE_H1_RE = re.compile(r'<h1 class="p-novel__title[^"]*">(.*?)</h1>', re.S)
TEXT_START = '<div class="js-novel-text p-novel__text">'

LOGIN_MARKERS = (
    "ログインが必要",
    "ログインが必要です",
    "ログインが必要な",
    "会員限定",
    "ログインしてください",
    "ログインして下さい",
    "続きを読むにはログイン",
    "会員の方はログイン",
)


class FetchError(Exception):
    pass


# ---------------------------------------------------------------- 基础工具

def sanitize(name, max_len=80):
    """清理字符串中的非法文件名字符。"""
    name = unicodedata.normalize("NFKC", name or "")
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", name)
    name = re.sub(r"[ \t.]+$", "", name)
    name = re.sub(r"^[ \t.]+", "", name)
    name = name.strip()
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "未命名"


def norm(text):
    """用于标题匹配的归一化（全角转半角、去空白、小写）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "").lower())


def strip_html(s):
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return html_mod.unescape(s).strip()


def decode(raw, charset):
    for enc in (charset, "utf-8", "shift_jis", "cp932", "euc-jp"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def http_get(url, cookie=None, delay=0.0, referer=None, retries=MAX_RETRIES, timeout=30):
    """GET 请求，带重试与退避；返回 (最终URL, 原始字节, 字符集)。"""
    if delay > 0:
        time.sleep(delay)
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "ja-JP,ja;q=0.9,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            },
        )
        if cookie:
            req.add_header("Cookie", cookie)
        if referer:
            req.add_header("Referer", referer)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                final_url = resp.geturl()
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                return final_url, raw, charset
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            raise FetchError(f"HTTP {exc.code}：{url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            time.sleep(2 ** attempt)
    raise FetchError(f"请求失败（重试 {retries} 次后仍失败）：{url}")


def api_get(params):
    url = API_BASE + "?" + urllib.parse.urlencode(params)
    _, raw, charset = http_get(url)
    return json.loads(decode(raw, charset))


# ---------------------------------------------------------------- 登录门禁

def is_login_gated(final_url, html):
    """判断页面是否被登录门禁挡住；返回原因字符串或 None。"""
    path = urllib.parse.urlparse(final_url).path.lower()
    if "login" in path:
        return "页面被重定向到登录页"
    head = html[:6000]
    for marker in LOGIN_MARKERS:
        if marker in head:
            return f"页面提示需要登录（{marker}）"
    if "js-novel-text" not in html and re.search(r"ログイン", head):
        return "未返回正文且页面提示登录"
    return None


def is_side_section(section):
    if any(k in (section or "") for k in SIDE_KEYWORDS):
        return True
    return (
        re.search(r"(?<![a-zA-Z])if(?![a-zA-Z])", section or "", re.IGNORECASE)
        is not None
    )


# ---------------------------------------------------------------- 搜索与元数据

def parse_input(text):
    text = text.strip()
    m = NCODE_IN_URL_RE.search(text)
    if m:
        return m.group(1).lower(), "url"
    m = NCODE_ONLY_RE.match(text)
    if m:
        return m.group(1).lower(), "ncode"
    return text, "title"


def search_novels(word, lim=10):
    data = api_get({"out": "json", "word": word, "lim": lim})
    if not data:
        return 0, []
    return data[0].get("allcount", 0), data[1:]


def get_metadata(ncode):
    try:
        data = api_get({"out": "json", "ncode": ncode})
        if len(data) > 1:
            return data[1]
    except (FetchError, json.JSONDecodeError):
        pass
    return None


def novel_status(item):
    if not item:
        return ""
    if item.get("novel_type") == 2:
        return "短編"
    return "完結" if item.get("end") == 1 else "連載中"


def pick_novel(items, query, pick_idx):
    if len(items) == 1:
        return items[0]
    exact = [it for it in items if norm(it.get("title", "")) == norm(query)]
    if exact:
        return exact[0]
    print(f"找到 {len(items)} 个候选作品，请选择：")
    for i, it in enumerate(items, 1):
        all_no = it.get("general_all_no") or "?"
        print(f"  {i}. 《{it.get('title', '')}》 作者：{it.get('writer', '?')} "
              f"（{novel_status(it)} / 全{all_no}话 / {it.get('ncode', '').upper()}）")
    if pick_idx is not None:
        idx = pick_idx - 1
    elif sys.stdin.isatty():
        try:
            idx = int(input("请输入序号：").strip()) - 1
        except (ValueError, EOFError):
            raise SystemExit("输入无效，已取消。")
    else:
        raise SystemExit(
            "有多个候选作品，请用 --pick N 指定要下载的作品序号（非交互模式）。"
        )
    if not 0 <= idx < len(items):
        raise SystemExit("序号超出范围，已取消。")
    return items[idx]


def fallback_metadata(ncode, cookie=None, delay=DEFAULT_DELAY):
    """API 查不到时（如 R18、已删除作品），从目录页解析标题。"""
    try:
        final_url, raw, charset = http_get(
            f"{BASE_URL}/{ncode}/", cookie=cookie, delay=delay
        )
        html = decode(raw, charset)
    except FetchError:
        return None
    gate = is_login_gated(final_url, html)
    if gate:
        return None
    m = re.search(r"<title>(.*?)</title>", html, re.S)
    title = strip_html(m.group(1)) if m else ncode
    m = re.search(r'<meta name="twitter:creator" content="([^"]+)"', html)
    writer = html_mod.unescape(m.group(1)) if m else ""
    return {"title": title, "writer": writer, "ncode": ncode.upper()}


# ---------------------------------------------------------------- 目录解析

def fetch_toc(ncode, cookie=None, delay=DEFAULT_DELAY):
    """抓取全部目录章节，返回 (章节列表, 门禁原因)。章节含 no/title/section。"""
    episodes = []
    page = 1
    last_section = ""
    while True:
        url = f"{BASE_URL}/{ncode}/" + (f"?p={page}" if page > 1 else "")
        try:
            final_url, raw, charset = http_get(url, cookie=cookie, delay=delay)
        except FetchError as exc:
            raise SystemExit(f"目录页抓取失败：{exc}")
        html = decode(raw, charset)
        gate = is_login_gated(final_url, html)
        if gate:
            return episodes, gate
        page_eps = parse_toc_page(html, ncode, initial_section=last_section)
        episodes.extend(page_eps)
        if page_eps:
            last_section = page_eps[-1]["section"]
        if not re.search(rf"[?&]p={page + 1}\b", html):
            break
        page += 1
        if page > 300:  # 安全上限
            break
    seen, out = set(), []
    for ep in episodes:
        if ep["no"] not in seen:
            seen.add(ep["no"])
            out.append(ep)
    out.sort(key=lambda e: e["no"])
    return out, None


def parse_toc_page(html, ncode, initial_section=""):
    episodes = []
    section = initial_section
    for m in TOKEN_RE.finditer(html):
        if m.group(1) is not None:
            section = strip_html(m.group(1))
            continue
        link_ncode, no, title = m.group(2), m.group(3), m.group(4)
        if link_ncode.lower() == ncode.lower():
            episodes.append(
                {"no": int(no), "title": strip_html(title), "section": section}
            )
    return episodes


# ---------------------------------------------------------------- 正文解析

def extract_chapter_title(html):
    m = TITLE_H1_RE.search(html)
    return strip_html(m.group(1)) if m else ""


def extract_chapter_body(html):
    start = html.find(TEXT_START)
    if start < 0:
        return ""
    start += len(TEXT_START)
    depth = 1
    i = start
    while i < len(html) and depth > 0:
        open_tag = html.find("<div", i)
        close_tag = html.find("</div>", i)
        if close_tag < 0:
            break
        if open_tag != -1 and open_tag < close_tag:
            depth += 1
            i = open_tag + 4
        else:
            depth -= 1
            i = close_tag + 6
    block = html[start:i - 6] if depth == 0 else html[start:]
    return clean_body(block)


def clean_body(block):
    """<br> 转行、去标签与 ruby 注音、保留段落与首行缩进。"""
    def ruby_repl(m):
        inner = re.sub(r"<rt>.*?</rt>", "", m.group(1), flags=re.S)
        inner = re.sub(r"<rp>.*?</rp>", "", inner, flags=re.S)
        return inner

    block = re.sub(r"<ruby>(.*?)</ruby>", ruby_repl, block, flags=re.S)
    parts = re.split(r"</p>", block)
    out = []
    for part in parts:
        part = re.sub(r"<p[^>]*>", "", part)
        part = re.sub(r"<br\s*/?>", "\n", part)
        part = re.sub(r"<[^>]+>", "", part)
        part = html_mod.unescape(part)
        part = part.replace("\r\n", "\n").replace("\r", "\n")
        part = re.sub(r"\n{3,}", "\n\n", part)
        part = part.strip("\n")
        if part.strip("\n"):
            out.append(part)
    return "\n\n".join(out)


def fetch_chapter(ncode, no, cookie=None, delay=DEFAULT_DELAY, referer=None):
    url = f"{BASE_URL}/{ncode}/{no}/"
    try:
        final_url, raw, charset = http_get(
            url, cookie=cookie, delay=delay, referer=referer
        )
    except FetchError as exc:
        return None, f"抓取失败：{exc}"
    html = decode(raw, charset)
    gate = is_login_gated(final_url, html)
    if gate:
        return None, gate
    title = extract_chapter_title(html) or ""
    body = extract_chapter_body(html)
    if not body:
        return None, "正文解析失败（页面结构可能已变化）"
    return {"no": no, "title": title, "body": body}, None


# ---------------------------------------------------------------- 输出

def chapter_filename(ep, book_title):
    base = sanitize(book_title)
    if is_side_section(ep.get("section", "")):
        prefix = sanitize(ep["section"])
        return f"{prefix}_{ep['no']}_{base}.txt"
    return f"{ep['no']}_{base}.txt"


def write_outputs(args, ncode, meta, episodes, target, skipped):
    title = meta.get("title") or ncode
    writer = meta.get("writer") or "未知"
    book_dir = os.path.join(args.outdir, sanitize(title))
    chap_dir = os.path.join(book_dir, "章节")
    gen_dir = os.path.join(book_dir, "原文")
    os.makedirs(chap_dir, exist_ok=True)
    os.makedirs(gen_dir, exist_ok=True)

    header = [
        f"《{title}》",
        f"作者：{writer}",
        f"Nコード：{ncode.upper()}",
        f"来源：{BASE_URL}/{ncode}/",
        f"总话数：{len(episodes)}",
    ]
    if args.start or args.end:
        header.append(f"抓取范围：第{args.start or min(e['no'] for e in episodes)}话"
                      f"～第{args.end or max(e['no'] for e in episodes)}话")
    header.append(f"抓取日期：{time.strftime('%Y-%m-%d')}")

    combined = ["\n".join(header), ""]
    fetched = 0
    for ep in target:
        info, err = fetch_chapter(ncode, ep["no"], cookie=args.cookie)
        if err:
            if args.free_only:
                skipped.append(ep)
                print(f"  [跳过·需登录] 第{ep['no']}话 {ep['title']}", flush=True)
                continue
            raise SystemExit(
                f"第{ep['no']}话抓取失败：{err}\n"
                "可用 --cookie 提供登录会话后重试，或用 --free-only 只抓免费公开章节。"
            )
        chap_title = info["title"] or f"第{info['no']}話"
        chapter_content = f"{chap_title}\n\n{info['body']}\n"
        fname = chapter_filename(ep, title)
        with open(os.path.join(chap_dir, fname), "w", encoding="utf-8") as f:
            f.write(chapter_content)
        combined.append(f"============== {info['no']} {chap_title} ==============")
        combined.append(info["body"])
        combined.append("")
        fetched += 1
        print(f"  [{fetched}/{len(target)}] 已下载第{info['no']}话 → {fname}", flush=True)

    if skipped:
        combined.append(f"【以下 {len(skipped)} 话因需要登录未获取】")
        for ep in skipped:
            suffix = (
                f"（外传/if：{ep['section']}）"
                if is_side_section(ep.get("section")) and ep.get("section")
                else ""
            )
            combined.append(f"第{ep['no']}话 {ep['title'] or ''}{suffix}")
        combined.append("")

    full_name = f"全本_{sanitize(title)}.txt"
    with open(os.path.join(gen_dir, full_name), "w", encoding="utf-8") as f:
        f.write("\n".join(combined))

    print(f"\n完成：共下载 {fetched} 话，跳过 {len(skipped)} 话", flush=True)
    print(f"  章节目录：{chap_dir}", flush=True)
    print(f"  原文目录：{gen_dir}", flush=True)
    if skipped:
        print("  未获取章节（需登录）：" + "、".join(
            f"第{ep['no']}话" for ep in skipped
        ))
    return chap_dir, gen_dir, full_name


# ---------------------------------------------------------------- 入口

def build_parser():
    p = argparse.ArgumentParser(
        description="从日本成为小说家吧（小説家になろう）抓取小说正文并按章节输出 TXT。"
    )
    p.add_argument("query", help="小说名称、ncode（如 n9669bk）或正文页 URL")
    p.add_argument(
        "-o",
        "--outdir",
        default=default_outdir(),
        help="输出根目录（默认桌面 ~/Desktop）",
    )
    p.add_argument("--start", type=int, default=None, help="起始话数（网站话数，含）")
    p.add_argument("--end", type=int, default=None, help="结束话数（网站话数，含）")
    p.add_argument("--pick", type=int, default=None, help="标题搜索多结果时选择的序号（1 起）")
    p.add_argument("--cookie", default=None, help="登录会话 Cookie，如 'k=v; k2=v2'")
    p.add_argument("--cookie-file", default=None, help="从文件读取 Cookie 字符串")
    p.add_argument("--free-only", action="store_true", help="跳过需登录章节，只抓免费公开章节")
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY, help="请求间隔秒数（默认 1.5）")
    return p


def default_outdir():
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    return desktop if os.path.isdir(desktop) else os.path.expanduser("~")


def load_cookie(args):
    if args.cookie:
        return args.cookie.strip()
    if args.cookie_file:
        with open(args.cookie_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    return None


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.start is not None and args.end is not None and args.start > args.end:
        raise SystemExit("--start 不能大于 --end。")
    if args.cookie and args.cookie_file:
        raise SystemExit("--cookie 与 --cookie-file 只能使用一个。")
    args.cookie = load_cookie(args)

    query, kind = parse_input(args.query)
    if kind in ("url", "ncode"):
        ncode = query
        meta = get_metadata(ncode)
        if meta:
            print(f"作品：{meta.get('title')}（{meta.get('writer') or '?'}）", flush=True)
        else:
            print(f"API 未收录该作品（ncode：{ncode}），尝试直接从目录页解析…", flush=True)
    else:
        print(f"正在搜索：{query}")
        count, items = search_novels(query)
        if count == 0 or not items:
            raise SystemExit(f"没有找到名为「{query}」的作品。")
        meta = pick_novel(items, query, args.pick)
        ncode = meta["ncode"].lower()
        print(f"已选择：《{meta.get('title')}》 作者：{meta.get('writer') or '?'} "
              f"（{novel_status(meta)} / {ncode.upper()}）", flush=True)

    if not meta:
        meta = fallback_metadata(ncode, cookie=args.cookie, delay=args.delay)
    if not meta:
        raise SystemExit(
            f"无法获取作品信息（{ncode}）。若为 R18 或需要登录的作品，"
            "请用 --cookie 提供登录会话后重试。"
        )

    episodes, gate = fetch_toc(ncode, cookie=args.cookie, delay=args.delay)
    if gate:
        raise SystemExit(
            f"目录页需要登录（{gate}）。\n"
            "可用 --cookie 提供登录会话抓完整内容，或用 --free-only 尝试抓免费公开章节。"
        )
    if not episodes:
        raise SystemExit("目录解析为空：作品不存在、已删除或页面结构已变化。")

    lo = args.start if args.start is not None else min(e["no"] for e in episodes)
    hi = args.end if args.end is not None else max(e["no"] for e in episodes)
    target = [e for e in episodes if lo <= e["no"] <= hi]
    if not target:
        raise SystemExit(
            f"范围内（第{lo}～{hi}话）没有章节；该作品话数为第"
            f"{min(e['no'] for e in episodes)}～{max(e['no'] for e in episodes)}话。"
        )
    print(f"目录共 {len(episodes)} 话，本次抓取第 {target[0]['no']}～{target[-1]['no']} 话，"
          f"间隔 {args.delay}s（预计 {len(target) * args.delay:.0f}s 以上）", flush=True)

    skipped = []
    write_outputs(args, ncode, meta, episodes, target, skipped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
