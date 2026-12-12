#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
헬로키티·산리오 국내 신상 자동 수집 파이프라인
=================================================
뉴스(네이버 검색 / 구글뉴스 RSS), X(xsearch), 네이버 쇼핑 탭을 실제로 수집해
후보 큐(collected/YYYY-MM-DD.json)를 만들고, 필요하면 data.json 에 안전하게 병합한 뒤
build.py(index.html·card-generator.html 인라인 폴백 갱신)와 daily/YYYY-MM-DD.md 초안까지 만든다.

사용법
------
    python3 collect_news.py                    # 수집 → collected/YYYY-MM-DD.json 저장 (data.json 은 그대로)
    python3 collect_news.py --dry-run          # 위와 같음(명시적). 네트워크 수집은 실제로 수행
    python3 collect_news.py --apply            # 신규 항목 data.json 병합 + build.py + daily 초안 생성
    python3 collect_news.py --daily            # 병합 없이 daily 초안만 생성
    python3 collect_news.py --check-links      # 후보 링크의 HTTP 상태까지 확인(교차 검증 전 사전 점검)

주요 옵션
---------
    --date YYYY-MM-DD   기준일 (기본: 오늘, Asia/Seoul)
    --sources LIST      실행할 소스
                        (기본: naver_news,google_news,x,naver_shopping,
                         naver_shopping_store,google_news_store,naver_news_store,retail)
    --limit N           소스별 최대 수집 건수 (기본 20)
    --max-apply N       --apply 시 최대 병합 건수 (기본 8)
    --no-retail         판매처 프로브 생략 (느린 소스 제외)
    --keep-duplicates   data.json 중복 제거를 끄고 전부 후보로 남김(디버깅용)
    --timeout S         HTTP 타임아웃 초 (기본 15)
    --quiet             요약 표를 줄임

판매처 수집 보완 (2026-12-12 추가)
----------------------------------
올리브영(403)·다이소몰 검색(404)·무신사 API(400)·세븐일레븐/CU/KREAM(연결 실패)처럼
판매처 사이트를 직접 긁을 수 없을 때, 우회하지 않고 **공개 검색 경로**로 같은 판매처의
신상·재고 소식을 잡는다.

    naver_shopping_store  네이버 쇼핑에서 '판매처명 + 상품' 쿼리로 검색해,
                          결과의 **몰 이름(mallName)이 해당 판매처인 상품만** 남긴다.
                          (다이소몰·무신사·컬리·올리브영은 네이버 쇼핑에 자사 몰 상품이 노출됨)
    google_news_store     구글 뉴스 RSS 에 판매처별 쿼리 + 기간 필터(when:30d/90d/180d)
    naver_news_store      네이버 뉴스에 판매처별 쿼리

원칙
----
- 100% 팩트: 수집한 원문에 있는 값만 쓴다. 가격·출시일이 없으면 비워 두고, 병합 항목은
  need_review=true / verified=false 로 표시해 검수 전 상태를 명시한다.
- 차단·로그인 필요 소스는 우회하지 않고 status_log 에 blocked / no_public_endpoint / network_fail 로 남긴다.
- 판매처는 '몰 이름(mallName)' > '본문에 적힌 판매처명' > '검색 쿼리' 순으로 신뢰한다.
  후보의 store_basis 가 그 근거(mall / text / query)를 밝힌다.
"""

from __future__ import annotations

import argparse
import difflib
import gzip
import hashlib
import html as html_lib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
DATA_PATH = HERE / "data.json"
COLLECTED_DIR = HERE / "collected"
BACKUP_DIR = COLLECTED_DIR / "backup"
DAILY_DIR = HERE / "daily"
BUILD_PY = HERE / "build.py"

TZ = ZoneInfo("Asia/Seoul")

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip",
}

# ---------------------------------------------------------------------------
# 검색 질의
# ---------------------------------------------------------------------------
NAVER_NEWS_QUERIES = ["헬로키티 출시", "산리오 콜라보", "헬로키티 재입고", "헬로키티 사전예약"]
GOOGLE_NEWS_QUERIES = ["헬로키티 굿즈", "산리오 신상", "헬로키티 출시 예정"]
SHOPPING_QUERIES = ["헬로키티 굿즈", "산리오 굿즈"]
X_QUERY = "헬로키티 OR 산리오 신상 OR 재고 OR 후기"

# 판매처별 보완 검색.
#  - STORE_SHOPPING: 네이버 쇼핑 몰 검색 (자사 몰 상품이 노출되는 판매처만)
#  - STORE_NEWS: (판매처, 구글 뉴스 검색어, 기간 필터, 네이버 뉴스 검색어)
#  구글은 검색어에 when: 필터를 붙여 오래된 기사가 후보를 덮지 않게 했다.
#  KREAM 은 "크림"만으로 찾으면 화장품·디저트 기사가 몰리므로 KREAM 을 직접 넣는다.
STORE_SHOPPING = [
    ("올리브영", ["올리브영 헬로키티 기획", "올리브영 산리오 콜라보", "올리브영 헬로키티"]),
    ("다이소", ["다이소 헬로키티", "다이소 산리오"]),
    ("무신사", ["무신사 산리오", "무신사 헬로키티"]),
    ("컬리", ["컬리 산리오", "컬리 헬로키티"]),
]

STORE_NEWS = [
    ("올리브영", "올리브영 (헬로키티 OR 산리오)", "when:90d", "올리브영 헬로키티"),
    ("다이소", "다이소 (헬로키티 OR 산리오)", "when:90d", "다이소 헬로키티"),
    ("무신사", "무신사 (헬로키티 OR 산리오)", "when:90d", "무신사 산리오"),
    ("컬리", "컬리 (헬로키티 OR 산리오)", "when:90d", "컬리 산리오"),
    ("스타벅스", "스타벅스 (헬로키티 OR 산리오)", "when:30d", "스타벅스 헬로키티"),
    ("세븐일레븐", "세븐일레븐 (헬로키티 OR 산리오)", "when:30d", "세븐일레븐 헬로키티"),
    ("CU", "CU (헬로키티 OR 산리오)", "when:90d", "CU 헬로키티"),
    ("GS25", "GS25 (헬로키티 OR 산리오)", "when:90d", "GS25 산리오"),
    ("KREAM", "KREAM 헬로키티", "when:365d", "KREAM 헬로키티"),
]

# 허브·인스타·문의 공식 채널 (2026-12-12 확정)
INSTAGRAM_HANDLE = "@today.kitty.kr"
INSTAGRAM_URL = "https://www.instagram.com/today.kitty.kr/"
PROFILE_LINK = "https://litt.ly/today.kitty.kr"
CONTACT_EMAIL = "todaykitty.kr@gmail.com"

# 캐릭터/브랜드 = 관련성 필수 조건
CORE_TERMS = [
    "헬로키티", "헬로 키티", "hello kitty", "hellokitty", "산리오", "sanrio",
    "쿠로미", "마이멜로디", "시나모롤", "포챠코", "폼폼푸린", "리틀트윈스타",
    "배드바츠마루", "구데타마", "요시킷티", "키티",
]
# 마켓 상품(price)은 '키티' 만으로 거르면 키티포터리·챠미키티 같은 동명 패션 브랜드가 섞인다.
# 상품에는 산리오/헬로키티를 직접 가리키는 말이 있을 때만 통과시킨다.
STRONG_CORE_TERMS = [
    "헬로키티", "헬 로 키티", "hello kitty", "hellokitty", "산리오", "sanrio",
    "쿠로미", "마이멜로디", "시나모롤", "포챠코", "폼폼푸린", "리틀트윈스타",
    "배드바츠마루", "구데타마", "요시킷티", "한교동", "치이카와",
]
# 신상/재고/발매 신호
SIGNAL_TERMS = [
    "출시", "발매", "런칭", "오픈", "입고", "재입고", "한정", "신상", "굿즈",
    "콜라보", "기획", "팝업", "예약판매", "사전예약", "선착순", "완판", "품절",
    "구매", "판매", "후기", "실물",
]
LATER_SIGNALS = ["재입고", "완판", "품절", "후기", "실물", "2차", "추가 판매"]

# 판매처 별칭은 정규식으로 찾는다.
#  - 'cu' 처럼 짧은 영문 약어가 focus / cut / product 안에서 걸리는 오탐을 막으려고 영숫자 경계를 요구한다.
#  - '크림' 은 화장품(수분 크림)·디저트(생크림)와 겹치므로 리셀 맥락이 같이 있을 때만 KREAM 으로 본다.
STORE_HINTS = [
    ("세븐일레븐", [r"세븐일레븐", r"7[\s\-]?eleven", r"7-11", r"\b711\b", r"세븐앱", r"코리아세븐"]),
    ("CU", [r"(?<![a-z0-9])cu(?![a-z0-9])", r"포켓\s?cu", r"bgf\s?(?:리테일|retail)"]),
    ("GS25", [r"(?<![a-z0-9])gs\s?25(?![a-z0-9])", r"우리동네\s?gs"]),
    ("이마트24", [r"이마트\s?24", r"emart\s?24"]),
    ("스타벅스", [r"스타벅스", r"starbucks", r"스벅"]),
    ("올리브영", [r"올리브영", r"olive\s?young", r"올영"]),
    ("다이소", [r"다이소", r"daiso"]),
    ("무신사", [r"무신사", r"musinsa"]),
    ("KREAM", [r"(?<![a-z])kream(?![a-z])",
               r"크림\s?(?:거래|최저가|경매|리셀|앱|에서|마켓)",
               r"크림\s?\(?kream"]),
    ("컬리", [r"컬리", r"kurly"]),
    ("파파존스", [r"파파존스", r"papa\s?john"]),
    ("도미노피자", [r"도미노"]),
    ("던킨", [r"던킨", r"dunkin"]),
    ("배스킨라빈스", [r"배스킨", r"베라", r"baskin"]),
    ("메가커피", [r"메가커피", r"메가엠지씨"]),
    ("컴포즈커피", [r"컴포즈"]),
    ("투썸", [r"투썸"]),
    ("이디야", [r"이디야"]),
    ("파리바게뜨", [r"파리바게뜨"]),
    ("뚜레쥬르", [r"뚜레쥬르"]),
    ("롯데", [r"롯데마트", r"롯데리아", r"롯데월드"]),
    ("이마트", [r"이마트"]),
    ("홈플러스", [r"홈플러스"]),
]

# 네이버 쇼핑의 '몰 이름(mallName)' → 판매처. 실제 응답으로 확인한 몰 이름만 넣는다.
# (네이버 쇼핑에 자사 몰 상품이 노출되는 판매처: 올리브영 · 다이소몰 · 무신사 · 컬리)
STORE_MALL_ALIASES = [
    ("올리브영", "올리브영"),
    ("올리브영온라인몰", "올리브영"),
    ("다이소몰", "다이소"),
    ("다이소", "다이소"),
    ("무신사", "무신사"),
    ("무신사스토어", "무신사"),
    ("컬리", "컬리"),
    ("마켓컬리", "컬리"),
    ("뷰티컬리", "컬리"),
    ("스타벅스", "스타벅스"),
    ("세븐일레븐", "세븐일레븐"),
    ("gs25", "GS25"),
    ("cu", "CU"),
    ("kream", "KREAM"),
    ("크림", "KREAM"),
]

CATEGORY_RULES = [
    ("카페·푸드", ["스타벅스", "카페", "디저트", "케이크", "커피", "빵", "베이커리",
                  "아이스크림", "젤리", "음료", "티라미수", "마카롱", "도넛"]),
    ("뷰티·리빙", ["올리브영", "화장품", "토너", "크림", "세럼", "뷰티", "리빙",
                  "파우치", "쿠션", "립", "샴푸", "방향제", "주방", "침구", "텀블러"]),
    ("편의점·마트", ["세븐일레븐", "cu", "gs25", "이마트24", "편의점", "마트"]),
]

PHASE_ORDER = {"D-Day": 0, "D-N": 1, "D+N": 2, "unknown": 3}

REQUIRED_ITEM_KEYS = ("id", "title", "category", "date")

# ---------------------------------------------------------------------------
# 유틸
# ---------------------------------------------------------------------------

def now() -> datetime:
    return datetime.now(TZ)


class RateLimiter:
    """호스트별 최소 간격을 두어 같은 사이트에 연속 요청을 몰아 보내지 않는다."""

    def __init__(self, min_interval: float = 1.2):
        self.min_interval = min_interval
        self._last: dict[str, float] = {}

    def wait(self, url: str) -> None:
        host = urllib.parse.urlsplit(url).netloc
        last = self._last.get(host)
        if last is not None:
            delta = time.time() - last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
        self._last[host] = time.time()


LIMITER = RateLimiter()


def http_get(url: str, timeout: float = 15.0, retries: int = 1):
    """(status, text, error) 반환. 예외를 밖으로 던지지 않는다."""
    last_err = None
    for attempt in range(retries + 1):
        LIMITER.wait(url)
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        pass
                charset = resp.headers.get_content_charset() or "utf-8"
                try:
                    text = raw.decode(charset, errors="replace")
                except LookupError:
                    text = raw.decode("utf-8", errors="replace")
                return resp.status, text, None
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:  # noqa: BLE001
                pass
            return exc.code, body, "HTTP %s" % exc.code
        except Exception as exc:  # noqa: BLE001 - 네트워크·TLS·타임아웃 전부 기록만
            last_err = "%s: %s" % (type(exc).__name__, exc)
            if attempt < retries:
                time.sleep(1.5)
                continue
            return 0, "", last_err
    return 0, "", last_err


def clean_text(value: str) -> str:
    value = html_lib.unescape(value or "")
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def norm_text(value: str) -> str:
    value = clean_text(value).lower()
    value = re.sub(r"[\[\](){}<>\"'“”‘’·,.\-–—:;!?/\\|~`^*_+=#@%&]", "", value)
    value = re.sub(r"\s+", "", value)
    return value


def norm_link(url: str) -> str:
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    host = parts.netloc.lower().replace("www.", "").replace("m.", "")
    path = parts.path.rstrip("/")
    return host + path


def link_key(url: str, kind: str = "") -> str:
    """중복 판정용 링크 키.

    뉴스·게시물은 추적 파라미터만 다른 같은 기사를 묶으려고 쿼리를 버린다(norm_link).
    마켓 상품은 상품 번호가 쿼리에만 있어서(예: 다이소몰 ?pdNo=...) 쿼리를 살려야
    서로 다른 상품이 하나로 합쳐지지 않는다.
    """
    if not url:
        return ""
    if kind != "price":
        return norm_link(url)
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    host = parts.netloc.lower().replace("www.", "").replace("m.", "")
    path = parts.path.rstrip("/")
    return host + path + (("?" + parts.query) if parts.query else "")


def slug_for(title: str, base_date: str) -> str:
    digest = hashlib.sha1(norm_text(title).encode("utf-8")).hexdigest()[:6]
    return "auto-%s-%s" % (base_date.replace("-", ""), digest)


def won(value) -> str:
    if value in (None, "", 0):
        return ""
    try:
        number = int(str(value).replace(",", "").replace("원", "").strip())
    except (TypeError, ValueError):
        return str(value)
    if number <= 0:
        return ""
    return "{:,}원".format(number)


def store_from_mall(mall: str) -> str:
    """네이버 쇼핑의 몰 이름(mallName)을 판매처명으로 바꿈. 모르는 몰(재판매상)은 빈 값."""
    key = norm_text(mall or "")
    if not key:
        return ""
    for alias, store in STORE_MALL_ALIASES:
        if norm_text(alias) == key:
            return store
    return ""


SENT_SPLIT_RE = re.compile(r"[.。!?…\n▲▶■◆·|]+")


def guess_store(*texts) -> str:
    """텍스트에서 판매처를 찾는다.

    1) 제목에 판매처명이 있으면 그 판매처(가장 강한 신호).
    2) 제목에 없으면, **같은 문장 안에** 판매처명과 산리오/헬로키티가 같이 있는 경우만 인정한다.
       (유통 라운드업 기사는 여러 판매처가 본문에 섞여 있어서, 단순 포함 여부로 붙이면
        "GS25가 본죽과 협업" 문장만 있는 기사에 산리오 판매처로 GS25가 붙는 오탐이 생긴다)
    3) 단서가 없으면 빈 값.
    """
    texts = [t for t in texts if t]
    if not texts:
        return ""
    for name, patterns in STORE_HINTS:
        for pat in patterns:
            if re.search(pat, texts[0], re.I):
                return name
    body = " ".join(texts[1:])
    if not body:
        return ""
    sentences = [s for s in SENT_SPLIT_RE.split(body) if s.strip()]
    best, best_hits = "", 0
    for name, patterns in STORE_HINTS:
        hits = 0
        for sentence in sentences:
            if not any(re.search(pat, sentence, re.I) for pat in patterns):
                continue
            low = sentence.lower()
            if not any(term.lower() in low for term in STRONG_CORE_TERMS):
                continue
            hits += 1
        if hits > best_hits:
            best, best_hits = name, hits
    return best


def guess_category(*texts) -> str:
    blob = " ".join(t for t in texts if t).lower()
    for name, hints in CATEGORY_RULES:
        if any(h in blob for h in hints):
            return name
    return "굿즈"


def keyword_hits(title: str, summary: str):
    blob = (title + " " + summary).lower()
    cores = [t for t in CORE_TERMS if t.lower() in blob]
    signals = [t for t in SIGNAL_TERMS if t.lower() in blob]
    return cores, signals


# ---------------------------------------------------------------------------
# 날짜 해석 / D-N · D-Day · D+N 분류
# ---------------------------------------------------------------------------
REL_DATE_RE = re.compile(r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
MD_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")
SLASH_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)")
# '오는 23일', '이달 5일', '다음 달 3일' 처럼 월이 생략된 표현(출시 문장 옆에 있을 때만 채택)
DAY_ONLY_RE = re.compile(r"(오는|이달|금월|다음\s*달|익월|내달)\s*(\d{1,2})\s*일")
# '23일 재출시', '28일 출시' 처럼 동사가 바로 붙은 경우(과거 표현이 앞에 있으면 제외)
BARE_DAY_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*일\s*(?:에\s*)?(재출시|재입고|재판매|추가\s*판매|출시|발매|론칭|판매\s*시작)"
)
PAST_MARKERS = ["지난", "지난달", "지난주", "작년", "어제", "그제", "이전", "앞서"]
LAUNCH_VERBS = ["출시", "발매", "런칭", "오픈", "판매 시작", "판매 개시", "입고", "공개", "선보"]


def parse_release_date(title: str, summary: str, base: date):
    """제목/요약에서 '출시·발매'와 붙어 있는 날짜만 뽑는다(보도일과 혼동 방지).

    - 4자리 연도가 명시된 날짜는 그대로 신뢰한다.
    - 월/일만 있는 날짜는 기준일에서 ±180일을 넘으면 오파싱으로 보고 버린다.
    """
    text = " ".join([title or "", summary or ""])
    candidates = []

    for m in REL_DATE_RE.finditer(text):
        try:
            value = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        candidates.append((m.start(), m.end(), value, True))
    for m in MD_DATE_RE.finditer(text):
        try:
            candidates.append((m.start(), m.end(), date(base.year, int(m.group(1)), int(m.group(2))), False))
        except ValueError:
            continue
    for m in SLASH_DATE_RE.finditer(text):
        try:
            candidates.append((m.start(), m.end(), date(base.year, int(m.group(1)), int(m.group(2))), False))
        except ValueError:
            continue
    for m in DAY_ONLY_RE.finditer(text):
        word, day = m.group(1), int(m.group(2))
        month, year = base.month, base.year
        if word in ("다음 달", "다음달", "익월", "내달"):
            month += 1
            if month > 12:
                month, year = 1, year + 1
        try:
            candidates.append((m.start(), m.end(), date(year, month, day), False))
        except ValueError:
            continue
    for m in BARE_DAY_RE.finditer(text):
        before = text[max(0, m.start() - 22): m.start()]
        if any(marker in before for marker in PAST_MARKERS):
            continue  # '지난달 28일 출시' 같은 과거 서술은 일정으로 보지 않는다
        day = int(m.group(1))
        month, year = base.month, base.year
        if day < base.day:
            month += 1
            if month > 12:
                month, year = 1, year + 1
        try:
            candidates.append((m.start(), m.end(), date(year, month, day), False))
        except ValueError:
            continue

    best = None
    for start, end, value, explicit_year in candidates:
        window = text[max(0, start - 25): min(len(text), end + 25)]
        if not any(verb in window for verb in LAUNCH_VERBS):
            continue
        if not explicit_year and value < base - timedelta(days=60):
            # 12월 기사에 '1월 5일'처럼 연도가 넘어가는 경우만 다음 해로 보정
            try:
                rolled = value.replace(year=value.year + 1)
            except ValueError:
                continue
            if rolled - base <= timedelta(days=90):
                value = rolled
            else:
                continue
        limit = timedelta(days=180) if explicit_year else timedelta(days=90)
        if abs((value - base).days) > limit.days:
            continue  # 반년(월/일만 있는 날짜는 3개월) 이상 떨어진 날짜는 오파싱으로 간주
        best = value  # 가장 뒤에 나온 날짜를 최신 일정으로 본다
    return best


def classify_phase(base: date, published, release_date, text_blob: str = ""):
    """D-N / D-Day / D+N 분류와 근거(phase_basis)를 함께 돌려준다.

    - 출시일이 파싱되면 그 날짜를 기준으로 분류한다(release).
    - 출시일이 없으면 보도일 기준으로 '발매 후 경과'로만 본다(published).
      보도일만으로 D-Day(오늘 오픈)라고 단정하지 않는다.
    - '오늘 출시/오늘 오픈' 같은 표현이 있으면 D-Day로 올린다.
    """
    same_day_words = ("오늘 출시", "오늘 발매", "오늘 오픈", "금일 출시", "금일 발매", "오늘부터 판매")
    if release_date:
        delta = (release_date - base).days
        basis = "release"
    elif any(w in (text_blob or "") for w in same_day_words):
        delta = 0
        basis = "release"
    elif published:
        delta = (published - base).days
        basis = "published"
    else:
        return "unknown", None, None

    if basis == "published":
        # 보도일만 있을 때는 '발매 후 경과'(D+N)로만 본다. 미래 보도일은 사실상 없음.
        return ("D+N" if delta <= 0 else "D-N"), delta, basis
    if delta > 0:
        return "D-N", delta, basis
    if delta == 0:
        return "D-Day", 0, basis
    return "D+N", delta, basis


def parse_naver_relative(text: str, base: date):
    text = clean_text(text)
    if not text:
        return None
    if "방금" in text or "분 전" in text or "시간 전" in text:
        return base
    m = re.search(r"(\d+)\s*일\s*전", text)
    if m:
        return base - timedelta(days=int(m.group(1)))
    if "어제" in text:
        return base - timedelta(days=1)
    m = REL_DATE_RE.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse_rfc822(value: str):
    if not value:
        return None
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(value).astimezone(TZ).date()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 소스 1: 네이버 뉴스 검색
# ---------------------------------------------------------------------------
NAVER_NEWS_URL = "https://search.naver.com/search.naver?where=news&sort=1&query={q}"


def parse_naver_news(html: str, base: date):
    items = []
    # 네이버 뉴스 탭: <a ... href="원문" ... data-heatmap-target=".tit"><span class="…type-headline1">제목</span></a>
    # (href 속성이 data-heatmap-target 보다 앞에 오므로 앵커 태그를 통째로 잡고 href 를 따로 뽑는다)
    for match in re.finditer(r'<a[^>]+data-heatmap-target="\.tit"[^>]*>', html):
        tag = match.group(0)
        href_m = re.search(r'href="([^"]+)"', tag)
        if not href_m:
            continue
        link = html_lib.unescape(href_m.group(1))
        after = html[match.end(): match.end() + 1500]
        spans = re.findall(r'class="[^"]*sds-comps-text-type-headline1[^"]*"[^>]*>(.*?)</span>', after, re.S)
        title = clean_text(spans[0]) if spans else ""
        if not title:
            continue
        ctx_back = html[max(0, match.start() - 3500): match.start()]
        press = ""
        pm = re.findall(r'sds-comps-profile-info-title-text"[^>]*>.*?>([^<]{2,40})</span>', ctx_back, re.S)
        if pm:
            press = clean_text(pm[-1])
        rel = ""
        tm = re.findall(r'>(방금 전|어제|\d+\s*(?:분|시간|일)\s*전)<', ctx_back)
        if tm:
            rel = tm[-1]
        published = parse_naver_relative(rel, base)
        ctx_fwd = html[match.end(): match.end() + 3000]
        body_m = re.search(r'data-heatmap-target="\.body"[^>]*>(.*?)</a>', ctx_fwd, re.S)
        summary = clean_text(body_m.group(1)) if body_m else ""
        items.append({
            "title": title,
            "link": link,
            "press": press,
            "published": published.isoformat() if published else None,
            "published_raw": rel,
            "summary": summary,
            "kind": "news",
        })
    return items


def fetch_naver_news(ctx, limit: int):
    base = ctx["base_date"]
    collected, http_status, err = [], 200, None
    failed = 0
    for query in NAVER_NEWS_QUERIES:
        url = NAVER_NEWS_URL.format(q=urllib.parse.quote_plus(query))
        status, text, error = http_get(url, timeout=ctx["timeout"])
        http_status = status
        if status != 200 or not text:
            err = error or "HTTP %s" % status
            failed += 1
            continue
        parsed = parse_naver_news(text, base)
        for item in parsed:
            item["query"] = query
        collected.extend(parsed)
    return {
        "source": "naver_news",
        "label": "네이버 뉴스 검색",
        "http_status": http_status,
        "raw_items": collected,
        "error": err,
        "queries_total": len(NAVER_NEWS_QUERIES),
        "queries_failed": failed,
        "endpoint": NAVER_NEWS_URL.format(q="…"),
    }


# ---------------------------------------------------------------------------
# 소스 2: 구글 뉴스 RSS (네이버가 막힐 때 대체 경로)
# ---------------------------------------------------------------------------
GOOGLE_NEWS_URL = "https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q={q}"


def parse_google_rss(xml: str, base: date):
    items = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        title = clean_text(re.search(r"<title>(.*?)</title>", block, re.S).group(1)) if "<title>" in block else ""
        link_m = re.search(r"<link>(.*?)</link>", block, re.S)
        link = html_lib.unescape(link_m.group(1).strip()) if link_m else ""
        pub_m = re.search(r"<pubDate>(.*?)</pubDate>", block, re.S)
        published = parse_rfc822(pub_m.group(1).strip()) if pub_m else None
        src_m = re.search(r"<source[^>]*>(.*?)</source>", block, re.S)
        press = clean_text(src_m.group(1)) if src_m else ""
        desc_m = re.search(r"<description>(.*?)</description>", block, re.S)
        summary = clean_text(desc_m.group(1)) if desc_m else ""
        if title.endswith(" - " + press) and press:
            title = title[: -(len(press) + 3)].strip()
        if not title or not link:
            continue
        items.append({
            "title": title,
            "link": link,
            "press": press,
            "published": published.isoformat() if published else None,
            "published_raw": "",
            "summary": summary,
            "kind": "news",
        })
    return items


def fetch_google_news(ctx, limit: int):
    base = ctx["base_date"]
    collected, http_status, err = [], 200, None
    failed = 0
    for query in GOOGLE_NEWS_QUERIES:
        url = GOOGLE_NEWS_URL.format(q=urllib.parse.quote_plus(query))
        status, text, error = http_get(url, timeout=ctx["timeout"])
        http_status = status
        if status != 200 or not text:
            err = error or "HTTP %s" % status
            failed += 1
            continue
        parsed = parse_google_rss(text, base)
        for item in parsed:
            item["query"] = query
        collected.extend(parsed)
    return {
        "source": "google_news",
        "label": "구글 뉴스 RSS",
        "http_status": http_status,
        "raw_items": collected,
        "error": err,
        "queries_total": len(GOOGLE_NEWS_QUERIES),
        "queries_failed": failed,
        "endpoint": GOOGLE_NEWS_URL.format(q="…"),
    }


# ---------------------------------------------------------------------------
# 소스 3: X (xsearch CLI 서브프로세스)
# ---------------------------------------------------------------
X_MARKER = re.compile(r"<<<EXTERNAL_UNTRUSTED_CONTENT[^>]*>>>|<<<END_EXTERNAL_UNTRUSTED_CONTENT[^>]*>>>")


def parse_x_output(stdout: str, base: date):
    text = X_MARKER.sub("", stdout)
    start = text.find("{")
    if start < 0:
        return []
    try:
        payload, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError:
        return []
    posts = ((payload or {}).get("data") or {}).get("posts") or []
    items = []
    for post in posts:
        body = clean_text(post.get("text", ""))
        if not body:
            continue
        title = body if len(body) <= 70 else body[:68].rstrip() + "…"
        published = None
        raw_time = post.get("time") or ""
        if raw_time:
            try:
                published = datetime.fromisoformat(raw_time.replace("Z", "+00:00")).astimezone(TZ).date()
            except ValueError:
                published = None
        items.append({
            "title": title,
            "link": post.get("url", ""),
            "press": "@" + (post.get("author") or "").lstrip("@"),
            "published": published.isoformat() if published else None,
            "published_raw": raw_time,
            "summary": body,
            "kind": "social",
        })
    return items


def fetch_x(ctx, limit: int):
    query = X_QUERY
    cmd = ["xsearch", query, "--limit", str(max(5, min(limit, 30)))]
    started = time.time()
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=90, check=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except FileNotFoundError:
        return {"source": "x", "label": "X (xsearch)", "http_status": None, "raw_items": [],
                "error": "xsearch CLI 없음", "endpoint": "xsearch", "elapsed_ms": 0}
    except subprocess.TimeoutExpired:
        return {"source": "x", "label": "X (xsearch)", "http_status": None, "raw_items": [],
                "error": "xsearch 타임아웃(90s)", "endpoint": "xsearch",
                "elapsed_ms": int((time.time() - started) * 1000)}
    if proc.returncode != 0:
        return {"source": "x", "label": "X (xsearch)", "http_status": None, "raw_items": [],
                "error": (proc.stderr or proc.stdout or "xsearch 실패").strip()[:300],
                "endpoint": "xsearch", "elapsed_ms": int((time.time() - started) * 1000)}
    items = parse_x_output(proc.stdout, ctx["base_date"])
    return {
        "source": "x",
        "label": "X (xsearch)",
        "http_status": 200 if items else None,
        "raw_items": items,
        "error": None if items else "응답에 게시물 없음",
        "endpoint": "xsearch '" + query + "'",
        "elapsed_ms": int((time.time() - started) * 1000),
    }


# ---------------------------------------------------------------------------
# 소스 4: 네이버 쇼핑 탭 (판매중 상품·가격)
# ---------------------------------------------------------------------------
NAVER_SHOP_URL = "https://search.naver.com/search.naver?where=shopping&query={q}"


def parse_naver_shopping(html_text: str):
    marker = '["shopping"]._INITIAL_STATE='
    pos = html_text.find(marker)
    if pos < 0:
        return []
    start = html_text.find("{", pos)
    if start < 0:
        return []
    try:
        payload, _ = json.JSONDecoder().raw_decode(html_text[start:])
    except json.JSONDecodeError:
        return []
    slots = (((payload.get("initProps") or {}).get("pagedSlot") or [{}])[0].get("slots")) or []
    items = []
    for slot in slots:
        data = slot.get("data") or {}
        name = clean_text(data.get("productName") or "")
        if not name:
            continue
        url = ((data.get("productUrl") or {}).get("pcUrl") or "").strip()
        items.append({
            "title": name,
            "link": url,
            "press": clean_text(data.get("mallName") or ""),
            "published": None,
            "published_raw": "",
            "summary": "",
            # salePrice 는 네이버 쇼핑 노출가. 정가와 다를 수 있어 표시용으로만 쓴다.
            "price_value": data.get("salePrice") or 0,
            "kind": "price",
        })
    return items


def fetch_naver_shopping(ctx, limit: int):
    collected, http_status, err = [], 200, None
    failed = 0
    for query in SHOPPING_QUERIES:
        url = NAVER_SHOP_URL.format(q=urllib.parse.quote_plus(query))
        status, text, error = http_get(url, timeout=ctx["timeout"])
        http_status = status
        if status != 200 or not text:
            err = error or "HTTP %s" % status
            failed += 1
            continue
        parsed = parse_naver_shopping(text)
        for item in parsed:
            item["query"] = query
        collected.extend(parsed)
    return {
        "source": "naver_shopping",
        "label": "네이버 쇼핑 탭",
        "http_status": http_status,
        "raw_items": collected,
        "error": err,
        "queries_total": len(SHOPPING_QUERIES),
        "queries_failed": failed,
        "endpoint": NAVER_SHOP_URL.format(q="…"),
    }


# ---------------------------------------------------------------------------
# 소스 4-B: 판매처 보완 검색 (차단된 판매처의 공개 대체 경로)
# ---------------------------------------------------------------------------

def dedupe_raw(items, seen: set):
    """같은 링크·같은 상품명 중복을 소스 안에서 먼저 정리한다."""
    kept = []
    for item in items:
        key = link_key(item.get("link") or "", item.get("kind") or "") or norm_text(item.get("title") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return kept


def fetch_naver_shopping_stores(ctx, limit: int):
    """네이버 쇼핑에서 판매처명 쿼리로 검색하되, 몰 이름이 해당 판매처인 상품만 남긴다.

    판매처 사이트가 403·404·타임아웃으로 막혀도, 그 판매처의 자사 몰 상품이
    네이버 쇼핑에 노출되면 상품명·가격을 공개 페이지만으로 확보할 수 있다.
    (2026-12-12 실측: 올리브영·다이소몰·무신사·컬리 몰 상품이 노출됨)
    """
    collected, http_status, err = [], 200, None
    failed, total = 0, 0
    seen: set = set()
    for hint, queries in STORE_SHOPPING:
        for query in queries:
            total += 1
            url = NAVER_SHOP_URL.format(q=urllib.parse.quote_plus(query))
            status, text, error = http_get(url, timeout=ctx["timeout"])
            http_status = status
            if status != 200 or not text:
                failed += 1
                err = error or "HTTP %s" % status
                continue
            picked = []
            for item in parse_naver_shopping(text):
                mall_store = store_from_mall(item.get("press"))
                if not mall_store or mall_store != hint:
                    continue  # 재판매상 상품·타 판매처 몰 상품은 버린다
                item["store_hint"] = hint
                item["mall"] = item.get("press")
                item["query"] = query
                picked.append(item)
            collected.extend(dedupe_raw(picked[:limit], seen))
    return {
        "source": "naver_shopping_store",
        "label": "네이버 쇼핑 · 판매처몰",
        "http_status": http_status,
        "raw_items": collected,
        "error": err,
        "queries_total": total,
        "queries_failed": failed,
        "endpoint": NAVER_SHOP_URL.format(q="…") + " (판매처명 쿼리 · 몰명 필터)",
    }


def google_rss_get(url: str, timeout: float, attempts: int = 2):
    """구글 뉴스 RSS 전용 GET — 429(요청 과다)는 잠시 쉬었다 다시 시도한다."""
    status, text, error = 0, "", None
    for attempt in range(attempts):
        status, text, error = http_get(url, timeout=timeout)
        if status != 429:
            break
        if attempt + 1 < attempts:
            time.sleep(4.0 * (attempt + 1))
    return status, text, error


def fetch_google_news_stores(ctx, limit: int):
    """구글 뉴스 RSS 에 판매처별 쿼리 + 기간 필터(when:)를 걸어 판매처 소식을 본다."""
    base = ctx["base_date"]
    collected, http_status, err = [], 200, None
    failed, total = 0, 0
    seen: set = set()
    for hint, gquery, window, _nquery in STORE_NEWS:
        total += 1
        query = "%s %s" % (gquery, window)
        url = GOOGLE_NEWS_URL.format(q=urllib.parse.quote_plus(query))
        status, text, error = google_rss_get(url, ctx["timeout"])
        http_status = status
        if status != 200 or not text:
            failed += 1
            err = error or "HTTP %s" % status
            continue
        picked = []
        for item in parse_google_rss(text, base):
            item["store_hint"] = hint
            item["query"] = query
            picked.append(item)
        # 최신 보도부터 limit 건만(구글 RSS 는 관련도 순으로 오래된 기사도 섞인다)
        picked.sort(key=lambda it: it.get("published") or "", reverse=True)
        collected.extend(dedupe_raw(picked[: max(limit, 10)], seen))
    return {
        "source": "google_news_store",
        "label": "구글 뉴스 · 판매처 쿼리",
        "http_status": http_status,
        "raw_items": collected,
        "error": err,
        "queries_total": total,
        "queries_failed": failed,
        "endpoint": GOOGLE_NEWS_URL.format(q="…") + " (판매처명 + when: 필터)",
    }


def fetch_naver_news_stores(ctx, limit: int):
    """네이버 뉴스 검색에 판매처별 쿼리를 넣어 국내 보도 흐름을 본다."""
    base = ctx["base_date"]
    collected, http_status, err = [], 200, None
    failed, total = 0, 0
    seen: set = set()
    for hint, _gquery, _window, nquery in STORE_NEWS:
        if not nquery:
            continue
        total += 1
        query = nquery
        url = NAVER_NEWS_URL.format(q=urllib.parse.quote_plus(query))
        status, text, error = http_get(url, timeout=ctx["timeout"])
        http_status = status
        if status != 200 or not text:
            failed += 1
            err = error or "HTTP %s" % status
            continue
        picked = []
        for item in parse_naver_news(text, base)[: max(limit, 10)]:
            item["store_hint"] = hint
            item["query"] = query
            picked.append(item)
        collected.extend(dedupe_raw(picked, seen))
    return {
        "source": "naver_news_store",
        "label": "네이버 뉴스 · 판매처 쿼리",
        "http_status": http_status,
        "raw_items": collected,
        "error": err,
        "queries_total": total,
        "queries_failed": failed,
        "endpoint": NAVER_NEWS_URL.format(q="…") + " (판매처명 쿼리)",
    }


# ---------------------------------------------------------------------------
# 소스 5: 판매처 공개 엔드포인트 프로브 (차단 시 graceful skip + 사유 기록)
# ---------------------------------------------------------------------------
RETAIL_PROBES = [
    ("daisomall", "다이소몰 검색",
     "https://www.daisomall.co.kr/ss/search?keyword={q}"),
    ("oliveyoung", "올리브영 검색",
     "https://www.oliveyoung.co.kr/store/search/getSearchMain.do?query={q}"),
    ("seven_eleven", "세븐일레븐",
     "https://www.7-eleven.co.kr/"),
    ("cu", "CU",
     "https://cu.bgfretail.com/"),
    ("musinsa", "무신사 검색 API",
     "https://api.musinsa.com/api2/dp/v1/plp/goods?gf=A&sort=pop_score&keyword={q}&page=1&size=20"),
    ("kream", "KREAM 검색",
     "https://kream.co.kr/search?keyword={q}"),
    ("kurly", "컬리 검색",
     "https://www.kurly.com/search?sword={q}"),
    ("gs25", "GS25",
     "https://www.gs25.com/"),
]


def classify_probe(status: int, size: int, elapsed_ms: int):
    if status == 0:
        return "network_fail", "연결 실패(타임아웃·TLS 차단). 우회하지 않고 스킵."
    if status == 403:
        return "blocked", "봇 차단(403). 로그인/우회 없이 스킵."
    if status == 401:
        return "blocked", "인증 필요(401). 공개 데이터 아님."
    if status == 404:
        return "no_public_endpoint", "공개 검색 엔드포인트 없음(404)."
    if status == 400:
        return "no_public_endpoint", "요청 거부(400) — 공개 API 파라미터 미공개."
    if status >= 500:
        return "server_error", "판매처 서버 오류(%d)." % status
    if status >= 400:
        return "blocked", "요청 거부(%d)." % status
    if size and size < 6000:
        return "partial", "응답은 200이나 SPA 셸 수준(%d bytes) — 서버 렌더 상품 없음." % size
    return "partial", "200 응답이지만 공개 파서 미지원(수동 확인 대상)."


def probe_retail(ctx, limit: int):
    query = "헬로키티"
    results = []
    for key, label, template in RETAIL_PROBES:
        url = template.format(q=urllib.parse.quote_plus(query))
        started = time.time()
        status, text, error = http_get(url, timeout=min(8.0, ctx["timeout"]), retries=0)
        elapsed = int((time.time() - started) * 1000)
        state, note = classify_probe(status, len(text or ""), elapsed)
        results.append({
            "source": key,
            "label": label,
            "state": state,
            "http_status": status,
            "bytes": len(text or ""),
            "note": note if not error else "%s (%s)" % (note, error),
            "endpoint": template.format(q=query),
            "elapsed_ms": elapsed,
        })
    return results


# ---------------------------------------------------------------------------
# 중복 제거
# ---------------------------------------------------------------------------

def build_dedupe_index(data_items):
    ids, links, titles = set(), set(), []
    for item in data_items:
        if item.get("id"):
            ids.add(item["id"])
        if item.get("link"):
            links.add(norm_link(item["link"]))
        for key in ("title", "subtitle"):
            if item.get(key):
                titles.append(norm_text(item[key]))
    return ids, links, titles


def bigrams(value: str):
    text = norm_text(value)
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) > 1 else set()


def title_similarity(a: str, b: str) -> float:
    """문자 bigram Jaccard — 같은 사건을 다르게 쓴 기사 제목을 묶기 위한 값."""
    left, right = bigrams(a), bigrams(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def is_duplicate(cand, ids, links, titles, seen_links, seen_titles):
    if cand["id"] in ids:
        return "id"
    lkey = link_key(cand.get("link", ""), cand.get("source_kind", ""))
    if lkey and (lkey in links or lkey in seen_links):
        return "link"
    title_key = norm_text(cand["title"])
    if not title_key:
        return "empty"
    if title_key in seen_titles or any(title_key == t for t in titles):
        return "title"
    for existing in titles + list(seen_titles):
        if not existing or len(existing) < 8 or len(title_key) < 8:
            continue
        if difflib.SequenceMatcher(None, title_key, existing).ratio() >= 0.88:
            return "title~"
        if title_similarity(title_key, existing) >= 0.40:
            return "title~~"
    return None


def find_owner(cand, kept_by_link, kept_by_title, candidates):
    """중복 후보와 같은 기사로 보는 이미 채택된 후보를 찾는다(링크 → 같은 제목 → 비슷한 제목 순)."""
    lkey = link_key(cand.get("link", ""), cand.get("source_kind", ""))
    if lkey and lkey in kept_by_link:
        return kept_by_link[lkey]
    tkey = norm_text(cand.get("title", ""))
    if tkey and tkey in kept_by_title:
        return kept_by_title[tkey]
    best, best_score = None, 0.0
    for other in candidates:
        score = title_similarity(cand.get("title", ""), other.get("title", ""))
        if score > best_score:
            best, best_score = other, score
    return best if best_score >= 0.40 else None


# ---------------------------------------------------------------------------
# 후보 생성 / 필터
# ---------------------------------------------------------------------------

STRONG_SIGNALS = ["출시", "발매", "신상", "콜라보", "굿즈", "한정", "재입고", "완판",
                  "품절", "팝업", "예약", "판매", "입고", "런칭"]


def to_candidate(raw, source, ctx):
    base = ctx["base_date"]
    title = clean_text(raw.get("title", ""))
    summary = clean_text(raw.get("summary", ""))
    link = (raw.get("link") or "").strip()
    if not title:
        return None, "empty"
    cores, signals = keyword_hits(title, summary)
    if not cores:
        return None, "offtopic"
    if raw.get("kind") == "price":
        blob_strong = (title + " " + summary).lower()
        if not any(t.lower() in blob_strong for t in STRONG_CORE_TERMS):
            return None, "offbrand"  # 동명 패션 브랜드·일반 키티 프린트 상품 제외
    # 관련성: 제목에 캐릭터·브랜드가 있거나, 요약 첫머리에 있고 제목이 신상 신호여야 한다.
    # (본문에 스치듯 언급된 일반 유통·연예 기사를 걸러내기 위한 규칙)
    blob_l = title.lower()
    if not any(t.lower() in blob_l for t in CORE_TERMS):
        head_l = summary[:150].lower()
        if not any(t.lower() in head_l for t in CORE_TERMS):
            return None, "offtopic"
        if not any(s in title for s in STRONG_SIGNALS):
            return None, "offtopic"
    if raw.get("kind") == "news" and not link:
        return None, "no_link"

    published = None
    if raw.get("published"):
        try:
            published = date.fromisoformat(raw["published"])
        except ValueError:
            published = None
    release = parse_release_date(title, summary, base)
    phase, delta, basis = classify_phase(base, published, release, title + " " + summary)

    score = 0
    if any(t in title.lower() for t in ("헬로키티", "hello kitty", "hellokitty", "산리오")):
        score += 3
    score += min(len(cores), 3)
    score += min(len(signals), 4)
    if raw.get("kind") == "news":
        score += 2
    if phase == "D-Day":
        score += 3
    if any(s in (title + summary) for s in LATER_SIGNALS):
        score += 1

    # 판매처 분류: 몰 이름(mall) > 본문에 적힌 판매처명(text) > 검색 쿼리(query)
    #  - 마켓 상품(price)은 '몰 이름'만 믿는다. 재판매상 상품명에 적힌 "올리브영"은 그 판매처 상품이 아니다.
    #  - 뉴스·X 는 제목 → 본문 순으로 판매처명을 찾고, 단서가 없을 때만 쿼리 판매처를 쓴다.
    kind = raw.get("kind")
    mall = raw.get("mall") or ""
    store, store_basis = "", ""
    mall_store = store_from_mall(raw.get("press") if kind == "price" else mall)
    if kind == "price":
        if mall_store:
            store, store_basis = mall_store, "mall"
    else:
        store = guess_store(title, summary, raw.get("press") or "")
        if store:
            store_basis = "text"
        elif mall_store:
            store, store_basis = mall_store, "mall"
        # 단서가 전혀 없으면 판매처를 비워 둔다. 검색 쿼리에 쓴 판매처를 그대로 붙이면
        # 다른 판매처 기사에 엉뚱한 이름이 붙는다(예: '티머니 카드' 기사 → 무신사).
        # 쿼리 판매처는 store_hint 에만 기록하고 허브 표시에는 쓰지 않는다.
    price_value = raw.get("price_value") or 0
    candidate = {
        "id": slug_for(title, base.isoformat()),
        "title": title,
        "subtitle": summary if len(summary) <= 120 else summary[:118].rstrip() + "…",
        "link": link,
        "source": source,
        "source_kind": raw.get("kind", "news"),
        "press": raw.get("press", ""),
        "store": store,
        "store_basis": store_basis,
        "store_hint": raw.get("store_hint", ""),
        "mall": mall or (raw.get("press") if kind == "price" else ""),
        "price": won(price_value),
        "published": published.isoformat() if published else None,
        "published_raw": raw.get("published_raw", ""),
        "release_date": release.isoformat() if release else None,
        "phase": phase,
        "phase_basis": basis,
        "delta_days": delta,
        "signals": signals[:6],
        "core_terms": cores[:4],
        "score": score,
        "query": raw.get("query", ""),
    }
    return candidate, None


def verify_links(candidates, ctx, max_links=25):
    checked = 0
    for cand in candidates:
        if checked >= max_links:
            break
        link = cand.get("link")
        if not link or not link.startswith("http"):
            continue
        status, _, error = http_get(link, timeout=min(10.0, ctx["timeout"]), retries=0)
        cand["link_status"] = status
        cand["link_error"] = error
        checked += 1
    return checked


# ---------------------------------------------------------------------------
# data.json 병합 아이템 변환
# ---------------------------------------------------------------------------

def dday_for(cand, base: date):
    release = cand.get("release_date")
    phase = cand.get("phase")
    if phase == "D-N" and release:
        return {"type": "upcoming", "from": release, "label": "출시"}
    if phase == "D-Day" and release:
        return {"type": "ongoing", "from": release}
    if release:
        return {"type": "ongoing", "from": release}
    if cand.get("published"):
        return {"type": "ongoing", "from": cand["published"]}
    return {}


def to_hub_item(cand, base: date):
    title = cand["title"]
    store = cand.get("store") or "판매처 미확인"
    price = cand.get("price") or ""
    date_iso = cand.get("release_date") or cand.get("published") or base.isoformat()
    try:
        dt = date.fromisoformat(date_iso)
        date_label = dt.strftime("%m.%d") + (" 출시 예정" if cand["phase"] == "D-N" else " 보도")
    except ValueError:
        date_label = date_iso
    phase = cand.get("phase", "unknown")
    badge = {"D-N": "출시 예정", "D-Day": "오늘 오픈", "D+N": "발매 후", "unknown": "자동수집"}[phase]
    coupang_keyword = re.sub(r"\[[^\]]*\]", "", title)
    coupang_keyword = re.sub(r"\s+", " ", coupang_keyword).strip() or title
    tags = [t for t in ["헬로키티", phase] if t] + cand.get("signals", [])[:2]
    source_label = {"news": "보도", "social": "X 게시물", "price": "판매 페이지"}.get(cand["source_kind"], "원문")
    return {
        "id": cand["id"],
        "date": date_iso,
        "date_label": date_label,
        "badge": badge,
        "category": guess_category(title, cand.get("subtitle", ""), store),
        "title": title,
        "subtitle": cand.get("subtitle", ""),
        "store": store,
        "price": price,
        "icon": "🎀",
        "link": cand["link"],
        "link_label": "%s (%s)" % (source_label, cand.get("press") or cand["source"]),
        "coupang_keyword": coupang_keyword,
        "tags": tags,
        # 판매 방식은 원문에서 확인되기 전까지 비워 둔다(허브에서 '판매처 확인'으로 표시됨)
        "sale_method": "",
        "sale_note": "자동 수집 · 판매 방식·가격 검수 필요",
        "channel_type": "both",
        "dday": dday_for(cand, base),
        "price_table": [{
            "name": title,
            "released": date_label.split(" ")[0],
            "price": price or "확인 필요",
            "channel": "",
        }],
        "channels": [{"label": "원문 보기", "url": cand["link"]}],
        "stock_guide": {
            "app": "",
            "steps": [],
            "tip": "",
        },
        "specs": [
            ["출처", "%s · %s" % (cand["source"], cand.get("press") or "-")],
            ["보도일", cand.get("published") or "-"],
            ["확인 상태", "자동 수집 · 검수 전"],
        ],
        "card_slides": [
            {"type": "cover", "layout": "cover", "tag": "헬로키티 · " + phase,
             "title": title[:26], "subtitle": (price or "가격 확인 필요") + " · 검수 전"},
            {"type": "table", "layout": "table", "title": "가격·일정", "note": "검수 전 · " + date_label},
            {"type": "detail", "layout": "detail", "title": "확인된 내용",
             "bullets": [(cand.get("subtitle") or title)[:60], "출처: %s" % (cand.get("press") or cand["source"]),
                         "가격·재고는 원문에서 재확인 필요"]},
            {"type": "guide", "layout": "guide", "title": "검수 후 채울 항목",
             "steps": ["판매처·판매 방식 확인", "가격·재고 확인", "카드 문구 확정"]},
            {"type": "cta", "layout": "cta", "title": "댓글에 [키티] 남겨주세요",
             "body": "재고 조회 링크와 판매처 바로가기를 DM으로 보내드려요 · 프로필 링크 litt.ly/today.kitty.kr"},
        ],
        "note": "자동 수집 항목입니다. 가격·출시일·판매 방식은 원문에서 확인한 뒤 verified=true 로 바꿔 주세요. (수집: %s / %s)"
                % (cand["source"], cand.get("query") or "-"),
        "verified": False,
        "need_review": True,
        "collected": {
            "source": cand["source"],
            "source_kind": cand["source_kind"],
            "query": cand.get("query", ""),
            "phase": phase,
            "published": cand.get("published"),
            "release_date": cand.get("release_date"),
            "phase_basis": cand.get("phase_basis"),
            "score": cand.get("score"),
        },
    }


def validate_data(data):
    problems = []
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return ["items 배열이 비어 있음"]
    seen = set()
    for idx, item in enumerate(items):
        for key in REQUIRED_ITEM_KEYS:
            if not item.get(key):
                problems.append("items[%d] '%s' 누락 (id=%s)" % (idx, key, item.get("id", "?")))
        if not item.get("title"):
            problems.append("items[%d] title 누락" % idx)
        if not isinstance(item.get("price_table", []), list):
            problems.append("items[%d] price_table 형식 오류" % idx)
        if not isinstance(item.get("card_slides", []), list) or not item.get("card_slides"):
            problems.append("items[%d] card_slides 누락" % idx)
        if item.get("id") in seen:
            problems.append("중복 id: %s" % item.get("id"))
        seen.add(item.get("id"))
    return problems


# ---------------------------------------------------------------------------
# daily 초안
# ---------------------------------------------------------------------------

def render_daily(base: date, collected, applied_items):
    lines = []
    lines.append("# %s 헬로키티·산리오 신상 브리핑 (자동 초안)" % base.isoformat())
    lines.append("")
    lines.append("- 생성: `python3 work/hellokitty-hub/collect_news.py` (자동화 스크립트)")
    lines.append("- 생성 시각: %s" % now().strftime("%Y-%m-%d %H:%M"))
    lines.append("- 후보 큐: `collected/%s.json`" % base.isoformat())
    lines.append("- 100% 팩트 원칙: 아래 값은 수집 원문 기준입니다. 가격·재고·출시일은 발행 전 원문에서 한 번 더 확인하세요.")
    lines.append("")

    lines.append("## 0. 소스 상태")
    lines.append("")
    lines.append("| 소스 | 상태 | HTTP | 수집 | 신규 | 비고 |")
    lines.append("|---|---|---|---|---|---|")
    for entry in collected["status_log"]:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            entry.get("label", entry["source"]),
            entry.get("state", "ok"),
            entry.get("http_status") if entry.get("http_status") is not None else "-",
            entry.get("raw_count", 0),
            entry.get("new_count", 0),
            (entry.get("note") or "").replace("|", "/"),
        ))
    lines.append("")

    store_counts = collected.get("counts", {}).get("by_store") or {}
    if store_counts:
        lines.append("## 0-1. 판매처별 신규 후보")
        lines.append("")
        lines.append("| 판매처 | 후보 | 포착 소스 |")
        lines.append("|---|---|---|")
        for name, count in store_counts.items():
            srcs = sorted({c.get("source", "") for c in collected["candidates"]
                           if (c.get("store") or "미확인") == name})
            lines.append("| %s | %d | %s |" % (name, count, ", ".join(srcs)))
        lines.append("")

    buckets = {"D-N": [], "D-Day": [], "D+N": [], "unknown": []}
    for cand in collected["candidates"]:
        buckets.setdefault(cand["phase"], []).append(cand)

    def section(phase, heading, guide):
        rows = buckets.get(phase) or []
        lines.append("## %s %s (%d건)" % (phase, heading, len(rows)))
        lines.append("")
        lines.append("> " + guide)
        lines.append("")
        if not rows:
            lines.append("- 오늘은 해당 단계 신규 후보가 없습니다.")
            lines.append("")
            return
        for cand in rows[:12]:
            price = cand.get("price") or "가격 미확인"
            lines.append("- **%s** — %s · %s · %s" % (
                cand["title"], price, cand.get("release_date") or cand.get("published") or "일자 미확인",
                cand.get("press") or cand["source"]))
            lines.append("  - 링크: %s" % cand["link"])
            if cand.get("subtitle"):
                lines.append("  - 요약: %s" % cand["subtitle"][:160])
        lines.append("")

    section("D-N", "발매 전 (기대감·예약 일정)", "사전예약/응모 일정과 예상 판매처를 정리하고, 오픈 시각을 캡션 첫 줄에 넣습니다.")
    section("D-Day", "발매 당일 (오늘 오픈)", "판매처 직통 링크·정가·선착순 여부를 확정해 카드 2장(가격표)을 먼저 올립니다.")
    section("D+N", "발매 후 (후기·재고)", "실물 후기와 재고 조회 팁을 묶어 저장 유도형 콘텐츠로 만듭니다.")

    lines.append("## 4. data.json 추가 JSON 블록")
    lines.append("")
    if applied_items:
        lines.append("아래 항목은 `--apply` 로 `data.json` 에 병합되었습니다(need_review=true).")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(applied_items, ensure_ascii=False, indent=2))
        lines.append("```")
    else:
        lines.append("병합된 신규 항목이 없습니다. 검수 후 아래 형식으로 직접 추가하거나 `--apply` 로 다시 실행하세요.")
    lines.append("")

    top = (collected["candidates"] or [{}])[0]
    lines.append("## 5. 인스타그램 캡션 초안 (순수 텍스트)")
    lines.append("")
    lines.append("```text")
    lines.append("%s 헬로키티 신상 정리" % base.strftime("%m/%d"))
    lines.append("")
    lines.append("1. %s" % (top.get("title") or "오늘의 신상"))
    lines.append("2. 가격·재고는 2장 가격표와 4장 확인법 참고")
    lines.append("")
    lines.append("댓글에 [키티] 남겨주시면 재고 조회 링크와 판매처 바로가기를 DM으로 보내드려요.")
    lines.append("프로필 링크: litt.ly/today.kitty.kr (판매처 링크 모음)")
    lines.append("제휴·문의: %s" % CONTACT_EMAIL)
    lines.append("")
    lines.append("#헬로키티 #산리오 #신상 #굿즈 #콜라보")
    lines.append("(대가성 고지: 본 게시물은 제휴 링크를 포함할 수 있습니다)")
    lines.append("```")
    lines.append("")

    lines.append("## 6. 네이버 블로그 SEO 원고 틀 (순수 텍스트)")
    lines.append("")
    lines.append("```text")
    lines.append("제목: %s 헬로키티·산리오 신상 총정리 (가격·판매처·재고 확인법)" % base.strftime("%Y년 %m월 %d일"))
    lines.append("")
    lines.append("소제목 1. 오늘 새로 나온 헬로키티 신상")
    lines.append("본문: (위 D-Day/D-N 후보 중 검수 완료 항목 2~3개를 원문 확인 후 서술)")
    lines.append("")
    lines.append("소제목 2. 가격과 판매처 한눈에 보기")
    lines.append("본문: (확인된 가격만 표로 정리. 미확인 가격은 '판매처 문의')")
    lines.append("")
    lines.append("소제목 3. 재고 확인 순서 (헛걸음 줄이기)")
    lines.append("본문: (판매처 앱 재고찾기 → 매장 전화 → 방문 순서로 안내)")
    lines.append("")
    lines.append("태그: 헬로키티신상, 산리오굿즈, 헬로키티가격, 편의점신상, 콜라보굿즈")
    lines.append("```")
    lines.append("")

    lines.append("## 7. 카드 렌더 · 발행 (검수 후)")
    lines.append("")
    top_id = (collected["candidates"] or [{}])[0].get("id")
    lines.append("```bash")
    lines.append("# 1) 카드 5장 JPEG 렌더 (1080x1350)")
    lines.append("python3 work/hellokitty-hub/render_cards.py --id %s --date %s" % (top_id or "<아이템 id>", base.isoformat()))
    lines.append("")
    lines.append("# 2) 5장 + caption.txt 검수 (가격·재고·대가성 고지)")
    lines.append("")
    lines.append("# 3) 발행 전 검증 (아무것도 올라가지 않음)")
    lines.append("python3 work/hellokitty-hub/publish_instagram.py --date %s --check-urls" % base.isoformat())
    lines.append("")
    lines.append("# 4) 강종구 님 승인 후 실제 발행")
    lines.append("python3 work/hellokitty-hub/publish_instagram.py --date %s --live" % base.isoformat())
    lines.append("```")
    lines.append("")
    lines.append("> 발행은 승인 후에만. 루틴은 렌더·검증까지만 하고 멈춘다.")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 메인 파이프라인
# ---------------------------------------------------------------------------

FETCHERS = {
    "naver_news": fetch_naver_news,
    "google_news": fetch_google_news,
    "x": fetch_x,
    "naver_shopping": fetch_naver_shopping,
    "naver_shopping_store": fetch_naver_shopping_stores,
    "google_news_store": fetch_google_news_stores,
    "naver_news_store": fetch_naver_news_stores,
}

# 판매처 보완 소스(쿼리 단위로 상한을 이미 걸었음)
STORE_SOURCES = ("naver_shopping_store", "google_news_store", "naver_news_store")


def run(args):
    started_at = now()
    base = date.fromisoformat(args.date) if args.date else started_at.date()
    ctx = {"base_date": base, "timeout": args.timeout}

    sources = [s.strip() for s in (args.sources or "").split(",") if s.strip()]
    if not sources:
        sources = ["naver_news", "google_news", "x", "naver_shopping"]
        # 판매처 보완 경로(차단된 판매처를 공개 검색으로 우회 수집)
        if not args.no_store_search:
            sources += ["naver_shopping_store", "google_news_store", "naver_news_store"]
        if not args.no_retail:
            sources.append("retail")

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    data_items = data.get("items", [])
    existing_count = len(data_items)
    ids, links, titles = build_dedupe_index(data_items)

    status_log = []
    raw_all = []

    for source in sources:
        if source == "retail":
            probes = probe_retail(ctx, args.limit)
            for probe in probes:
                status_log.append({
                    "source": probe["source"],
                    "label": probe["label"],
                    "state": probe["state"],
                    "http_status": probe["http_status"],
                    "raw_count": 0,
                    "new_count": 0,
                    "note": probe["note"],
                    "endpoint": probe["endpoint"],
                    "elapsed_ms": probe["elapsed_ms"],
                })
            continue

        fetcher = FETCHERS.get(source)
        if fetcher is None:
            status_log.append({"source": source, "label": source, "state": "skipped",
                               "http_status": None, "raw_count": 0, "new_count": 0,
                               "note": "알 수 없는 소스 이름"})
            continue

        began = time.time()
        try:
            result = fetcher(ctx, args.limit)
        except Exception as exc:  # noqa: BLE001 - 한 소스 실패가 전체를 막지 않게
            status_log.append({
                "source": source, "label": source, "state": "error",
                "http_status": None, "raw_count": 0, "new_count": 0,
                "note": "%s: %s" % (type(exc).__name__, exc),
                "elapsed_ms": int((time.time() - began) * 1000),
            })
            continue

        raw_items = result.get("raw_items") or []
        state = "ok"
        note = result.get("error") or ""
        q_total, q_failed = result.get("queries_total"), result.get("queries_failed") or 0
        if q_total and q_failed:
            note = ("쿼리 %d/%d 실패" % (q_failed, q_total)) + ((" · " + note) if note else "")
        if result.get("http_status") in (403, 401):
            state = "blocked"
        elif q_total and q_failed >= q_total and not raw_items:
            state = "error"
        elif result.get("http_status") in (0, None) and not raw_items:
            state = "network_fail" if result.get("http_status") == 0 else "empty"
            if source == "x":
                state = "error" if result.get("error") else "empty"
        elif not raw_items:
            state = "empty"
        status_log.append({
            "source": source,
            "label": result.get("label", source),
            "state": state,
            "http_status": result.get("http_status"),
            "raw_count": len(raw_items),
            "new_count": 0,
            "note": note,
            "queries": ("%d/%d" % (q_total - q_failed, q_total)) if q_total else None,
            "endpoint": result.get("endpoint"),
            "elapsed_ms": result.get("elapsed_ms") or int((time.time() - began) * 1000),
        })
        # 기존 소스는 종전과 같은 상한(limit×3)을 유지해 결과가 갑자기 늘지 않게 한다.
        # 판매처 보완 소스는 쿼리 단위 상한을 이미 걸었으므로 그대로 통과시킨다
        # (여기서 또 자르면 뒤쪽 판매처 쿼리인 CU·GS25·KREAM 결과가 통째로 날아간다).
        if source in STORE_SOURCES:
            selected = raw_items
        else:
            selected = raw_items[: max(args.limit * 3, args.limit)]
        for raw in selected:
            raw["_source"] = source
            raw_all.append(raw)

    # 후보 변환 + 중복 제거
    #  → 중복이 겹칠 때 '출시일이 파싱되는 후보'가 살아남도록 먼저 그쪽을 통과시킨다.
    converted = []
    duplicates, offtopic = {}, 0
    for raw in raw_all:
        source = raw.get("_source", "?")
        try:
            cand, reason = to_candidate(raw, source, ctx)
        except Exception:  # noqa: BLE001
            offtopic += 1
            continue
        if cand is None:
            offtopic += 1
            continue
        cand["source"] = source
        converted.append(cand)

    converted.sort(key=lambda c: (c.get("release_date") is None, not c.get("store"), -c["score"]))

    candidates, seen_links, seen_titles = [], set(), set()
    # 중복으로 밀린 후보가 판매처 정보를 갖고 있으면, 이미 채택된 같은 기사에 판매처만 보탠다.
    # (일반 뉴스 쿼리가 먼저 집은 기사를 판매처 쿼리 결과가 보강하는 경우)
    kept_by_link, kept_by_title = {}, {}
    for cand in converted:
        if args.keep_duplicates:
            candidates.append(cand)
            continue
        dup = is_duplicate(cand, ids, links, titles, seen_links, seen_titles)
        if dup:
            if cand.get("store"):
                owner = find_owner(cand, kept_by_link, kept_by_title, candidates)
                if owner is not None and not owner.get("store"):
                    owner["store"] = cand["store"]
                    owner["store_basis"] = cand["store_basis"]
                    owner["store_hint"] = owner.get("store_hint") or cand.get("store_hint", "")
                    if cand.get("store_basis") == "mall":
                        owner["mall"] = cand.get("mall") or owner.get("mall", "")
            duplicates[dup] = duplicates.get(dup, 0) + 1
            continue
        lkey = link_key(cand.get("link", ""), cand.get("source_kind", ""))
        seen_links.add(lkey)
        seen_titles.add(norm_text(cand["title"]))
        if lkey:
            kept_by_link.setdefault(lkey, cand)
        kept_by_title.setdefault(norm_text(cand["title"]), cand)
        candidates.append(cand)

    # 단계(D-Day → D-N → D+N → 미분류) 우선, 같은 단계 안에서는 점수 내림차순·최신 보도 순
    candidates.sort(key=lambda c: (PHASE_ORDER.get(c["phase"], 9), -c["score"],
                                   c.get("published") or "", c.get("release_date") or ""))

    if args.check_links and candidates:
        verify_links(candidates, ctx)

    # 소스별 신규 건수 집계
    per_source_new = {}
    for cand in candidates:
        per_source_new[cand["source"]] = per_source_new.get(cand["source"], 0) + 1
    for entry in status_log:
        entry["new_count"] = per_source_new.get(entry["source"], 0)

    by_phase = {"D-N": 0, "D-Day": 0, "D+N": 0, "unknown": 0}
    for cand in candidates:
        by_phase[cand["phase"]] = by_phase.get(cand["phase"], 0) + 1

    # 판매처별 신규 후보 건수(브리핑·비교용)
    by_store = {}
    for cand in candidates:
        key = cand.get("store") or "미확인"
        by_store[key] = by_store.get(key, 0) + 1
    by_store = dict(sorted(by_store.items(), key=lambda kv: -kv[1]))

    COLLECTED_DIR.mkdir(parents=True, exist_ok=True)
    collected = {
        "date": base.isoformat(),
        "generated_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "generator": "collect_news.py",
        "queries": {
            "naver_news": NAVER_NEWS_QUERIES,
            "google_news": GOOGLE_NEWS_QUERIES,
            "x": [X_QUERY],
            "naver_shopping": SHOPPING_QUERIES,
            "naver_shopping_store": {hint: qs for hint, qs in STORE_SHOPPING},
            "google_news_store": ["%s %s" % (g, w) for _h, g, w, _n in STORE_NEWS],
            "naver_news_store": [n for _h, _g, _w, n in STORE_NEWS if n],
        },
        "existing_items": existing_count,
        "counts": {
            "raw": len(raw_all),
            "kept": len(candidates),
            "duplicates": sum(duplicates.values()),
            "duplicate_breakdown": duplicates,
            "offtopic": offtopic,
            "by_phase": by_phase,
            "by_store": by_store,
        },
        "status_log": status_log,
        "candidates": candidates,
    }
    collected_path = COLLECTED_DIR / ("%s.json" % base.isoformat())
    collected_path.write_text(json.dumps(collected, ensure_ascii=False, indent=2), encoding="utf-8")

    applied_items = []
    build_result = None
    if args.apply or args.daily:
        if args.apply:
            applied_items, build_result, merge_error = merge_into_data(
                collected, data, base, args.max_apply)
            if merge_error:
                print("[!] 병합 중단: %s" % merge_error, file=sys.stderr)
        daily_text = render_daily(base, collected, applied_items)
        DAILY_DIR.mkdir(parents=True, exist_ok=True)
        daily_path = DAILY_DIR / ("%s.md" % base.isoformat())
        daily_path.write_text(daily_text, encoding="utf-8")
    else:
        daily_path = None

    if not args.quiet:
        print_summary(collected, collected_path, applied_items, build_result,
                      daily_path if (args.apply or args.daily) else None)

    if not raw_all and all(e["state"] not in ("ok",) for e in status_log if e["source"] in FETCHERS):
        return 2
    return 0


def merge_eligible(cand):
    """자동 병합 최소 기준: 보도 기사 + 제목에 캐릭터·브랜드 + 제목에 신상/발매 신호.

    본문에만 스치듯 언급된 유통·연예 기사가 허브에 들어가지 않게 한다.
    (후보 큐에는 남기고, 사람이 보고 --apply 하거나 직접 추가한다)
    """
    if cand.get("source_kind") != "news":
        return False
    title = (cand.get("title") or "").lower()
    if not any(t.lower() in title for t in CORE_TERMS):
        return False
    if not any(s in title for s in STRONG_SIGNALS):
        return False
    return bool(cand.get("link"))


def merge_into_data(collected, data, base, max_apply):
    """수집 후보 중 '보도 기사(source_kind=news)'만 허브 항목으로 병합한다.

    - X 게시물(social)·마켓 상품(price)은 후보 큐에만 남기고 자동 병합하지 않는다.
      (상품명·가격은 사실이어도 '신상 허브' 항목이 되기 전에 사람이 판단해야 한다)
    - 병합 항목은 need_review=true / verified=false 로 표시된다.
    """
    new_items = []
    skipped = {"social": 0, "price": 0, "not_product": 0, "same_store": 0}
    used_stores = set()
    for cand in collected["candidates"]:
        if len(new_items) >= max_apply:
            break
        kind = cand.get("source_kind")
        if kind in ("social", "price"):
            skipped[kind] = skipped[kind] + 1
            continue
        if not merge_eligible(cand):
            skipped["not_product"] = skipped["not_product"] + 1
            continue
        store = cand.get("store") or ""
        if store and store in used_stores:
            # 같은 판매처의 같은 보도 묶음은 대표 1건만 올린다(기사만 다른 중복 방지)
            skipped["same_store"] = skipped["same_store"] + 1
            continue
        try:
            item = to_hub_item(cand, base)
        except Exception:  # noqa: BLE001
            continue
        if store:
            used_stores.add(store)
        new_items.append(item)

    if not new_items:
        return [], None, None

    existing_ids = {item.get("id") for item in data["items"]}
    for item in new_items:
        while item["id"] in existing_ids:
            item["id"] = item["id"] + "x"
        existing_ids.add(item["id"])

    before = len(data["items"])
    candidate_data = dict(data)
    candidate_data["items"] = new_items + data["items"]
    candidate_data["updated"] = base.isoformat()
    problems = validate_data(candidate_data)
    if problems:
        return [], None, "; ".join(problems[:5])

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUP_DIR / ("data-%s.json" % now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DATA_PATH, backup_path)

    DATA_PATH.write_text(json.dumps(candidate_data, ensure_ascii=False, indent=2), encoding="utf-8")

    build_result = {"ok": False, "stdout": "", "stderr": ""}
    try:
        proc = subprocess.run([sys.executable, str(BUILD_PY)], cwd=str(HERE),
                              capture_output=True, text=True, timeout=120, check=False)
        build_result = {"ok": proc.returncode == 0,
                        "stdout": (proc.stdout or "").strip(),
                        "stderr": (proc.stderr or "").strip()}
    except Exception as exc:  # noqa: BLE001
        build_result = {"ok": False, "stdout": "", "stderr": "%s: %s" % (type(exc).__name__, exc)}

    data["items"] = candidate_data["items"]
    data["updated"] = candidate_data["updated"]
    build_result["before"] = before
    build_result["added"] = len(new_items)
    build_result["backup"] = str(backup_path.relative_to(HERE))
    build_result["skipped"] = skipped
    return new_items, build_result, None


def print_summary(collected, collected_path, applied_items, build_result, daily_path):
    print("=" * 78)
    print("헬로키티 신상 수집 · %s" % collected["date"])
    print("=" * 78)
    print("%-16s %-8s %-6s %-5s %-5s %s" % ("소스", "상태", "HTTP", "수집", "신규", "비고"))
    print("-" * 78)
    for entry in collected["status_log"]:
        print("%-16s %-8s %-6s %-5s %-5s %s" % (
            entry.get("label", entry["source"])[:16],
            entry.get("state", "ok"),
            entry.get("http_status") if entry.get("http_status") is not None else "-",
            entry.get("raw_count", 0),
            entry.get("new_count", 0),
            (entry.get("note") or "")[:60],
        ))
    counts = collected["counts"]
    print("-" * 78)
    print("원본 %d건 → 중복 %d건 제외, 무관 %d건 제외 → 후보 %d건" % (
        counts["raw"], counts["duplicates"], counts["offtopic"], counts["kept"]))
    print("단계: D-N %d · D-Day %d · D+N %d · 미분류 %d" % (
        counts["by_phase"].get("D-N", 0), counts["by_phase"].get("D-Day", 0),
        counts["by_phase"].get("D+N", 0), counts["by_phase"].get("unknown", 0)))
    store_counts = counts.get("by_store") or {}
    if store_counts:
        print("판매처: " + " · ".join("%s %d" % (k, v) for k, v in store_counts.items()))
    print("후보 큐: %s" % collected_path.relative_to(HERE))
    if applied_items:
        print("병합: %d건 → data.json (need_review=true)" % len(applied_items))
    if build_result:
        state = "성공" if build_result.get("ok") else "실패"
        print("build.py: %s · %d건 → %d건 · 백업 %s" % (
            state, build_result.get("before", 0),
            build_result.get("before", 0) + build_result.get("added", 0),
            build_result.get("backup", "-")))
        skipped = build_result.get("skipped") or {}
        if any(skipped.values()):
            print("  자동 병합 제외: X게시물 %d · 마켓상품 %d · 상품성 판단보류 %d · 같은 판매처 중복 %d" % (
                skipped.get("social", 0), skipped.get("price", 0),
                skipped.get("not_product", 0), skipped.get("same_store", 0)))
        if not build_result.get("ok"):
            print("  [stderr] %s" % (build_result.get("stderr") or "")[:300])
    if daily_path:
        print("daily 초안: %s" % daily_path.relative_to(HERE))
    print("=" * 78)


def main():
    parser = argparse.ArgumentParser(description="헬로키티·산리오 신상 자동 수집 파이프라인")
    parser.add_argument("--apply", action="store_true", help="신규 항목을 data.json 에 병합하고 build.py·daily 초안까지 실행")
    parser.add_argument("--dry-run", action="store_true", help="수집만 수행(기본 동작과 동일). data.json 은 건드리지 않음")
    parser.add_argument("--daily", action="store_true", help="병합 없이 daily 초안만 생성")
    parser.add_argument("--date", help="기준일 YYYY-MM-DD (기본: 오늘)")
    parser.add_argument("--sources", help="쉼표 구분 소스 목록 "
                                          "(naver_news,google_news,x,naver_shopping,"
                                          "naver_shopping_store,google_news_store,naver_news_store,retail)")
    parser.add_argument("--limit", type=int, default=20, help="소스별 최대 수집 건수")
    parser.add_argument("--max-apply", type=int, default=8, help="--apply 시 최대 병합 건수")
    parser.add_argument("--no-retail", action="store_true", help="판매처 프로브 생략")
    parser.add_argument("--no-store-search", action="store_true",
                        help="판매처 보완 검색(naver_shopping_store·google_news_store·naver_news_store) 생략")
    parser.add_argument("--check-links", action="store_true", help="후보 링크 HTTP 상태 확인")
    parser.add_argument("--keep-duplicates", action="store_true", help="중복 제거 끄기(디버깅)")
    parser.add_argument("--timeout", type=float, default=15.0, help="HTTP 타임아웃(초)")
    parser.add_argument("--quiet", action="store_true", help="요약 출력 생략")
    args = parser.parse_args()

    try:
        return run(args)
    except KeyboardInterrupt:
        print("\n[!] 중단됨", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
