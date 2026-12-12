/* ============================================================================
   헬로키티 신상 허브 · 수익화 중앙 설정 파일 (AFFILIATE_CONFIG)
   ----------------------------------------------------------------------------
   이 파일 하나만 고치면 index.html / card-generator.html / analytics.html
   세 페이지의 제휴 링크, 문의 창구, 수익 시뮬레이션 기본값이 모두 바뀝니다.

   · linkTemplate 안의 {keyword} 는 상품명(또는 아이템별 coupang_keyword)으로,
     {itemId} 는 아이템 id로 자동 치환됩니다.
   · 쿠팡파트너스·네이버 쇼핑커넥트·올리브영 큐레이터에서 발급받은 "링크 생성기 결과"를
     그대로 linkTemplate 에 넣고, keyword 부분만 {keyword} 로 바꿔 두면 됩니다.
   · enabled:false 로 두면 그 제휴 링크는 쓰지 않고 기본 검색/공식 링크로 대체됩니다.
   ========================================================================== */
window.KITTY_CONFIG = {
  updated: "2026-12-12",

  site: {
    name: "오늘의키티",
    tagline: "오늘의 헬로키티 신상·판매처 캘린더",
    handle: "@today.kitty.kr",
    hub: "https://fearofdata.github.io/live-pick/kitty/",
    instagram: "https://www.instagram.com/today.kitty.kr/",
    blog: "",        // 예: "https://blog.naver.com/아이디" (네이버 블로그 주소를 넣으세요)
    bannerKeyword: "헬로키티 굿즈"
  },

  /* 광고·제휴·공구 문의 창구 -------------------------------------------------
     email 을 비워 두면 "이메일로 문의" 버튼이 숨겨지고 문의 내용 복사만 남습니다.
     공개해도 되는 연락처(전용 메일/인스타 DM)를 넣으세요. */
  contact: {
    email: "todaykitty.kr@gmail.com",   // 임시 주소 · 실제 개설한 메일로 바꾸면 그대로 반영됩니다
    emailSubject: "[오늘의키티] 광고·제휴·공구 문의",
    instagram: "@today.kitty.kr",
    instagramDm: "https://ig.me/m/today.kitty.kr",
    kakaoChannel: "",       // 카카오톡 채널 링크(선택)
    googleForm: "",         // 구글폼(선택)
    responseNote: "영업일 기준 2일 안에 회신드립니다. 제품 정보·희망 일정·예산 범위를 함께 보내주시면 빠릅니다."
  },

  /* 제휴 프로그램 ------------------------------------------------------------ */
  affiliate: {
    coupang: {
      enabled: true,
      label: "쿠팡파트너스",
      commissionRate: 0.03,
      /* 쿠팡파트너스 링크 생성기에서 만든 URL 형태로 바꾸세요.
         예: "https://www.coupang.com/np/search?q={keyword}&lptag=AF0000000" */
      linkTemplate: "https://www.coupang.com/np/search?q={keyword}",
      params: {},
      disclosure: "이 페이지는 쿠팡파트너스 활동의 일환으로 일정액의 수수료를 받을 수 있습니다."
    },
    naver: {
      enabled: true,
      label: "네이버 쇼핑커넥트",
      commissionRate: 0.018,
      linkTemplate: "https://search.shopping.naver.com/search/all?query={keyword}",
      params: {},
      disclosure: "네이버 쇼핑 커넥트 활동으로 일정액의 수수료를 받을 수 있습니다."
    },
    oliveyoung: {
      enabled: false,
      label: "올리브영 큐레이터",
      commissionRate: 0.07,
      linkTemplate: "",     // 큐레이터 링크(상품별)를 넣으세요
      params: {},
      disclosure: "올리브영 큐레이터 활동으로 일정액의 수수료를 받을 수 있습니다."
    }
  },

  /* analytics.html 수익 시뮬레이션 기본 가정값 --------------------------------
     실제 정산은 각 프로그램 리포트 기준입니다. 아래 값은 "가정"이며 화면에서 수정하면
     이 브라우저(localStorage["kitty_revenue_model"])에 저장됩니다. */
  revenue: {
    coupang:     { label: "쿠팡(파트너스)", commissionRate: 0.03,  avgOrderValue: 32000, conversionRate: 0.035 },
    naver:       { label: "네이버",         commissionRate: 0.018, avgOrderValue: 35000, conversionRate: 0.03 },
    oliveyoung:  { label: "올리브영",       commissionRate: 0.07,  avgOrderValue: 28000, conversionRate: 0.05 },
    seveneleven: { label: "세븐일레븐",     commissionRate: 0,     avgOrderValue: 25000, conversionRate: 0.05 },
    starbucks:   { label: "스타벅스",       commissionRate: 0,     avgOrderValue: 45000, conversionRate: 0.04 },
    daiso:       { label: "다이소",         commissionRate: 0,     avgOrderValue: 5000,  conversionRate: 0.06 },
    cu:          { label: "CU",             commissionRate: 0,     avgOrderValue: 8000,  conversionRate: 0.05 },
    official:    { label: "원문·공식",      commissionRate: 0,     avgOrderValue: 0,     conversionRate: 0 },
    instagram:   { label: "인스타그램",     commissionRate: 0,     avgOrderValue: 0,     conversionRate: 0 },
    contact:     { label: "문의·제휴",      commissionRate: 0,     avgOrderValue: 0,     conversionRate: 0 }
  }
};
