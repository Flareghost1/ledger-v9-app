# -*- coding: utf-8 -*-
"""원장 재생(ledger.Ledger) — 평균단가·현금잔고 테스트.
기대값은 2026-12-14 시점 코드의 실제 동작을 고정한 것이며, 손계산으로 검산했다."""
import pytest

import ledger

ASSETS = {
    "AAA": dict(asset_id="AAA", asset_class="US_STOCK", tax_exempt="N", price_source="manual"),
    "KKK": dict(asset_id="KKK", asset_class="KR_STOCK", tax_exempt="N", price_source="manual"),
}


def _L(txns):
    return ledger.Ledger(data_dir="/nonexistent", txns=txns, assets=ASSETS, accounts={})


def _pos(L, owner, acct, aid):
    for p in L.positions_list():
        if (p["owner"], p["account"], p["asset_id"]) == (owner, acct, aid):
            return p
    raise AssertionError(f"포지션 없음: {owner} {acct} {aid}")


# ── 샘플 원장 전체: 평균단가 ──
@pytest.mark.parametrize("owner,acct,aid,qty,avg,cost_krw", [
    ("본인", "신한증권", "AAPL", 500, 290, 203_000_000),       # 500×290×1400
    ("본인", "신한증권", "MSFT", 45, 420, 26_460_000),
    ("본인", "신한증권", "GOOG", 50, 300, 21_000_000),
    ("본인", "신한증권", "QQQ", 20, 480, 13_440_000),          # 30주 중 10주 매도 후 잔량
    ("본인", "신한증권", "BOND_FX.브라질2031", 700_000, 0.95, 191_520_000),   # ×288
    ("본인", "신한증권", "BOND_FX.브라질2035신규", 700_000, 0.90, 182_700_000),  # ×290
    ("본인", "신한증권", "BOND_KR.국고채015003609", 50_000_000, 0.95, 47_500_000),
    ("본인", "삼성증권", "494300.KS", 35_500, 9_000, 319_500_000),
    ("본인", "삼성증권", "483280.KS", 14_500, 11_200, 162_400_000),
    ("본인", "삼성증권", "088980.KS", 9_500, 9_800, 93_100_000),
    ("본인", "삼성증권", "005930.KS", 200, 70_000, 14_000_000),
    ("배우자", "배우자증권", "005930.KS", 100, 65_000, 6_500_000),
])
def test_sample_positions_avg_cost(sample_ledger, owner, acct, aid, qty, avg, cost_krw):
    p = _pos(sample_ledger, owner, acct, aid)
    assert p["qty"] == pytest.approx(qty)
    assert p["avg_cost"] == pytest.approx(avg)
    assert p["cost_krw"] == pytest.approx(cost_krw)


def test_sample_position_count_and_no_warnings(sample_ledger):
    assert len(sample_ledger.positions_list()) == 12
    assert sample_ledger.warnings == []


# ── 샘플 원장 전체: 현금잔고 ──
def test_sample_cash_balances(sample_ledger):
    cash = {(c["owner"], c["account"], c["ccy"]): c["amount"] for c in sample_ledger.cash_list()}
    assert cash == pytest.approx({
        # BALANCE 1,800만 + 브라질 쿠폰 994만×4 + 국고채 (375,000−57,750)×2
        ("본인", "신한증권", "KRW"): 58_394_500,
        # BALANCE $5,000 + 미국배당 세후 $623.33×4 + QQQ 매도 ($5,600 − $5)
        ("본인", "신한증권", "USD"): 13_088.32,
        # BALANCE 1,200만 + 커버드콜 세후 (4,200,865+1,784,848)×12개월 + 맥쿼리 2,640,757×2
        ("본인", "삼성증권", "KRW"): 89_110_070,
        ("배우자", "배우자증권", "KRW"): 10_000_000,
    })


def test_sample_realized_qqq(sample_ledger):
    assert len(sample_ledger.realized) == 1
    r = sample_ledger.realized[0]
    assert (r["asset_id"], r["qty"], r["avg"], r["fx"]) == ("QQQ", 10, 480, 1435)
    # 양도가액 560×10×1435 = 8,036,000 − 취득가액 480×10×1400 = 6,720,000 − 수수료 $5×1435 = 7,175
    assert r["pnl_krw"] == pytest.approx(1_308_825)


# ── 합성 원장: 이동평균 단가 ──
def test_moving_average_buy_sell_buy(txn):
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="OPEN_CASH", amount_ccy=10_000_000),
        txn(txn_id="2", date="2026-01-03", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="BUY", qty=10, price=1000),
        txn(txn_id="3", date="2026-01-04", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="BUY", qty=30, price=2000),
        txn(txn_id="4", date="2026-01-05", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="SELL", qty=20, price=3000, fee=100),
        txn(txn_id="5", date="2026-01-06", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="BUY", qty=20, price=4000),
    ])
    p = _pos(L, "본인", "A", "KKK")
    # 평단 (10×1000+30×2000)/40 = 1750 → 20주 매도 후 20주@1750 → 20주@4000 추가 → 2875
    assert p["qty"] == 40
    assert p["avg_cost"] == pytest.approx(2875)
    assert L.realized[0]["pnl_krw"] == pytest.approx((3000 - 1750) * 20 - 100)
    # 현금: 1,000만 − 1만 − 6만 + (6만−100) − 8만
    assert L.cash[("본인", "A", "KRW")] == pytest.approx(10_000_000 - 10_000 - 60_000 + 59_900 - 80_000)


def test_sell_more_than_held_is_capped(txn):
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="OPEN_POS", qty=5, price=100),
        txn(txn_id="2", date="2026-01-03", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="SELL", qty=8, price=200, amount_ccy=1000),
    ])
    assert L.realized[0]["qty"] == 5
    assert L.positions_list() == []


def test_buy_deducts_cash_and_open_pos_does_not(txn):
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="OPEN_POS", qty=10, price=100),
        txn(txn_id="2", date="2026-01-03", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="BUY", qty=10, price=100, fee=10),
    ])
    assert L.cash[("본인", "A", "KRW")] == pytest.approx(-1010)
    assert any("음수 현금잔고" in w for w in L.warnings)


def test_balance_applies_last_on_same_day(txn):
    """BALANCE는 같은 날 txn_id 순서와 무관하게 마지막에 적용되어 확정 잔고가 된다."""
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="CASH.KRW", asset_class="CASH",
            type="BALANCE", amount_ccy=500_000),
        txn(txn_id="2", date="2026-01-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="BUY", qty=1, price=100_000),
        txn(txn_id="3", date="2026-01-03", account="A", asset_id="CASH.KRW", asset_class="CASH",
            type="DEPOSIT", amount_ccy=1_000),
    ])
    assert L.cash[("본인", "A", "KRW")] == pytest.approx(501_000)


def test_multiple_balance_rows_same_day_are_summed(txn):
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="CASH.KRW", asset_class="CASH",
            type="DEPOSIT", amount_ccy=9_999_999),
        txn(txn_id="2", date="2026-01-03", account="A", asset_id="CASH.KRW", asset_class="CASH",
            type="BALANCE", amount_ccy=300),
        txn(txn_id="3", date="2026-01-03", account="A", asset_id="RP", asset_class="CASH",
            type="BALANCE", amount_ccy=700),
    ])
    assert L.cash[("본인", "A", "KRW")] == pytest.approx(1_000)


def test_history_tag_skipped_but_kept_for_gift(txn):
    L = _L([
        txn(txn_id="1", date="2020-01-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="GIFT_IN", qty=10, price=100, tag="HISTORY"),
    ])
    assert L.positions_list() == []
    assert len(L.gift_history) == 1


def test_usd_dividend_cash_and_income(txn):
    L = _L([
        txn(txn_id="1", date="2026-02-20", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="DIVIDEND", ccy="USD", fx=1400, amount_ccy=100, tax=15),
    ])
    assert L.cash[("본인", "A", "USD")] == pytest.approx(85)           # 세후 달러 입금
    assert L.income[0]["amount_krw"] == pytest.approx(140_000)          # 금융소득은 세전 원화


def test_missing_fx_never_falls_back_to_one(txn):
    """외화거래 fx 공란 → 근사환율(USD 1450) 사용, 1.0으로 떨어지면 안 된다."""
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="OPEN_POS", qty=1, price=100, ccy="USD", fx=""),
    ])
    p = _pos(L, "본인", "A", "AAA")
    assert p["cost_krw"] == pytest.approx(145_000)
    assert p["has_todo"] is True


def test_sell_fee_and_tax_in_foreign_ccy_are_converted(txn):
    """USD 매도의 fee/tax는 달러 단위 → 매도일 환율로 원화 환산해 차감한다."""
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="OPEN_POS", qty=10, price=100, ccy="USD", fx=1400),
        txn(txn_id="2", date="2026-02-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="SELL", qty=10, price=100, ccy="USD", fx=1400, amount_ccy=1000, fee=5, tax=1),
    ])
    assert L.realized[0]["pnl_krw"] == pytest.approx(-6 * 1400)
    assert L.cash[("본인", "A", "USD")] == pytest.approx(994)
