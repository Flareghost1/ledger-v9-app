# -*- coding: utf-8 -*-
"""pytest 공통 설정.
· src/ 모듈은 패키지가 아니라 평면 import(`import ledger`)를 쓰므로 sys.path에 추가한다.
· 테스트는 공개 저장소의 가짜 샘플 데이터(data/샘플/)만 사용한다. 실제 데이터(data/본인/)는 절대 읽지 않는다.
· 네트워크(yfinance 시세·환율)를 타지 않도록 prices 조회 함수를 막아둔다.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

SAMPLE_DIR = ROOT / "data" / "샘플"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    import prices

    def _blocked(*a, **k):
        raise RuntimeError("테스트 중 네트워크 시세 조회 금지")

    monkeypatch.setattr(prices, "fx_usdkrw", _blocked)
    monkeypatch.setattr(prices, "live_price", _blocked)
    import ledger
    ledger._FX_FALLBACK_CACHE.clear()


@pytest.fixture
def sample_dir():
    return SAMPLE_DIR


@pytest.fixture
def sample_ledger():
    import ledger
    return ledger.Ledger(SAMPLE_DIR)


def make_txn(**kw):
    """합성 거래 1줄. 원장 CSV 컬럼 기본값을 채워준다."""
    base = dict(txn_id="", date="", settle_date="", owner="본인", account="테스트계좌",
                asset_id="", asset_class="", type="", qty="", price="", ccy="KRW", fx="1",
                fx_type="", amount_ccy="", fee="", tax="", link_id="", tag="", note="")
    base.update({k: ("" if v is None else str(v)) for k, v in kw.items()})
    return base


@pytest.fixture
def txn():
    return make_txn
