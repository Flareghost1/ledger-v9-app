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
    ["2026.12.04", "본인", "쿠팡", "43,200", "일시불", "취소"],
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
    assert len(df) == 5                       # 합계 행 제외
    assert df.iloc[0]["date"] == "2026-12-01"
    assert df.iloc[0]["amount"] == 5800
    assert df.iloc[3]["direction"] == "입금"  # 취소 → 환불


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
    ("유엔난민기구", "CMS지급", "출금", 30000, "경조사·기부"),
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
    # 스타벅스 5,800 + 이마트 87,400 + 배민 28,500 − 쿠팡 취소 43,200 (미분류 12,000은 제외)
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
