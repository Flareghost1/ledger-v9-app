# -*- coding: utf-8 -*-
"""세법 엔진(tax_rules) — 해외주식 양도세·금융소득종합과세 테스트.
기대값은 2026-12-14 시점 코드의 실제 동작을 고정한 것이며, 손계산으로 검산했다."""
from datetime import date

import pytest

import ledger
import tax_rules as T

ASSETS = {"AAA": dict(asset_id="AAA", asset_class="US_STOCK", tax_exempt="N", price_source="manual"),
          "KKK": dict(asset_id="KKK", asset_class="KR_STOCK", tax_exempt="N", price_source="manual")}


def _L(txns):
    return ledger.Ledger(data_dir="/nonexistent", txns=txns, assets=ASSETS, accounts={})


# ── §4.3 해외주식 양도세: 샘플 ──
def test_capital_gains_sample_2026(sample_ledger):
    cg = T.capital_gains(sample_ledger, 2026)
    assert cg["n_sells"] == 1
    assert cg["realized_pnl"] == pytest.approx(1_308_825)
    assert cg["deduct"] == 2_500_000
    assert cg["taxable"] == 0       # 250만 공제 이하
    assert cg["tax"] == 0
    assert cg["year_boundary_warnings"] == []


def test_capital_gains_sample_2025_no_sells(sample_ledger):
    cg = T.capital_gains(sample_ledger, 2025)
    assert (cg["n_sells"], cg["realized_pnl"], cg["tax"]) == (0, 0, 0)


# ── §4.3 해외주식 양도세: 합성 ──
def _us_trades(txn, *sells):
    rows = [txn(txn_id="0", date="2026-01-02", account="A", asset_id="AAA", asset_class="US_STOCK",
                type="OPEN_POS", qty=100, price=100, ccy="USD", fx=1300),
            txn(txn_id="0k", date="2026-01-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
                type="OPEN_POS", qty=100, price=10_000)]
    return rows + list(sells)


def test_capital_gains_netting_deduction_and_rate(txn):
    L = _L(_us_trades(txn,
        txn(txn_id="1", date="2026-03-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="SELL", qty=50, price=200, ccy="USD", fx=1400, amount_ccy=10_000),   # 14,000,000 − 6,500,000
        txn(txn_id="2", date="2026-04-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="SELL", qty=10, price=50, ccy="USD", fx=1400, amount_ccy=500),       # 700,000 − 1,300,000
        txn(txn_id="3", date="2026-04-02", account="A", asset_id="KKK", asset_class="KR_STOCK",
            type="SELL", qty=10, price=90_000, amount_ccy=900_000),                  # 국내주식 → 제외
    ))
    cg = T.capital_gains(L, 2026)
    assert cg["n_sells"] == 2
    assert cg["realized_pnl"] == pytest.approx(6_900_000)
    assert cg["taxable"] == pytest.approx(4_400_000)
    assert cg["tax"] == pytest.approx(968_000)       # 22%


def test_capital_gains_net_loss_no_negative_tax(txn):
    L = _L(_us_trades(txn,
        txn(txn_id="1", date="2026-03-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="SELL", qty=10, price=50, ccy="USD", fx=1400, amount_ccy=500),
    ))
    cg = T.capital_gains(L, 2026)
    # 달러 기준으론 −$500 손실, 원화로는 환율 상승분이 일부 상쇄: 700,000 − 1,300,000
    assert cg["realized_pnl"] == pytest.approx(-600_000)
    assert cg["taxable"] == 0 and cg["tax"] == 0


def test_capital_gains_settle_date_decides_tax_year(txn):
    L = _L(_us_trades(txn,
        txn(txn_id="1", date="2026-12-30", settle_date="2027-01-02", account="A", asset_id="AAA",
            asset_class="US_STOCK", type="SELL", qty=50, price=200, ccy="USD", fx=1400, amount_ccy=10_000),
    ))
    assert T.capital_gains(L, 2026)["n_sells"] == 0
    cg27 = T.capital_gains(L, 2027)
    assert cg27["n_sells"] == 1
    assert cg27["tax"] == pytest.approx((7_500_000 - 2_500_000) * 0.22)
    assert len(cg27["year_boundary_warnings"]) == 1


def test_capital_gains_uses_acquisition_fx(txn):
    """취득가액은 취득일 환율, 양도가액은 매도일 환율 — 환차익도 과세 대상."""
    L = _L(_us_trades(txn,
        txn(txn_id="1", date="2026-03-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="SELL", qty=50, price=200, ccy="USD", fx=1400, amount_ccy=10_000),
    ))
    # 양도가액 50×200×1400 = 14,000,000 / 취득가액 50×100×1300 = 6,500,000 → 7,500,000
    assert T.capital_gains(L, 2026)["realized_pnl"] == pytest.approx(7_500_000)


def test_capital_gains_mixed_fx_lots_use_average_krw_cost(txn):
    """환율이 다른 두 로트 → 원화 평균취득가(이동평균)로 계산."""
    L = _L([
        txn(txn_id="1", date="2026-01-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="OPEN_POS", qty=10, price=100, ccy="USD", fx=1300),          # 1,300,000
        txn(txn_id="2", date="2026-02-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="BUY", qty=10, price=100, ccy="USD", fx=1500),               # 1,500,000
        txn(txn_id="3", date="2026-03-02", account="A", asset_id="AAA", asset_class="US_STOCK",
            type="SELL", qty=10, price=100, ccy="USD", fx=1450, amount_ccy=1000),
    ])
    # 1,450,000 − (2,800,000/20 × 10 = 1,400,000)
    assert T.capital_gains(L, 2026)["realized_pnl"] == pytest.approx(50_000)


# ── §4.4 금융소득 ──
def test_financial_income_sample_2025(sample_ledger):
    fi = T.financial_income(sample_ledger, 2025)
    # 커버드콜 (4,965,562+2,109,750)×5개월 + 맥쿼리 3,121,462 + 국고채 375,000
    # + 미국배당 세전 $736.80×1442×2회 · 브라질국채 쿠폰은 비과세라 제외
    assert fi["total"] == pytest.approx(40_997_953.2)
    assert fi["n"] == 18
    assert fi["over"] is True
    assert fi["ratio"] == pytest.approx(40_997_953.2 / 20_000_000)


def test_financial_income_sample_2026(sample_ledger):
    fi = T.financial_income(sample_ledger, 2026)
    assert fi["total"] == pytest.approx(55_148_577.2)
    assert fi["n"] == 22
    assert fi["over"] is True


def test_financial_income_excludes_tax_exempt(sample_ledger):
    exempt = [i for i in sample_ledger.income if i["tax_exempt"]]
    assert len(exempt) == 4                     # 브라질 2종 × 2회
    assert sum(i["amount_krw"] for i in exempt) == pytest.approx(39_760_000)


# ── 비교과세 / 누진세 ──
@pytest.mark.parametrize("base,expected", [
    (0, 0), (-1, 0),
    (14_000_000, 840_000),
    (50_000_000, 6_240_000),
    (80_000_000, 13_440_000),
    (88_000_000, 15_360_000),
    (150_000_000, 37_060_000),
])
def test_progressive_tax(base, expected):
    assert T._progressive_tax(base) == pytest.approx(expected)


def test_comprehensive_tax_at_threshold_is_separate():
    r = T.comprehensive_income_tax(80_000_000, 20_000_000)
    assert r["extra_tax"] == 0 and r["method"] == "분리과세로 종결"


def test_comprehensive_tax_sample_2026():
    r = T.comprehensive_income_tax(80_000_000, 55_148_577.2)
    # 일반: 누진(115,148,577.2)=24,862,002.02 + 2,800,000 = 27,662,002.02
    # 하한: 13,440,000 + 7,720,800.81 = 21,160,800.81 → 차액 6,501,201.21 × 1.1
    assert r["method"] == "일반산출"
    assert r["taxable_excess"] == pytest.approx(35_148_577.2)
    assert r["extra_tax"] == pytest.approx(7_151_321.33, abs=0.01)


def test_comprehensive_tax_floor_when_no_other_income():
    r = T.comprehensive_income_tax(0, 55_148_577.2)
    assert r["method"] == "비교과세 하한"
    assert r["extra_tax"] == 0


def test_load_other_income_sample(sample_dir):
    total, rows = T.load_other_income(2026, sample_dir)
    assert total == 80_000_000 and len(rows) == 1
    assert T.load_other_income(2025, sample_dir) == (0, [])


def test_financial_income_full_sample(sample_ledger):
    r = T.financial_income_full(sample_ledger, today=date(2026, 12, 14), other_income=80_000_000)
    assert r["ytd"]["taxable"] == pytest.approx(55_148_577.2)
    assert r["ytd"]["separate"] == 20_000_000
    assert r["ytd"]["comprehensive"] == pytest.approx(35_148_577.2)
    assert r["ytd"]["exempt"] == pytest.approx(19_880_000)
    assert r["est"] == r["ytd"]               # positions/fx 미지정 → 연말예상 = YTD
    assert r["extra_tax"] == pytest.approx(7_151_321.33, abs=0.01)
    assert r["over"] is True and r["other_income_missing"] is False
