#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
검수 후 원클릭 발행 — 인스타그램 캐러셀 (Instagram Graph API)
==============================================================
render_cards.py 가 만든 5장 JPEG(assets/cards/YYYY-MM-DD/1~5.jpg)를
공개 HTTPS URL 로 올려 **캐러셀 1건**으로 발행한다.

    자식 컨테이너 5개 생성 → 전부 FINISHED 확인 → CAROUSEL 컨테이너 생성
    → 상태 폴링 → media_publish → permalink 확인

Instagram 요구사항(중요)
- 이미지는 **공개 HTTPS JPEG URL** 이어야 한다(PNG 불가, 로컬 파일 업로드 불가).
  → GitHub Pages(또는 Cloudflare Pages)에 저장소를 배포한 뒤 그 URL 을 쓴다.
- 캐러셀은 2~10장, 정사각~4:5 비율(1080×1350 = 4:5 OK).
- 프로페셔널(비즈니스/크리에이터) 계정 + 연결된 페이스북 페이지 필요.

사용법
------
    python3 publish_instagram.py --date 2026-12-12                # 검증만(dry-run, 기본)
    python3 publish_instagram.py --date 2026-12-12 --check-urls   # URL 실제 접근까지 확인
    GITHUB_PAGES_BASE_URL=https://<id>.github.io/<repo> \\
    IG_USER_ID=1784... IG_ACCESS_TOKEN=EAAG... \\
    python3 publish_instagram.py --date 2026-12-12 --live         # 실제 발행

옵션
----
    --date YYYY-MM-DD     assets/cards/<date>/ 를 발행 대상으로 지정
    --assets DIR          기준 폴더 (기본: assets/cards)
    --caption-file PATH   캡션 파일 (기본: <카드폴더>/caption.txt, 없으면 meta.json 의 caption)
    --base-url URL        공개 URL 베이스 (기본: GITHUB_PAGES_BASE_URL)
    --check-urls          각 이미지 URL 을 HEAD 로 확인(200 + image/*)
    --live                실제 발행(없으면 dry-run)
    --mode instagram|buffer  발행 경로 (기본: instagram)
    --graph-version VER   Graph API 버전 (기본: v21.0)
    --json                결과를 JSON 한 줄로 출력

환경변수
--------
    IG_USER_ID, IG_ACCESS_TOKEN, GITHUB_PAGES_BASE_URL, GRAPH_API_VERSION,
    BUFFER_ACCESS_TOKEN, BUFFER_CHANNEL_ID
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
TZ = ZoneInfo("Asia/Seoul")
GRAPH_ROOT = "https://graph.facebook.com"
BUFFER_URL = "https://api.buffer.com"

DISCLOSURE_HINTS = ("제휴", "수수료", "대가성", "광고", "어필리에이트")
MAX_CAPTION = 2200
MAX_HASHTAGS = 30

BUFFER_MUTATION = """
mutation($input: CreatePostInput!) {
  createPost(input: $input) {
    ... on PostActionSuccess { post { id status dueAt sentAt text channelId channelService shareMode } }
    ... on InvalidInputError { message }
    ... on LimitReachedError { message }
    ... on NotFoundError { message }
    ... on UnauthorizedError { message }
    ... on UnexpectedError { message }
    ... on RestProxyError { message }
  }
}
"""


# ---------------------------------------------------------------------------
# 공통
# ---------------------------------------------------------------------------
def http_json(method: str, url: str, data: dict | None = None, timeout: float = 60.0):
    body = None
    headers = {}
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw[:800]}
        return exc.code, payload
    except Exception as exc:  # noqa: BLE001
        return 0, {"error": {"message": "%s: %s" % (type(exc).__name__, exc)}}


def head_url(url: str, timeout: float = 20.0):
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "hellokitty-hub/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            length = resp.headers.get("Content-Length", "?")
            resp.read(2048)  # 헤더만 보면 되는 경우가 많지만 일부 CDN 은 본문을 요구한다
            return {"ok": resp.status == 200, "status": resp.status,
                    "content_type": ctype, "bytes": length}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "content_type": "", "bytes": "0"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "content_type": "", "error": "%s: %s" % (type(exc).__name__, exc)}


# ---------------------------------------------------------------------------
# 준비물 점검
# ---------------------------------------------------------------------------
def load_card_set(assets_root: pathlib.Path, date_str: str):
    card_dir = assets_root / date_str
    if not card_dir.exists():
        raise SystemExit("[x] 카드 폴더 없음: %s\n    먼저 render_cards.py --date %s 를 실행하세요."
                         % (card_dir, date_str))
    images = [card_dir / ("%d.jpg" % i) for i in range(1, 6)]
    missing = [str(p) for p in images if not p.exists()]
    if missing:
        raise SystemExit("[x] 카드 파일 누락: %s" % ", ".join(missing))
    for path in images:
        with open(path, "rb") as fp:
            if fp.read(2) != b"\xff\xd8":
                raise SystemExit("[x] JPEG 가 아님: %s" % path)
    meta_path = card_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return card_dir, images, meta


def resolve_caption(card_dir: pathlib.Path, meta: dict, caption_file: str | None):
    if caption_file:
        path = pathlib.Path(caption_file)
        if not path.exists():
            raise SystemExit("[x] 캡션 파일 없음: %s" % path)
        return path.read_text(encoding="utf-8").strip(), str(path)
    default = card_dir / "caption.txt"
    if default.exists():
        return default.read_text(encoding="utf-8").strip(), str(default)
    if meta.get("caption"):
        return str(meta["caption"]).strip(), "meta.json"
    return "", ""


def build_image_urls(base_url: str, hub_root: pathlib.Path, date_str: str):
    base = (base_url or "").rstrip("/")
    rel = "assets/cards/%s" % date_str
    return ["%s/%s/%d.jpg" % (base, rel, i) if base else "/%s/%d.jpg" % (rel, i) for i in range(1, 6)]


def validate(caption: str, urls, base_url: str):
    problems, notes = [], []

    if not base_url:
        problems.append("공개 URL 베이스가 없습니다. --base-url 또는 GITHUB_PAGES_BASE_URL 을 설정하세요.")
    elif not base_url.startswith("https://"):
        problems.append("Instagram 은 HTTPS URL 만 받습니다: %s" % base_url)

    for url in urls:
        if not url.lower().endswith(".jpg"):
            problems.append("JPEG(.jpg) URL 이 아닙니다: %s" % url)

    if not caption:
        problems.append("캡션이 비어 있습니다.")
    else:
        if len(caption) > MAX_CAPTION:
            problems.append("캡션이 %d자(최대 %d자)" % (len(caption), MAX_CAPTION))
        tags = [w for w in caption.split() if w.startswith("#")]
        if len(tags) > MAX_HASHTAGS:
            problems.append("해시태그 %d개(최대 %d개)" % (len(tags), MAX_HASHTAGS))
        if not any(hint in caption for hint in DISCLOSURE_HINTS):
            problems.append("대가성(제휴) 고지 문구가 없습니다. 공정위 기준상 필수입니다.")
        else:
            notes.append("대가성 고지 문구 확인됨")

    return problems, notes


# ---------------------------------------------------------------------------
# Instagram Graph API
# ---------------------------------------------------------------------------
def graph_media_create(ig_user: str, token: str, version: str, params: dict):
    url = "%s/%s/%s/media" % (GRAPH_ROOT, version, ig_user)
    payload = dict(params)
    payload["access_token"] = token
    return http_json("POST", url, payload)


def graph_status(container_id: str, token: str, version: str):
    url = "%s/%s/%s?fields=status_code,status" % (GRAPH_ROOT, version, container_id)
    url += "&access_token=" + urllib.parse.quote(token)
    return http_json("GET", url)


def wait_finished(container_id: str, token: str, version: str, timeout_s: int = 300, interval: int = 5):
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        status, payload = graph_status(container_id, token, version)
        if status == 200:
            last = payload.get("status_code")
            if last == "FINISHED":
                return True, last, payload
            if last in ("ERROR", "EXPIRED"):
                return False, last, payload
        time.sleep(interval)
    return False, last, {"note": "타임아웃"}


def publish_instagram(args, images, urls, caption):
    ig_user = os.environ.get("IG_USER_ID", "").strip()
    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    version = args.graph_version or os.environ.get("GRAPH_API_VERSION", "v21.0")
    if not ig_user or not token:
        raise SystemExit("[x] IG_USER_ID / IG_ACCESS_TOKEN 환경변수가 필요합니다(--dry-run 으로 먼저 확인).")

    log = {"mode": "instagram", "started_at": datetime.now(TZ).isoformat(), "children": []}
    children = []
    for idx, url in enumerate(urls, 1):
        status, payload = graph_media_create(ig_user, token, version,
                                             {"image_url": url, "is_carousel_item": "true"})
        if status != 200 or "id" not in payload:
            log["error"] = payload
            raise SystemExit("[x] 자식 컨테이너 %d 생성 실패 (HTTP %s): %s"
                             % (idx, status, json.dumps(payload, ensure_ascii=False)))
        children.append(payload["id"])
        log["children"].append({"index": idx, "url": url, "container_id": payload["id"]})
        print("  · 자식 컨테이너 %d/%d  id=%s" % (idx, len(urls), payload["id"]))

    for child in children:
        ok, status_code, payload = wait_finished(child, token, version)
        if not ok:
            log["error"] = {"child": child, "status": status_code, "payload": payload}
            raise SystemExit("[x] 컨테이너 준비 실패 id=%s status=%s %s"
                             % (child, status_code, json.dumps(payload, ensure_ascii=False)))

    status, payload = graph_media_create(ig_user, token, version, {
        "media_type": "CAROUSEL",
        "children": ",".join(children),
        "caption": caption,
    })
    if status != 200 or "id" not in payload:
        log["error"] = payload
        raise SystemExit("[x] 캐러셀 컨테이너 생성 실패 (HTTP %s): %s"
                         % (status, json.dumps(payload, ensure_ascii=False)))
    carousel_id = payload["id"]
    log["carousel_id"] = carousel_id
    print("  · 캐러셀 컨테이너 id=%s" % carousel_id)

    ok, status_code, payload = wait_finished(carousel_id, token, version)
    if not ok:
        log["error"] = {"carousel": carousel_id, "status": status_code, "payload": payload}
        raise SystemExit("[x] 캐러셀 준비 실패 status=%s %s" % (status_code, json.dumps(payload, ensure_ascii=False)))

    url = "%s/%s/%s/media_publish" % (GRAPH_ROOT, version, ig_user)
    status, payload = http_json("POST", url, {"creation_id": carousel_id, "access_token": token})
    if status != 200 or "id" not in payload:
        log["error"] = payload
        raise SystemExit("[x] 발행 실패 (HTTP %s): %s" % (status, json.dumps(payload, ensure_ascii=False)))

    media_id = payload["id"]
    log["media_id"] = media_id
    status, info = http_json("GET", "%s/%s/%s?fields=permalink,timestamp&access_token=%s"
                             % (GRAPH_ROOT, version, media_id, urllib.parse.quote(token)))
    if status == 200:
        log.update({"permalink": info.get("permalink"), "timestamp": info.get("timestamp")})
    log["finished_at"] = datetime.now(TZ).isoformat()
    log["ok"] = True
    print("  · 발행 완료 media_id=%s permalink=%s" % (media_id, log.get("permalink")))
    return log


def publish_buffer(args, urls, caption):
    token = os.environ.get("BUFFER_ACCESS_TOKEN", "").strip()
    channel = os.environ.get("BUFFER_CHANNEL_ID", "").strip()
    if not token or not channel:
        raise SystemExit("[x] BUFFER_ACCESS_TOKEN / BUFFER_CHANNEL_ID 환경변수가 필요합니다.")
    payload = {
        "channelId": channel,
        "text": caption,
        "schedulingType": "automatic",
        "mode": "shareNow",
        "assets": [{"image": {"url": u}} for u in urls],
        "needsApproval": False,
    }
    body = json.dumps({"query": BUFFER_MUTATION, "variables": {"input": payload}}).encode()
    req = urllib.request.Request(BUFFER_URL, data=body, method="POST",
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        result = json.loads(resp.read().decode())
    return {"mode": "buffer", "request": payload, "response": result,
            "ok": not bool(result.get("errors"))}


# ---------------------------------------------------------------------------
# dry-run 미리보기
# ---------------------------------------------------------------------------
def preview(args, images, urls, caption, meta, caption_source):
    version = args.graph_version or os.environ.get("GRAPH_API_VERSION", "v21.0")
    ig_user = os.environ.get("IG_USER_ID") or "{IG_USER_ID}"
    token = os.environ.get("IG_ACCESS_TOKEN")
    problems, notes = validate(caption, urls, args.base_url)

    requests = []
    for idx, url in enumerate(urls, 1):
        requests.append({
            "step": "child_%d" % idx,
            "method": "POST",
            "endpoint": "%s/%s/%s/media" % (GRAPH_ROOT, version, ig_user),
            "payload": {"image_url": url, "is_carousel_item": "true", "access_token": "***"},
        })
    requests.append({
        "step": "carousel",
        "method": "POST",
        "endpoint": "%s/%s/%s/media" % (GRAPH_ROOT, version, ig_user),
        "payload": {"media_type": "CAROUSEL", "children": "{child_ids 5개}", "caption": caption,
                    "access_token": "***"},
    })
    requests.append({
        "step": "publish",
        "method": "POST",
        "endpoint": "%s/%s/%s/media_publish" % (GRAPH_ROOT, version, ig_user),
        "payload": {"creation_id": "{carousel_id}", "access_token": "***"},
    })

    url_checks = []
    if args.check_urls:
        for url in urls:
            url_checks.append({"url": url, **head_url(url)})
        bad = [c for c in url_checks if not c.get("ok")]
        if bad:
            problems.append("이미지 URL 접속 실패 %d/%d건 — GitHub Pages 배포 전이거나 경로가 틀렸습니다."
                            % (len(bad), len(url_checks)))
        elif not any("image" in (c.get("content_type") or "") for c in url_checks):
            problems.append("URL 은 열리지만 Content-Type 이 이미지가 아닙니다.")
        else:
            notes.append("이미지 URL 5개 모두 200 + image/* 응답")

    result = {
        "dry_run": True,
        "mode": args.mode,
        "date": args.date,
        "item_id": meta.get("item_id"),
        "title": meta.get("title"),
        "handle": meta.get("handle"),
        "caption_source": caption_source,
        "caption_chars": len(caption),
        "hashtags": len([w for w in caption.split() if w.startswith("#")]),
        "disclosure_ok": not any("대가성" in p for p in problems),
        "images": [{"file": str(p), "bytes": p.stat().st_size} for p in images],
        "image_urls": urls,
        "url_checks": url_checks,
        "requests": requests,
        "env": {
            "IG_USER_ID": bool(os.environ.get("IG_USER_ID")),
            "IG_ACCESS_TOKEN": bool(token),
            "GITHUB_PAGES_BASE_URL": os.environ.get("GITHUB_PAGES_BASE_URL", ""),
            "BUFFER_ACCESS_TOKEN": bool(os.environ.get("BUFFER_ACCESS_TOKEN")),
            "BUFFER_CHANNEL_ID": bool(os.environ.get("BUFFER_CHANNEL_ID")),
        },
        "problems": problems,
        "notes": notes,
        "ready": not problems,
    }
    if args.mode == "buffer":
        result["buffer_payload"] = {
            "query": "mutation CreatePost(input: CreatePostInput!)",
            "variables": {"input": {
                "channelId": os.environ.get("BUFFER_CHANNEL_ID") or "{BUFFER_CHANNEL_ID}",
                "text": caption,
                "schedulingType": "automatic",
                "mode": "shareNow",
                "assets": [{"image": {"url": u}} for u in urls],
            }},
            "note": "Buffer API 는 인스타그램 캐러셀 지원 스키마가 계정에 따라 다릅니다. 실발행 전 API 문서 확인 필요.",
        }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="헬로키티 카드 5장 → 인스타그램 캐러셀 발행")
    parser.add_argument("--date", help="assets/cards/<date> (기본: 오늘)")
    parser.add_argument("--assets", default=str(HERE / "assets" / "cards"))
    parser.add_argument("--caption-file")
    parser.add_argument("--base-url", default=os.environ.get("GITHUB_PAGES_BASE_URL", ""))
    parser.add_argument("--check-urls", action="store_true")
    parser.add_argument("--live", action="store_true", help="실제 발행(없으면 dry-run)")
    parser.add_argument("--mode", default="instagram", choices=["instagram", "buffer"])
    parser.add_argument("--graph-version", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    args.date = args.date or datetime.now(TZ).date().isoformat()
    assets_root = pathlib.Path(args.assets)
    card_dir, images, meta = load_card_set(assets_root, args.date)
    caption, caption_source = resolve_caption(card_dir, meta, args.caption_file)
    urls = build_image_urls(args.base_url, HERE, args.date)

    if args.mode == "instagram" and not args.live:
        result = preview(args, images, urls, caption, meta, caption_source)
        out = card_dir / "publish-preview.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print("=" * 76)
            print("인스타그램 캐러셀 발행 · DRY-RUN · %s" % args.date)
            print("=" * 76)
            print("아이템      : %s (%s)" % (result["item_id"], result["title"]))
            print("핸들        : %s" % result["handle"])
            print("이미지      : 5장 (1080×1350 JPEG)")
            for idx, url in enumerate(urls, 1):
                print("  %d. %s" % (idx, url))
            if args.check_urls:
                for check in result["url_checks"]:
                    print("     %s  HTTP %s  %s" % ("OK  " if check.get("ok") else "FAIL",
                                                     check.get("status"), check.get("content_type") or check.get("error", "")))
            print("캡션        : %d자 / 해시태그 %d개 · 출처 %s"
                  % (result["caption_chars"], result["hashtags"], caption_source or "-"))
            print("고지 문구   : %s" % ("확인됨" if result["disclosure_ok"] else "없음(발행 불가)"))
            print("API 요청    : 자식 5 + 캐러셀 1 + publish 1 = 7건 (아래 페이로드는 preview 파일 참고)")
            print("환경변수    : IG_USER_ID=%s · IG_ACCESS_TOKEN=%s"
                  % ("설정" if result["env"]["IG_USER_ID"] else "없음",
                     "설정" if result["env"]["IG_ACCESS_TOKEN"] else "없음"))
            print("-" * 76)
            if result["problems"]:
                print("발행 전 해결할 것:")
                for problem in result["problems"]:
                    print("  ! " + problem)
            elif not result["env"]["IG_USER_ID"] or not result["env"]["IG_ACCESS_TOKEN"]:
                print("검증 통과 — 다만 IG_USER_ID / IG_ACCESS_TOKEN 이 없어 --live 발행은 아직 불가합니다.")
                print("  · 계정 연결 방법: INSTAGRAM_SETUP.md 참고")
            else:
                print("검증 통과 — --live 로 실행하면 즉시 발행됩니다.")
            print("미리보기 저장: %s" % out)
        return 0 if result["ready"] else 1

    if args.mode == "buffer":
        if not args.live:
            result = preview(args, images, urls, caption, meta, caption_source)
            out = card_dir / "publish-preview.json"
            out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result["buffer_payload"], ensure_ascii=False, indent=2) if not args.json
                  else json.dumps(result, ensure_ascii=False))
            return 0
        problems, _ = validate(caption, urls, args.base_url)
        if problems:
            for problem in problems:
                print("  ! " + problem, file=sys.stderr)
            return 1
        log = publish_buffer(args, urls, caption)
    else:
        problems, _ = validate(caption, urls, args.base_url)
        if problems:
            for problem in problems:
                print("  ! " + problem, file=sys.stderr)
            return 1
        log = publish_instagram(args, images, urls, caption)

    out = card_dir / ("publish-log-%s.json" % datetime.now(TZ).strftime("%H%M%S"))
    out.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print("로그: %s" % out)
    if args.json:
        print(json.dumps(log, ensure_ascii=False))
    return 0 if log.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
