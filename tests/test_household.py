# -*- coding: utf-8 -*-
"""가계부: 은행/카드 내역 파싱 + 비용종류 추천 + 학습 규칙"""
import io
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import household as H  # noqa: E402


def _xlsx(rows):
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, header=False, index=False)
    return buf.getvalue()


BANK_ROWS = [
    ["거래내역조회", None, None, None, None, None, None, None],
    [None] * 8,
    ["계좌번호", "000-000-000000", None, None, None, None, None, None],
    ["조회기간", "2026.01.01 ~ 2026.12.15", None, None, None, None, None, None],
    [None] * 8,
    ["거래일자", "거래시간", "적요", "출금(원)", "입금(원)", "내용", "잔액(원)", "거래점"],
    ["2026-12-15", "07:01:40", "통신", 55000, 0, "SKB0000000", 1000000, "본점"],
    ["2026-12-14", "18:53:46", "펌뱅킹 이체", 10000, 0, "카카오페이", 1055000, "본점"],
    ["2026-12-13", "10:00:00", "FB카드", 880000, 0, "샘플카드(주)", 1065000, "본점"],
    ["2026-12-12", "09:00:00", "펌뱅킹 이체", 0, 3000000, "급여 샘플회사", 1945000, "본점"],
    ["2026-12-11", "09:00:00", "모바일", 50000, 0, "홍길동", -1055000, "본점"],
    ["2026-12-10", "09:00:00", "모바일", 55690, 0, "대구수성구(홍길동)", 0, "본점"],
    ["2026-12-09", "09:00:00", "펌뱅킹 이체", 0, 83582, "교보사고보험금", 0, "본점"],
]

CARD_ROWS = [
    ["샘플카드 이용내역"],
    [],
    ["이용일", "이용카드", "이용가맹점", "이용금액", "할부", "취소여부"],
    ["2026.12.01", "본인", "스타벅스 판교점", "5,800", "일시불", ""],
    ["2026.12.02", "본인", "이마트 분당점", "87,400", "일시불", ""],
    ["2026.12.03", "가족", "배달의민족", "28,500", "일시불", ""],
    ["2026.12.04", "본인", "쿠팡", "-43,200", "일시불", ""],
    ["2026.12.04", "본인", "카카오T택시_가승인", "11,700", "일시불", "취소"],
    ["2026.12.05", "본인", "알수없는가게", "12,000", "일시불", ""],
    ["합계", "", "", "177,000", "", ""],
]


def test_parse_bank_statement():
    df = H.parse_statement(_xlsx(BANK_ROWS), "샘플은행_거래내역조회.xlsx")
    assert len(df) == 7
    assert set(df["source"]) == {"샘플은행"}
    first = df.iloc[0]
    assert (first["date"], first["time"], first["direction"], first["amount"]) == ("2026-12-15", "07:01:40", "출금", 55000)
    assert first["merchant"] == "SKB0000000" and first["memo"] == "통신"
    assert df.iloc[3]["direction"] == "입금"


def test_parse_card_statement_with_cancel_and_total_row():
    df = H.parse_statement(_xlsx(CARD_ROWS), "샘플카드_이용내역.xlsx")
    assert len(df) == 5                       # 합계 행·취소된 승인 제외
    assert df.iloc[0]["date"] == "2026-12-01"
    assert df.iloc[0]["amount"] == 5800
    assert df.iloc[3]["direction"] == "입금"  # 음수 금액 → 환불
    assert "가승인" not in " ".join(df["merchant"])


def test_parse_csv_cp949():
    text = "\n".join(",".join(f'"{c}"' if c is not None else "" for c in r) for r in CARD_ROWS)
    df = H.parse_statement(text.encode("cp949"), "card.csv", source="샘플카드")
    assert len(df) == 5 and set(df["source"]) == {"샘플카드"}


@pytest.mark.parametrize("merchant,memo,direction,amount,expected", [
    ("SKB0000000", "통신", "출금", 55000, "통신"),
    ("카카오페이", "펌뱅킹 이체", "출금", 10000, "간편결제"),
    ("샘플카드(주)", "FB카드", "출금", 880000, "카드대금"),
    ("현대카드(주)", "FB카드", "출금", 880000, "카드대금"),
    ("급여 샘플회사", "펌뱅킹 이체", "입금", 3000000, "급여"),
    ("홍길동", "모바일", "출금", 50000, "개인이체"),
    ("011.홍길동", "모바일", "출금", 50000, "개인이체"),
    ("대구수성구(홍길동)", "모바일", "출금", 55690, "세금·공과금"),
    ("교보사고보험금", "펌뱅킹 이체", "입금", 83582, "환급·보험금"),
    ("삼성화02235", "FB보험", "출금", 213840, "보험"),
    ("스타벅스 판교점", "", "출금", 5800, "카페·간식"),
    ("이마트 분당점", "", "출금", 87400, "마트·생활"),
    ("배달의민족", "", "출금", 28500, "식비"),
    ("트립닷컴", "오픈뱅킹 이체", "출금", 91378, "여행·숙박"),
    ("유엔난민기구", "CMS지급", "출금", 30000, "정기후원"),
    ("2611국민연금", "자동이체", "출금", 96000, "사회보험"),
    ("VISA 해외승인", "", "출금", 1000, "미분류"),   # 'ISA' 오탐 방지
    ("", "ATM출금", "출금", 300000, "현금인출"),
    ("토스641", "펌뱅킹 이체", "입금", 1, "기타수입"),
])
def test_suggest(merchant, memo, direction, amount, expected):
    assert H.suggest(merchant, memo, direction, amount)[0] == expected


def test_learned_rule_wins_and_normalizes_digits():
    rules = {}
    rows = [dict(merchant="011.홍길동", memo="모바일", direction="출금", category="가족지원·용돈")]
    assert H.learn_rules(rules, rows) == 1
    assert rules == {"홍길동": "가족지원·용돈"}
    assert H.suggest("홍길동", "모바일", "출금", 1, rules) == ("가족지원·용돈", "학습")
    # 내장 규칙과 같은 분류는 굳이 학습하지 않는다
    assert H.learn_rules(rules, [dict(merchant="스타벅스", category="카페·간식")]) == 0
    # 미분류는 학습하지 않는다
    assert H.learn_rules(rules, [dict(merchant="어떤가게", category=H.UNCATEGORIZED)]) == 0


def test_dedupe_and_summary(tmp_path):
    card = H.apply_suggestions(H.parse_statement(_xlsx(CARD_ROWS), "샘플카드.xlsx"))
    H.save(card.drop(columns=["reason"]), tmp_path)
    book = H.load(tmp_path)
    again = H.merge_new(book, H.parse_statement(_xlsx(CARD_ROWS), "샘플카드.xlsx"))
    assert again.empty
    t = H.month_totals(book, "2026-12")
    # 스타벅스 5,800 + 이마트 87,400 + 배민 28,500 − 쿠팡 환불 43,200 (미분류 12,000은 제외)
    assert t["expense"] == 5800 + 87400 + 28500 - 43200
    assert t["uncategorized"] == 1
    piv = H.monthly_summary(book)
    assert piv.loc["식비", "2026-12"] == 28500


def test_bank_card_payment_not_counted_as_expense(tmp_path):
    bank = H.apply_suggestions(H.parse_statement(_xlsx(BANK_ROWS), "샘플은행.xlsx"))
    H.save(bank.drop(columns=["reason"]), tmp_path)
    book = H.load(tmp_path)
    assert book.loc[book["category"] == "카드대금", "group"].eq("이체").all()
    t = H.month_totals(book, "2026-12")
    assert t["income"] == 3000000 + 83582


# 현대카드 형식(가짜 값): 월별 '이용대금명세서'(HTML로 된 xls, 2단 제목) + '실시간 이용내역'
STATEMENT_HTML = """<html><body><table>
<thead><tr><th colspan=5>2026년 11월 이용대금명세서</th></tr><tr><th colspan=5>결제 상세내역</th></tr>
<tr><th>이용일</th><th>이용카드</th><th>이용가맹점</th><th>이용금액</th><th>결제원금</th></tr></thead>
<tbody>
<tr><td>2026년 10월 09일</td><td>본인</td><td>PG사 - 샘플전자</td><td>300000</td><td>100000</td></tr>
<tr><td>-</td><td></td><td>할 부 소계 1 건</td><td>0</td><td>100000</td></tr>
<tr><td>2026년 10월 14일</td><td>본인</td><td>#SKT 10월-**00-0000</td><td>19800</td><td>19800</td></tr>
<tr><td>2026년 10월 15일</td><td>본인</td><td>SAMPLE HOTEL,JPY:10000.00</td><td>95000</td><td>95000</td></tr>
<tr><td>2026년 10월 15일</td><td>본인</td><td>KCP - 넷플릭스서비시스코리아</td><td>17000</td><td>17000</td></tr>
<tr><td>2026년 10월 15일</td><td>본인</td><td>넷플릭스 정기결제_M포인트 사용</td><td>0</td><td>0</td></tr>
<tr><td>-</td><td></td><td>총 합계 4 건</td><td>0</td><td>231800</td></tr>
</tbody></table></body></html>"""

STATEMENT_NEXT_HTML = STATEMENT_HTML.replace("11월", "12월").replace(
    "<tr><td>2026년 10월 14일", "<tr><td>2026년 11월 20일</td><td>본인</td><td>코레일</td><td>8900</td><td>8900</td></tr>"
    "<tr><td>2026년 10월 14일", 1)

REALTIME_HTML = """<html><body><table>
<thead><tr><th colspan=6>실시간 이용내역</th></tr><tr><th colspan=6>이용내역</th></tr>
<tr><th>승인일</th><th>승인시각</th><th>가맹점명</th><th>승인금액</th><th>이용구분</th><th>승인구분</th></tr></thead>
<tbody>
<tr><td>2026년 10월 13일</td><td>00:35</td><td>SKT</td><td>19800</td><td>일시불</td><td>전표접수</td></tr>
<tr><td>2026년 10월 15일</td><td>21:10</td><td>SAMPLE HOTEL</td><td>94200</td><td>일시불</td><td>전표접수</td></tr>
<tr><td>2026년 12월 14일</td><td>23:44</td><td>카카오T택시_가승인</td><td>11700</td><td>일시불</td><td>취소</td></tr>
<tr><td>2026년 12월 15일</td><td>00:00</td><td>카카오T일반택시</td><td>11700</td><td>일시불</td><td>승인</td></tr>
</tbody></table></body></html>"""


def test_hyundaicard_statement_and_realtime_dedupe():
    s1 = H.parse_statement(STATEMENT_HTML.encode(), "hyundaicard_20261215 (1).xls")
    assert set(s1["source"]) == {"현대카드"}
    assert list(s1["amount"]) == [300000, 19800, 95000, 17000]      # 할부는 이용금액 전체, 소계·0원 행 제외
    book = H.apply_suggestions(s1).drop(columns=["reason"])
    # 다음 달 명세서: 할부 원거래가 다시 나와도 한 번만
    s2 = H.parse_statement(STATEMENT_NEXT_HTML.encode(), "hyundaicard_20261215 (2).xls")
    new2 = H.merge_new(book, s2)
    assert list(new2["merchant"]) == ["코레일"]
    book = pd.concat([book, new2], ignore_index=True)
    # 실시간 이용내역: 승인일이 하루 다르거나(통신) 환율 때문에 금액이 조금 달라도(해외) 같은 거래로 본다
    rt = H.parse_statement(REALTIME_HTML.encode(), "hyundaicard_20261215 (3).xls")
    assert "카카오T택시_가승인" not in set(rt["merchant"])             # 취소된 가승인 제외
    assert rt.iloc[0]["time"] == "00:35"
    new3 = H.merge_new(book, rt)
    assert list(new3["merchant"]) == ["카카오T일반택시"]


@pytest.mark.parametrize("merchant,expected", [
    ("KCP - 넷플릭스서비시스코리아 유한회사", "구독·디지털"),
    ("ANTHROPIC* CLAUDE SU,USD:22.00", "구독·디지털"),
    ("(주)이니시스 - 애플코리아 유한회사", "온라인쇼핑"),
    ("HYATT REGENCY TOKYO,JPY:188020.00", "여행·숙박"),
    ("SAMPLE SHOP,JPY:1000.00", "여행·숙박"),      # 키워드 없는 해외 현지 결제
    ("KCP - Tesla Motors", "교통·차량"),
    ("동아스포츠수영장", "교육·육아"),
    ("홍길동", H.UNCATEGORIZED),      # 카드 내역에서는 사람 이름 추정 안 함
])
def test_suggest_card(merchant, expected):
    assert H.suggest(merchant, "", "출금", 10000, source="현대카드")[0] == expected


def test_normalize_key_strips_pg_and_fx():
    assert H.normalize_key("KCP - 넷플릭스서비시스코리아 유한회사") == "넷플릭스서비시스코리아"
    assert H.normalize_key("BAR SAMPLE,JPY:77300.00") == "BARSAMPLE"


def test_every_expense_category_has_top():
    for c in H.EXPENSE_CATEGORIES + [H.UNCATEGORIZED]:
        assert H.top_of(c) in H.TOP_ORDER
    assert H.top_of("통신") == "고정지출"
    assert H.top_of("가족지원·용돈") == "고정지출"
    assert H.top_of("여행·숙박") == "비정기지출"
    assert set(H.SUB_COLORS) == set(H._TOP_OF)
    assert H.top_of("카드대금") == "이체"
    assert set(H.TOP_COLORS) == set(H.TOP_ORDER)


def test_trend_table_nets_refunds_and_filters(tmp_path):
    card = H.apply_suggestions(H.parse_statement(_xlsx(CARD_ROWS), "샘플카드.xlsx"))
    t = H.trend_table(card)
    by = dict(zip(t["key"], t["amount"]))
    assert by["변동지출"] == 5800 + 87400 + 28500 - 43200  # 쿠팡 환불 차감
    assert by["기타·미분류"] == 12000
    only = H.trend_table(card, tops=["변동지출"], by="sub")
    assert set(only["key"]) == {"카페·간식", "마트·생활", "식비", "온라인쇼핑"}


def test_pg_prefix_matches_real_merchant_first():
    assert H.suggest("한국정보통신 - 채비(주)", "", "출금", 9000, source="현대카드")[0] == "교통·차량"
    assert H.suggest("토스페이먼츠 - 에스케이텔레콤(주)", "", "출금", 1000, source="현대카드")[0] == "통신"


def test_insurer_deposit_is_payout_not_negative_premium():
    assert H.suggest("메리츠홍길동", "펌뱅킹 이체", "입금", 120000)[0] == "환급·보험금"


def test_learned_person_rule_applies_only_to_outgoing():
    rules = {"홍길동": "가족지원·용돈"}
    assert H.suggest("011.홍길동", "모바일", "출금", 300000, rules)[0] == "가족지원·용돈"
    assert H.suggest("홍길동", "타행이체", "입금", 300000, rules)[0] == "이체입금"


def test_loan_is_transfer_both_ways():
    rules = {"홍길동": "빌려준 돈"}
    assert H.group_of("빌려준 돈") == "이체"
    assert H.suggest("홍길동", "", "출금", 1, rules)[0] == "빌려준 돈"
    assert H.suggest("홍길동", "", "입금", 1, rules)[0] == "빌려준 돈"   # 돌려받을 때도 같은 분류
