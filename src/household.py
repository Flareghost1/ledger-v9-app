# -*- coding: utf-8 -*-
"""
household.py — 가계부 (은행 거래내역 · 신용카드 이용내역 업로드 + 비용종류 자동 추천)

거래원장(transactions.csv, 투자)과 완전히 분리된 별도 원장 data/<프로필>/household.csv 를 쓴다.
가계부 내용이 투자 원장·세금 계산을 오염시키지 않는다.

흐름
  1) parse_statement(): 은행/카드사에서 내려받은 xls·xlsx·csv 를 읽어 공통 형식으로 정규화.
     헤더 행 위치·컬럼명이 회사마다 달라서 '거래일자/이용일자/가맹점명/이용금액…' 같은
     후보 이름으로 자동 매칭한다.
  2) suggest(): 비용종류 추천. 우선순위
       ① 사용자가 예전에 고른 분류(학습 규칙, household_rules.csv)
       ② 내장 키워드 규칙(가맹점명)
       ③ 적요(통신·보험·국세·이자…) 기반 규칙
       ④ 사람 이름처럼 보이는 이체 → '개인이체'(확인 필요)
       ⑤ 미분류
  3) 사용자가 표에서 분류를 고쳐 저장하면 learn_rules()가 '가맹점→분류'를 기억해
     다음 업로드부터 ①로 바로 추천한다.

분류는 세 그룹으로 나뉜다. 월별 지출 합계에는 '지출'만 들어간다.
  · 지출: 생활비로 실제로 나간 돈
  · 수입: 급여·이자 등 들어온 돈
  · 이체: 카드대금·본인계좌 이동·투자/저축·현금인출 — 이중집계 방지를 위해 지출/수입에서 제외
"""
import csv
import hashlib
import io
import re

import pandas as pd

import profile as PROFILE

COLS = ["id", "date", "time", "source", "direction", "amount", "merchant", "memo",
        "category", "group", "note"]
RULE_COLS = ["key", "category"]

EXPENSE_CATEGORIES = [
    "식비", "카페·간식", "마트·생활", "온라인쇼핑", "간편결제", "패션·미용", "주거·관리비", "통신",
    "교통·차량", "보험", "의료·건강", "교육·육아", "문화·여가", "여행·숙박", "경조사·기부",
    "세금·공과금", "가족지원·용돈", "금융수수료", "개인이체", "기타지출",
]
INCOME_CATEGORIES = ["급여", "이자·배당", "환급·보험금", "기타수입"]
TRANSFER_CATEGORIES = ["카드대금", "본인계좌이체", "투자·저축", "현금인출", "이체입금"]
UNCATEGORIZED = "미분류"
CATEGORIES = EXPENSE_CATEGORIES + INCOME_CATEGORIES + TRANSFER_CATEGORIES + [UNCATEGORIZED]


def group_of(category):
    if category in INCOME_CATEGORIES:
        return "수입"
    if category in TRANSFER_CATEGORIES:
        return "이체"
    if category == UNCATEGORIZED:
        return "미분류"
    return "지출"


# ── 내장 키워드 규칙 (가맹점명/내용에 포함되면 해당 분류) ──────────────────────
# 순서가 중요하다: 위에 있는 규칙이 먼저 맞는다. 키워드는 대소문자 무시.
KEYWORD_RULES = [
    ("카드대금", ["카드(주)", "카드주식회사", "현대카드", "신한카드", "삼성카드", "국민카드", "KB국민카드",
                "롯데카드", "하나카드", "우리카드", "비씨카드", "BC카드", "농협카드", "NH카드", "씨티카드"]),
    ("세금·공과금", ["국세", "지방세", "납세", "세무서", "구청", "시청", "군청", "주민센터", "국민연금",
               "건강보험", "건보", "고용보험", "과태료", "범칙금", "등록면허", "자동차세", "재산세",
               "송달료", "법원", "시설관리공단", "공공시설"]),
    ("투자·저축", ["증권", "투자", "청약", "적금", "펀드", "IRP", "연금저축"]),
    ("간편결제", ["카카오페이", "네이버페이", "페이코", "PAYCO", "토스페이", "스마일페이", "SSGPAY", "삼성페이"]),
    ("카페·간식", ["스타벅스", "STARBUCKS", "이디야", "투썸", "메가커피", "메가MGC", "컴포즈", "빽다방",
               "폴바셋", "할리스", "커피빈", "파스쿠찌", "블루보틀", "카페", "커피", "COFFEE", "CAFE",
               "파리바게뜨", "뚜레쥬르", "베이커리", "던킨", "배스킨", "설빙", "공차", "디저트"]),
    ("식비", ["배달의민족", "배민", "요기요", "쿠팡이츠", "맥도날드", "버거킹", "롯데리아", "KFC", "맘스터치",
            "서브웨이", "김밥", "식당", "한식", "중식", "일식", "분식", "치킨", "피자", "국밥", "고기", "갈비",
            "족발", "보쌈", "삼겹", "횟집", "초밥", "스시", "라멘", "우동", "냉면", "칼국수", "짜장", "반점",
            "아웃백", "빕스", "애슐리", "본죽", "푸드", "FOOD", "RESTAURANT", "레스토랑", "주점", "포차"]),
    ("마트·생활", ["이마트", "EMART", "홈플러스", "롯데마트", "코스트코", "COSTCO", "트레이더스", "하나로마트",
               "농협마트", "GS25", "CU ", "씨유", "세븐일레븐", "7-ELEVEN", "이마트24", "미니스톱",
               "편의점", "다이소", "마트", "슈퍼", "정육", "청과", "반찬", "마켓컬리", "컬리", "오아시스"]),
    ("온라인쇼핑", ["쿠팡", "COUPANG", "11번가", "G마켓", "지마켓", "옥션", "SSG", "위메프", "티몬",
               "인터파크", "알리익스프레스", "ALIEXPRESS", "AMAZON", "아마존", "테무", "TEMU",
               "네이버쇼핑", "스마트스토어", "오늘의집"]),
    ("패션·미용", ["무신사", "지그재그", "에이블리", "유니클로", "자라", "ZARA", "H&M", "탑텐", "스파오",
              "나이키", "NIKE", "아디다스", "올리브영", "미용실", "헤어", "HAIR", "네일", "피부관리",
              "백화점", "아울렛"]),
    ("주거·관리비", ["관리사무", "관리비", "아파트", "한국전력", "한전", "도시가스", "가스공사", "수도",
               "S1(", "에스원", "ADT캡스", "세콤", "월세"]),
    ("통신", ["SKB", "SK브로드밴드", "SKT", "SK텔레콤", "KT ", "케이티", "LGU", "LG U", "LG유플러스",
            "엘지유플러스", "헬로비전", "알뜰폰", "통신"]),
    ("교통·차량", ["주유", "SK에너지", "GS칼텍스", "S-OIL", "에쓰오일", "현대오일", "오일뱅크", "알뜰주유",
              "충전소", "주차", "하이패스", "도로공사", "택시", "카카오T", "카카오모빌리티", "TMONEY",
              "티머니", "코레일", "KORAIL", "SRT", "지하철", "버스", "고속", "쏘카", "그린카", "세차",
              "자동차", "타이어", "정비"]),
    ("보험", ["보험", "화재", "생명", "손해", "메리츠", "삼성화", "현대해상", "DB손", "KB손", "한화손",
            "라이나", "AIA", "흥국", "동양생", "교보생", "농협생", "MG손"]),
    ("의료·건강", ["병원", "의원", "약국", "치과", "한의원", "내과", "소아과", "안과", "피부과", "정형외과",
              "이비인후과", "산부인과", "검진", "헬스", "필라테스", "요가", "의료"]),
    ("교육·육아", ["학원", "교육", "학교", "어학", "과외", "학습지", "구몬", "눈높이", "웅진", "튼튼영어",
              "서점", "교보문고", "영풍문고", "예스24", "YES24", "알라딘", "밀리의서재", "키즈", "유치원",
              "어린이집", "장난감", "토이"]),
    ("문화·여가", ["CGV", "메가박스", "롯데시네마", "넷플릭스", "NETFLIX", "유튜브", "YOUTUBE", "멜론",
              "지니뮤직", "스포티파이", "SPOTIFY", "디즈니", "DISNEY", "티빙", "웨이브", "쿠팡플레이",
              "왓챠", "APPLE.COM", "GOOGLE", "구글", "닌텐도", "NINTENDO", "STEAM", "PLAYSTATION",
              "놀이공원", "에버랜드", "롯데월드", "골프", "볼링", "노래", "PC방", "공연", "티켓"]),
    ("여행·숙박", ["트립닷컴", "TRIP.COM", "아고다", "AGODA", "익스피디아", "EXPEDIA", "BOOKING",
              "부킹닷컴", "야놀자", "여기어때", "에어비앤비", "AIRBNB", "호텔", "HOTEL", "리조트",
              "펜션", "콘도", "대한항공", "아시아나", "제주항공", "진에어", "티웨이", "에어부산",
              "이스타", "항공", "면세", "환전"]),
    ("경조사·기부", ["유엔난민", "유니세프", "UNICEF", "월드비전", "굿네이버스", "세이브더칠드런",
               "초록우산", "기부", "후원", "재단", "적십자", "꽃집", "플라워", "화환", "축의", "부의"]),
    ("금융수수료", ["수수료", "연회비"]),
]

# 적요(거래 종류) 기반 규칙 — 은행 거래내역의 '적요' 칸. 가맹점 규칙보다 뒤에 본다.
MEMO_RULES = [
    ("통신", ["통신"]),
    ("보험", ["보험"]),
    ("카드대금", ["카드결제", "FB카드", "신한카드", "카드대금"]),
    ("세금·공과금", ["국세", "지방세", "지로", "송달료"]),
    ("이자·배당", ["이자", "결산"]),
    ("현금인출", ["ATM출금", "CD출금", "효성CD", "다른은행 ATM", "현금출금"]),
    ("금융수수료", ["수수료"]),
]

# 입금 전용 규칙 — 입금은 가맹점 키워드보다 먼저 본다(보험사 이름이 들어간 보험금 입금 등)
INCOME_RULES = [
    ("급여", ["급여", "상여", "월급", "SALARY", "PAYROLL"]),
    ("환급·보험금", ["보험금", "환급", "환불", "보험", "송달료"]),
    ("기타수입", ["퇴직연금", "연금"]),
    ("이체입금", ["ATM입금", "현금입금", "CD입금"]),
]

# 지자체 가상계좌 납부(예: '대구수성구(홍길동)', '강원양양군(…') → 세금·공과금
_LOCALGOV_RE = re.compile(r"^[가-힣]{2,6}(시|군|구)\(")

# 사람 이름처럼 보이는 내용: 한글 2~4자, 앞에 '011.' 같은 은행코드가 붙기도 함
_NAME_RE = re.compile(r"^(\d{3}\.)?[가-힣]{2,4}$")
_ACCOUNTISH_RE = re.compile(r"^[0-9A-Z]{10,}$")


def normalize_key(text):
    """학습 규칙 키: 숫자·공백·기호 제거, 대문자. '삼성화02235'→'삼성화', '011.홍길동'→'홍길동'."""
    s = str(text or "").upper()
    s = re.sub(r"\(주\)|㈜|주식회사", "", s)
    s = re.sub(r"[\d\s\-_().,/\\·:;'\"\[\]（）　*#]+", "", s)
    return s


def suggest(merchant, memo="", direction="출금", amount=0, learned=None):
    """(추천분류, 근거) 반환."""
    merchant = str(merchant or "").strip()
    memo = str(memo or "").strip()
    key = normalize_key(merchant)
    if learned and key and key in learned:
        return learned[key], "학습"

    hay = f"{merchant} {memo}".upper()
    if direction == "입금":
        for cat, words in INCOME_RULES:
            for w in words:
                if w.upper() in hay:
                    return cat, f"입금 키워드 '{w}'"
        if amount and abs(float(amount)) <= 10:
            return "기타수입", "계좌 인증용 소액 입금"
    elif _LOCALGOV_RE.match(merchant):
        return "세금·공과금", "지자체 납부"
    for cat, words in KEYWORD_RULES:
        for w in words:
            if w.upper() in hay:
                if direction == "입금" and group_of(cat) == "지출":
                    return cat, f"키워드 '{w}' 환불·취소(지출에서 차감)"
                return cat, f"키워드 '{w}'"

    for cat, words in MEMO_RULES:
        for w in words:
            if w.upper() in memo.upper():
                if direction == "입금" and group_of(cat) == "지출":
                    return cat, f"적요 '{w}' 환불·취소(지출에서 차감)"
                return cat, f"적요 '{w}'"

    if direction == "입금":
        if "연금" in memo:
            return "기타수입", "적요 '연금'"
        if _NAME_RE.match(merchant):
            return "이체입금", "개인 송금 입금(확인 필요)"
        return "기타수입", "입금(확인 필요)"

    if _NAME_RE.match(merchant):
        return "개인이체", "사람 이름 같음(확인 필요)"
    if _ACCOUNTISH_RE.match(merchant.replace("-", "")):
        return "개인이체", "계좌번호 이체(확인 필요)"
    return UNCATEGORIZED, ""


# ── 파일 파싱 ─────────────────────────────────────────────────────────────
DATE_HEADERS = ["거래일자", "거래일시", "이용일자", "이용일시", "이용일", "승인일자", "승인일시", "승인일",
                "거래일", "사용일자", "사용일", "매출일자", "일자", "날짜"]
TIME_HEADERS = ["거래시간", "승인시간", "이용시간", "시간"]
MERCHANT_HEADERS = ["가맹점명", "이용가맹점", "이용하신곳", "이용처", "가맹점", "사용처", "내용", "거래처",
                    "기재내용", "받는분", "거래내용"]
MEMO_HEADERS = ["적요", "거래구분", "구분", "이용구분", "승인구분"]
OUT_HEADERS = ["출금(원)", "출금액", "출금금액", "찾으신금액", "출금"]
IN_HEADERS = ["입금(원)", "입금액", "입금금액", "맡기신금액", "입금"]
AMOUNT_HEADERS = ["이용금액", "승인금액", "결제금액", "사용금액", "매출금액", "결제원금", "이용금액(원)",
                  "승인금액(원)", "금액(원)", "금액"]
CANCEL_HEADERS = ["취소여부", "취소구분", "승인구분", "상태", "매출구분"]


def _norm_header(h):
    return re.sub(r"\s+", "", str(h or ""))


def _find_col(headers, candidates):
    norm = [_norm_header(h) for h in headers]
    for cand in candidates:                       # 완전일치 우선
        if cand in norm:
            return headers[norm.index(cand)]
    for cand in candidates:                       # 부분일치
        for i, h in enumerate(norm):
            if cand in h:
                return headers[i]
    return None


def _read_raw(data, filename):
    name = (filename or "").lower()
    if name.endswith(".csv") or name.endswith(".txt"):
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("CSV 인코딩을 알 수 없습니다.")
        rows = list(csv.reader(io.StringIO(text)))
        width = max((len(r) for r in rows), default=0)
        return pd.DataFrame([r + [None] * (width - len(r)) for r in rows])
    if name.endswith(".xls"):
        try:
            return pd.read_excel(io.BytesIO(data), header=None, engine="xlrd")
        except Exception:
            # 일부 은행·카드사 'xls'는 실제로 HTML 표다
            tables = pd.read_html(io.BytesIO(data))
            return max(tables, key=len).T.reset_index().T.reset_index(drop=True)
    return pd.read_excel(io.BytesIO(data), header=None)


def _locate_header(raw):
    """날짜 컬럼과 금액 컬럼 이름이 함께 있는 첫 행을 헤더로 본다."""
    for i in range(min(len(raw), 40)):
        cells = [_norm_header(c) for c in raw.iloc[i].tolist()]
        has_date = any(any(d == c or d in c for d in DATE_HEADERS) for c in cells if c)
        has_amt = any(any(a in c for a in AMOUNT_HEADERS + OUT_HEADERS) for c in cells if c)
        if has_date and has_amt:
            return i
    raise ValueError("헤더 행(거래일자·금액 등)을 찾지 못했습니다. 은행/카드사에서 내려받은 원본 파일인지 확인해 주세요.")


def _to_num(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return 0.0
    s = re.sub(r"[^\d.\-]", "", str(v))
    if s in ("", "-", ".", "-."):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def _to_date(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None, ""
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat(), v.strftime("%H:%M:%S") if (v.hour or v.minute or v.second) else ""
    s = str(v).strip()
    m = re.match(r"(\d{4})[.\-/년\s]*(\d{1,2})[.\-/월\s]*(\d{1,2})", s)
    if not m:
        m2 = re.match(r"^(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", s)   # 26.12.15
        if not m2:
            return None, ""
        y, mo, d = 2000 + int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
    else:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    t = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    tm = f"{int(t.group(1)):02d}:{t.group(2)}:{t.group(3) or '00'}" if t else ""
    try:
        return pd.Timestamp(year=y, month=mo, day=d).date().isoformat(), tm
    except ValueError:
        return None, ""


def guess_source(filename):
    base = re.sub(r"\.[A-Za-z]+$", "", filename or "")
    m = re.match(r"([가-힣A-Za-z]+(?:은행|카드|뱅크|페이|증권))", base)
    return m.group(1) if m else (base.split("_")[0] if base else "업로드")


def parse_statement(data, filename, source=None):
    """은행/카드 내역 파일 → 정규화 DataFrame(COLS, category/group 비어있음)."""
    raw = _read_raw(data, filename)
    hi = _locate_header(raw)
    headers = [str(h).strip() if h is not None and not (isinstance(h, float) and pd.isna(h)) else f"_c{j}"
               for j, h in enumerate(raw.iloc[hi].tolist())]
    body = raw.iloc[hi + 1:].reset_index(drop=True)
    body.columns = headers

    c_date = _find_col(headers, DATE_HEADERS)
    c_time = _find_col(headers, TIME_HEADERS)
    c_out = _find_col(headers, OUT_HEADERS)
    c_in = _find_col(headers, IN_HEADERS)
    c_amt = None if (c_out or c_in) else _find_col(headers, AMOUNT_HEADERS)
    c_memo = _find_col(headers, MEMO_HEADERS)
    c_merchant = _find_col([h for h in headers if h != c_memo], MERCHANT_HEADERS) or c_memo
    c_cancel = _find_col([h for h in headers if h not in (c_memo,)], CANCEL_HEADERS)
    if not c_date or not (c_out or c_in or c_amt):
        raise ValueError(f"날짜/금액 컬럼을 찾지 못했습니다. 헤더: {headers}")

    source = source or guess_source(filename)
    out = []
    for _, r in body.iterrows():
        d, t_from_date = _to_date(r.get(c_date))
        if not d:
            continue                                  # 합계·빈 줄 등
        tm = str(r.get(c_time) or "").strip() if c_time else t_from_date
        if tm in ("nan", "None"):
            tm = ""
        merchant = str(r.get(c_merchant) or "").strip() if c_merchant else ""
        memo = str(r.get(c_memo) or "").strip() if c_memo and c_memo != c_merchant else ""
        merchant = "" if merchant == "nan" else merchant
        memo = "" if memo == "nan" else memo
        if c_out or c_in:
            o = _to_num(r.get(c_out)) if c_out else 0.0
            i = _to_num(r.get(c_in)) if c_in else 0.0
            if o == 0 and i == 0:
                continue
            direction, amount = ("출금", o) if o else ("입금", i)
        else:
            a = _to_num(r.get(c_amt))
            if a == 0:
                continue
            cancelled = c_cancel and "취소" in str(r.get(c_cancel) or "")
            # 카드: 양수=사용(출금), 음수/취소=환불(입금)
            direction = "입금" if (a < 0 or cancelled) else "출금"
            amount = abs(a)
        out.append(dict(date=d, time=tm, source=source, direction=direction, amount=round(amount),
                        merchant=merchant, memo=memo, category="", group="", note=""))
    df = pd.DataFrame(out, columns=COLS)
    df["id"] = [row_id(r) for r in df.to_dict("records")]
    return df


def row_id(r):
    """중복 업로드 판별용 키(같은 날·시각·금액·내용·출처면 같은 거래)."""
    k = "|".join(str(r.get(c, "")) for c in ("source", "date", "time", "direction", "amount", "merchant", "memo"))
    return hashlib.sha1(k.encode("utf-8")).hexdigest()[:12]


def apply_suggestions(df, learned=None):
    """category/group 이 비어있는 행에 추천을 채우고 '근거' 컬럼(reason)을 붙인 사본 반환."""
    df = df.copy()
    reasons = []
    cats = []
    for r in df.to_dict("records"):
        cat, why = suggest(r.get("merchant"), r.get("memo"), r.get("direction"), r.get("amount"), learned)
        cats.append(cat)
        reasons.append(why)
    df["category"] = [c if str(c or "").strip() else s for c, s in zip(df["category"], cats)]
    df["group"] = df["category"].map(group_of)
    df["reason"] = reasons
    return df


# ── 저장소 ────────────────────────────────────────────────────────────────
def _path(data_dir=None):
    return (data_dir or PROFILE.data_dir()) / "household.csv"


def _rules_path(data_dir=None):
    return (data_dir or PROFILE.data_dir()) / "household_rules.csv"


def load(data_dir=None):
    try:
        df = pd.read_csv(_path(data_dir), encoding="utf-8-sig", dtype=str, keep_default_na=False)
    except FileNotFoundError:
        return pd.DataFrame(columns=COLS)
    for c in COLS:
        if c not in df.columns:
            df[c] = ""
    df = df[COLS].copy()
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0).round().astype(int)
    df["group"] = df["category"].map(group_of)
    return df


def save(df, data_dir=None):
    df = df.copy()
    for c in COLS:
        if c not in df.columns:
            df[c] = ""
    df["group"] = df["category"].map(group_of)
    df = df[COLS].sort_values(["date", "time"], ascending=False)
    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def load_rules(data_dir=None):
    try:
        with open(_rules_path(data_dir), encoding="utf-8-sig") as f:
            return {r["key"]: r["category"] for r in csv.DictReader(f) if r.get("key") and r.get("category")}
    except FileNotFoundError:
        return {}


def save_rules(rules, data_dir=None):
    path = _rules_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(RULE_COLS)
        for k in sorted(rules):
            w.writerow([k, rules[k]])


def learn_rules(rules, rows):
    """사용자가 확정한 행들에서 '가맹점→분류'를 배운다. 미분류는 배우지 않는다.
    rows: dict 목록(merchant, category, reason). 키워드 규칙과 같은 결과면 굳이 저장하지 않는다.
    반환: 새로 배우거나 바뀐 규칙 수."""
    n = 0
    for r in rows:
        cat = str(r.get("category") or "")
        key = normalize_key(r.get("merchant"))
        if not key or not cat or cat == UNCATEGORIZED:
            continue
        builtin, _ = suggest(r.get("merchant"), r.get("memo"), r.get("direction") or "출금", 0, None)
        if cat == builtin and key not in rules:
            continue
        if rules.get(key) != cat:
            rules[key] = cat
            n += 1
    return n


def merge_new(existing, incoming):
    """이미 저장된 거래(id 동일)는 빼고 새 거래만 반환."""
    have = set(existing["id"]) if len(existing) else set()
    return incoming[~incoming["id"].isin(have)].copy()


def monthly_summary(df):
    """월×분류 지출 합계 피벗(행=분류, 열=YYYY-MM). '지출' 그룹만."""
    if df.empty:
        return pd.DataFrame()
    x = df[df["group"] == "지출"].copy()
    if x.empty:
        return pd.DataFrame()
    x["month"] = x["date"].str[:7]
    signed = x["amount"].where(x["direction"] == "출금", -x["amount"])
    x["amt"] = signed
    p = x.pivot_table(index="category", columns="month", values="amt", aggfunc="sum", fill_value=0)
    p = p.loc[p.sum(axis=1).sort_values(ascending=False).index]
    return p


def month_totals(df, month):
    x = df[df["date"].str.startswith(month)]
    sign = x["amount"].where(x["direction"] == "출금", -x["amount"])
    exp = sign[x["group"] == "지출"].sum()
    inc = x.loc[(x["group"] == "수입"), "amount"].sum()
    unc = int((x["group"] == "미분류").sum())
    return dict(expense=int(exp), income=int(inc), uncategorized=unc, count=len(x))
