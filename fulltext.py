"""원문 확보 — 편집 AI에게 넘기기 전에 기사 원문을 실제로 열어 본문을 읽어 둔다.

2026-12 추가. 그전에는 Google 뉴스 검색 결과에 '제목'만 실려 와서, AI가 제목만 보고
기사를 고르고 요약했다("제목으로 확인되지 않는다" 문구가 잦았던 이유).

흐름
  1) Google 뉴스 주소(news.google.com/rss/articles/…)를 실제 언론사 주소로 바꾼다(googlenewsdecoder).
  2) 언론사 페이지를 받아 본문만 뽑는다(trafilatura).
  3) 기사마다 text(본문 앞부분), real_url(실제 주소), fulltext(성공 여부)를 붙인다.
실패한 기사(유료벽·차단·변환 실패)는 본문 없이 남고, 편집 규칙상 카드로 쓰지 않는다.
어느 단계가 통째로 실패해도 발행은 계속된다(본문 없이 예전 방식으로).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}
MIN_CHARS = 300          # 이보다 짧으면 본문을 못 뽑은 것으로 본다(목록·로그인 화면 등)
STATS: dict = {}


def _is_gnews(url: str) -> bool:
    return "news.google.com/" in (url or "")


def resolve_gnews(articles: list[dict], batch: int = 10) -> None:
    """Google 뉴스 주소 → 실제 언론사 주소. 결과는 a['real_url']에 넣는다(실패 시 빈 값)."""
    targets = [a for a in articles if _is_gnews(a.get("url", ""))]
    for a in articles:
        if not _is_gnews(a.get("url", "")):
            a["real_url"] = a.get("url", "")
    if not targets:
        return
    try:
        from googlenewsdecoder import gnewsdecoder
    except Exception as exc:
        print(f"[fulltext] 주소 변환 도구 없음({exc}) — Google 뉴스 기사는 원문 없이 진행")
        for a in targets:
            a["real_url"] = ""
        return
    ok = 0
    for i in range(0, len(targets), batch):
        chunk = targets[i:i + batch]
        try:
            res = gnewsdecoder([a["url"] for a in chunk], interval=1, timeout=15)
        except Exception as exc:
            print(f"[fulltext] 주소 변환 실패({type(exc).__name__}: {str(exc)[:80]})")
            res = [{}] * len(chunk)
        if isinstance(res, dict):
            res = [res]
        for a, r in zip(chunk, res):
            u = (r or {}).get("decoded_url", "") if (r or {}).get("success", (r or {}).get("status")) else ""
            a["real_url"] = u if u.startswith("http") and not _is_gnews(u) else ""
            ok += bool(a["real_url"])
        time.sleep(1)
    STATS["decoded"] = f"{ok}/{len(targets)}"
    print(f"[fulltext] Google 뉴스 주소 변환 {ok}/{len(targets)}건")


def _extract(url: str, max_chars: int) -> str:
    import trafilatura
    res = requests.get(url, headers=UA, timeout=15, allow_redirects=True)
    if res.status_code != 200 or "html" not in res.headers.get("Content-Type", "html"):
        return ""
    if not res.encoding or res.encoding.lower() == "iso-8859-1":
        res.encoding = res.apparent_encoding  # 국내 언론사 EUC-KR 대응
    text = trafilatura.extract(res.text, url=url, include_comments=False, include_tables=False,
                               favor_precision=True) or ""
    text = "\n".join(l.strip() for l in text.splitlines() if l.strip())
    return text[:max_chars] if len(text) >= MIN_CHARS else ""


def enrich(articles: list[dict], max_chars: int = 2000, workers: int = 6) -> dict:
    """기사 목록에 본문을 붙인다. 반환: 묶음별 {성공/시도} 통계."""
    STATS.clear()
    try:
        resolve_gnews(articles)
    except Exception as exc:
        print(f"[fulltext] 주소 변환 단계 건너뜀({type(exc).__name__}: {exc})")
    jobs = [a for a in articles if a.get("real_url") and a.get("bucket") != "notice"]
    for a in articles:
        a.setdefault("text", "")
        a["fulltext"] = False

    def work(a):
        try:
            return a, _extract(a["real_url"], max_chars)
        except Exception:
            return a, ""

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(work, a) for a in jobs]):
            a, text = fut.result()
            if text:
                a["text"], a["fulltext"] = text, True
    by: dict = {}
    for a in articles:
        if a.get("bucket") == "notice":
            continue
        b = by.setdefault(a.get("bucket", "kr"), [0, 0])
        b[1] += 1
        b[0] += bool(a["fulltext"])
    STATS["fulltext"] = {k: f"{v[0]}/{v[1]}" for k, v in by.items()}
    print(f"[fulltext] 원문 확보: {STATS['fulltext']}")
    return STATS
