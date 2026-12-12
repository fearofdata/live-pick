# 인스타그램 자동 발행 세팅 (@today.kitty.kr)

이 문서는 **검수 후 원클릭 발행**에 필요한 계정·토큰·배포 준비를 순서대로 정리한 것입니다.
준비가 끝나면 매일 07:40 루틴이 만든 카드 5장을 `python3 publish_instagram.py --live` 한 줄로 올릴 수 있습니다.

```
07:40 수집(collect_news.py) → 카드 렌더(render_cards.py) → 사람이 5장+캡션 검수
        → publish_instagram.py --dry-run (검증) → --live (발행)
```

---

## 0. 먼저 알아 둘 제약 (Instagram Graph API)

| 항목 | 요구사항 | 이 파이프라인에서의 처리 |
|---|---|---|
| 이미지 형식 | **JPEG만** (PNG 불가) | `render_cards.py`가 처음부터 `.jpg`로 렌더 |
| 이미지 위치 | **공개 HTTPS URL** (로컬 파일 업로드 불가) | `assets/cards/YYYY-MM-DD/*.jpg`를 GitHub Pages로 배포해 그 URL 사용 |
| 비율 | 4:5 ~ 1.91:1 (캐러셀) | 1080×1350 (4:5) |
| 장수 | 캐러셀 2~10장 | 5장 고정 |
| 계정 | **프로페셔널(비즈니스/크리에이터)** + 연결된 **페이스북 페이지** | 아래 2단계 |
| 호출 한도 | 계정당 24시간 50건 내외(변동) | 하루 1건 발행이라 여유 |
| 토큰 | 장기 액세스 토큰 권장(60일) | 만료 전 재발급 |

---

## 1. 계정 준비

1. 인스타그램 앱 → **설정 → 계정 유형 → 프로페셔널 계정으로 전환** (비즈니스 또는 크리에이터)
2. **설정 → 계정 센터/페이지 연결**에서 페이스북 페이지를 새로 만들거나 연결
   - Graph API는 "인스타그램 비즈니스 계정 ↔ 페이스북 페이지" 연결이 있어야 동작합니다.
3. 핸들 확인: `@today.kitty.kr` (카드 기본 핸들로 이미 설정됨)
4. 프로필 링크: 리틀리 <https://litt.ly/today.kitty.kr> 를 인스타 프로필에 걸어 둡니다(캡션·CTA 카드·DM 문구의 공통 목적지).
5. 제휴·문의 메일: `todaykitty.kr@gmail.com` (허브 푸터·캡션에 같은 주소로 들어감)

| 채널 | 값 | 쓰이는 곳 |
|---|---|---|
| 인스타그램 | `@today.kitty.kr` · <https://www.instagram.com/today.kitty.kr/> | 카드 우상단·CTA 카드·캡션 |
| 프로필 링크(리틀리) | <https://litt.ly/today.kitty.kr> | CTA 카드 하단·캡션·DM 문구 |
| 이메일 | `todaykitty.kr@gmail.com` | 캡션(제휴·문의)·허브 푸터 |

> 위 세 값은 `render_cards.py`(`PROFILE_LINK`·`CONTACT_EMAIL`)와 `collect_news.py`(`INSTAGRAM_HANDLE`·`PROFILE_LINK`·`CONTACT_EMAIL`) 상수로 고정되어 있습니다. 바꿀 때는 두 파일의 상수를 함께 고치세요.

## 2. Meta 앱 만들기

1. <https://developers.facebook.com> → **My Apps → Create App** → 유형 **Business**
2. 앱 대시보드에서 **Instagram Graph API** 제품 추가
3. **도구 → Graph API Explorer** 에서
   - 앱 선택, 권한에 `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement` 추가
   - **Generate Access Token** → 페이스북 로그인 → 페이지 선택 → 권한 승인

## 3. IG_USER_ID 확인

Graph API Explorer에서 아래를 호출합니다(치환: `{page-id}`).

```
GET /me/accounts                                   → 내 페이지 목록과 page id
GET /{page-id}?fields=instagram_business_account   → instagram_business_account.id 가 IG_USER_ID
```

`IG_USER_ID`는 **인스타그램 비즈니스 계정 ID**(숫자 17자리)입니다. 개인 계정 핸들과 다릅니다.

## 4. 장기 토큰 발급 (60일)

```
GET /oauth/access_token?grant_type=fb_exchange_token
    &client_id={app-id}&client_secret={app-secret}
    &fb_exchange_token={단기 토큰}
```

- 단기 토큰(1~2시간) → 장기 토큰(60일)으로 교환해 `IG_ACCESS_TOKEN`에 넣습니다.
- 만료 전 `GET /{ig-user-id}?fields=id,username` 으로 상태 확인 후 재발급하세요.
- **토큰은 절대 저장소에 커밋하지 마세요.** 환경변수나 로컬 `.env`(커밋 제외)로만 다룹니다.

## 5. GitHub Pages 배포 (공개 이미지 URL)

1. `work/hellokitty-hub` 폴더를 저장소에 push (예: `hellokitty-hub`)
2. **Settings → Pages → Source: Deploy from a branch → main / (root)** → Save
3. 1~2분 뒤 `https://<아이디>.github.io/hellokitty-hub/` 접속 확인
4. 카드 URL 확인:
   `https://<아이디>.github.io/hellokitty-hub/assets/cards/2026-12-12/1.jpg`
5. 이 베이스 URL을 `GITHUB_PAGES_BASE_URL`에 넣습니다(끝 `/` 없이).

> Cloudflare Pages를 써도 됩니다. 그 경우 `GITHUB_PAGES_BASE_URL` 대신 해당 도메인을 넣으세요.

## 6. 환경변수

| 이름 | 필수 | 설명 |
|---|---|---|
| `IG_USER_ID` | 발행 시 | 인스타그램 비즈니스 계정 ID |
| `IG_ACCESS_TOKEN` | 발행 시 | 장기 액세스 토큰 |
| `GITHUB_PAGES_BASE_URL` | 발행 시 | `https://<아이디>.github.io/hellokitty-hub` |
| `GRAPH_API_VERSION` | 선택 | 기본 `v21.0` |
| `BUFFER_ACCESS_TOKEN` | Buffer 사용 시 | `api.buffer.com` Bearer 토큰 |
| `BUFFER_CHANNEL_ID` | Buffer 사용 시 | 인스타그램 채널 ID |

셸에 넣는 예:

```bash
export IG_USER_ID="1784xxxxxxxxxxxxx"
export IG_ACCESS_TOKEN="EAAG..."
export GITHUB_PAGES_BASE_URL="https://<아이디>.github.io/hellokitty-hub"
```

## 7. 발행 순서 (매일)

```bash
# 1) 카드 렌더 (07:40 루틴이 자동 수행)
python3 work/hellokitty-hub/render_cards.py --id <아이템 id> --date 2026-12-12

# 2) 사람 검수: assets/cards/2026-12-12/1~5.jpg + caption.txt 확인
#    (가격·재고·문구가 원문과 맞는지, 대가성 고지가 있는지)

# 3) 검증만 (아무것도 발행하지 않음)
python3 work/hellokitty-hub/publish_instagram.py --date 2026-12-12 --check-urls

# 4) 실제 발행 — 검수 승인 후
python3 work/hellokitty-hub/publish_instagram.py --date 2026-12-12 --live
```

발행 결과는 `assets/cards/<date>/publish-log-HHMMSS.json`에 남습니다(media_id, permalink).

## 8. 자주 나는 오류

| 메시지 | 원인 / 해결 |
|---|---|
| `(#9) Invalid OAuth access token` | 토큰 만료/권한 부족 → 4단계 재발급, `instagram_content_publish` 포함 확인 |
| `(#9004) Only photo or video can be accepted` | URL이 이미지가 아니거나 접근 불가 → `--check-urls`로 200·`image/jpeg` 확인 |
| `(#100) Unsupported image format` | PNG이거나 4:5 범위 밖 → `render_cards.py`로 다시 렌더 |
| `(#10) Application does not have permission` | 페이지 연결/권한 누락 → 1·2단계 재확인 |
| `Media has unexpected status: ERROR` | 자식 컨테이너 준비 실패(대개 URL 문제) → URL·파일 크기(8MB 이하) 확인 |
| URL이 404 | GitHub Pages 배포 전/경로 오류 → 5단계 확인 후 다시 push |

> ⚠️ `--live`는 실제로 공개 게시됩니다. 되돌리려면 인스타그램 앱에서 직접 삭제해야 합니다.

## 9. Buffer로 보내는 대안 (`--mode buffer`)

이미 Buffer를 쓰고 있다면 `BUFFER_ACCESS_TOKEN` + `BUFFER_CHANNEL_ID`로 Graph API 없이 보낼 수 있습니다.

```bash
python3 publish_instagram.py --date 2026-12-12 --mode buffer          # 페이로드 확인
python3 publish_instagram.py --date 2026-12-12 --mode buffer --live   # 실제 전송
```

- Buffer GraphQL `createPost`에 `assets`(이미지 URL 배열)를 넘기는 방식입니다.
- **인스타그램 캐러셀 지원 여부·스키마는 Buffer 플랜/채널에 따라 다릅니다.** 실발행 전 `--mode buffer`(dry-run)로 페이로드를 확인하고, Buffer 대시보드에서 결과를 눈으로 확인하세요. 검증되지 않으면 Graph API 경로를 쓰는 것이 안전합니다.
