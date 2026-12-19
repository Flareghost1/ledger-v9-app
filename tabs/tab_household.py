# -*- coding: utf-8 -*-
"""💳 가계부 — 은행·카드 내역 업로드, 비용종류 자동 추천, 월별 지출 요약"""
import pandas as pd
import plotly.express as px
import streamlit as st

import household as H
import profile as PROFILE
import gdrive_sync as GDRIVE

_EDIT_COLS = {
    "date": st.column_config.TextColumn("날짜", disabled=True),
    "source": st.column_config.TextColumn("출처", disabled=True),
    "direction": st.column_config.TextColumn("입/출", disabled=True, width="small"),
    "amount": st.column_config.NumberColumn("금액(원)", format="%d", disabled=True),
    "merchant": st.column_config.TextColumn("가맹점·내용", disabled=True),
    "memo": st.column_config.TextColumn("적요", disabled=True),
    "category": st.column_config.SelectboxColumn("분류", options=H.CATEGORIES, required=True),
    "reason": st.column_config.TextColumn("추천 근거", disabled=True),
    "note": st.column_config.TextColumn("메모"),
}


def _fmt(n):
    return f"{n:,.0f}원"


def _upload_section(book, rules):
    st.markdown("##### ⬆️ 내역 올리기")
    st.caption("은행 거래내역 또는 신용카드 이용내역 파일(xls·xlsx·csv)을 그대로 올리세요. "
               "분류는 자동으로 추천되고, 표에서 바꾼 분류는 기억해 두었다가 다음 업로드부터 그대로 추천합니다. "
               "이미 저장한 거래는 자동으로 건너뜁니다.")
    ups = st.file_uploader("은행/카드 내역 파일 (여러 개 한꺼번에 가능)", type=["xls", "xlsx", "csv"],
                           key="hh_upload", accept_multiple_files=True)
    if not ups:
        return
    up_key = str(abs(hash(tuple(u.name for u in ups))))
    if len(ups) == 1:
        sources = [st.text_input("출처 이름", value=H.guess_source(ups[0].name), key=f"hh_src_{up_key}",
                                 help="예: 신한은행, 현대카드. 같은 거래의 중복 판별에도 쓰입니다.")]
    else:
        sources = [H.guess_source(u.name) for u in ups]
        st.caption("출처: " + ", ".join(sorted(set(sources))))
    new = pd.DataFrame(columns=H.COLS)
    total, failed = 0, []
    for u, src in zip(ups, sources):
        try:
            parsed = H.parse_statement(u.getvalue(), u.name, source=src)
        except Exception as e:
            failed.append(f"{u.name}: {e}")
            continue
        total += len(parsed)
        # 이미 저장된 거래 + 이번에 함께 올린 다른 파일의 거래와 겹치는 것은 뺀다
        fresh = H.merge_new(pd.concat([book, new], ignore_index=True), parsed)
        new = pd.concat([new, fresh], ignore_index=True)
    for f in failed:
        st.error(f"파일을 읽지 못했습니다 — {f}")
    skipped = total - len(new)
    if new.empty:
        if total:
            st.info(f"{total}건 모두 이미 가계부에 있습니다.")
        return
    new = H.apply_suggestions(new, rules)

    m = st.columns(4)
    m[0].metric("새 거래", f"{len(new)}건")
    m[1].metric("건너뜀(중복)", f"{skipped}건")
    m[2].metric("자동 분류", f"{(new['category'] != H.UNCATEGORIZED).sum()}건")
    m[3].metric("확인 필요", f"{(new['reason'].str.contains('확인') | (new['category'] == H.UNCATEGORIZED)).sum()}건")

    only_check = st.toggle("확인이 필요한 거래만 보기", value=False, key="hh_only_check")
    view = new
    if only_check:
        view = new[new["reason"].str.contains("확인") | (new["category"] == H.UNCATEGORIZED)]
    cols = ["date", "source", "direction", "amount", "merchant", "memo", "category", "reason", "note"]
    edited = st.data_editor(view[cols], column_config=_EDIT_COLS, hide_index=True, width="stretch",
                            key=f"hh_new_editor_{up_key}_{only_check}",
                            height=min(480, 38 + 35 * (len(view) + 1)))
    if st.button(f"💾 {len(new)}건 가계부에 저장", type="primary", key="hh_save_new"):
        new.loc[edited.index, ["category", "note"]] = edited[["category", "note"]]
        learned = H.learn_rules(rules, new.to_dict("records"))
        merged = pd.concat([book, new.drop(columns=["reason"])], ignore_index=True)
        H.save(merged)
        H.save_rules(rules)
        GDRIVE.autopush_toast("household.csv", "household_rules.csv")
        st.success(f"저장 완료: {len(new)}건 추가, 분류 규칙 {learned}개 학습")
        st.rerun()


def _summary_section(book):
    st.markdown("##### 📊 월별 요약")
    if book.empty:
        st.info("아직 가계부에 거래가 없습니다. 위에서 은행/카드 내역을 올려주세요.")
        return
    months = sorted(book["date"].str[:7].unique(), reverse=True)
    month = st.selectbox("월", months, key="hh_month")
    t = H.month_totals(book, month)
    m = st.columns(4)
    m[0].metric("지출", _fmt(t["expense"]))
    m[1].metric("수입", _fmt(t["income"]))
    m[2].metric("수입 − 지출", _fmt(t["income"] - t["expense"]))
    m[3].metric("미분류", f"{t['uncategorized']}건")
    st.caption("카드대금·본인계좌이체·투자/저축·현금인출은 '이체'로 보고 지출·수입에서 뺍니다 "
               "(카드 내역과 은행의 카드대금 출금이 이중으로 잡히지 않도록).")

    piv = H.monthly_summary(book)
    if piv.empty or month not in piv.columns:
        st.info("이 달에는 지출로 분류된 거래가 없습니다.")
        return
    cur = piv[month]
    cur = cur[cur != 0].sort_values(ascending=True)
    fig = px.bar(x=cur.values, y=cur.index, orientation="h", labels={"x": "지출(원)", "y": ""},
                 text=[f"{v:,.0f}" for v in cur.values])
    fig.update_layout(height=max(260, 28 * len(cur) + 80), margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, width="stretch")

    with st.expander("월 × 분류 지출표"):
        show = piv[sorted(piv.columns, reverse=True)].copy()
        show.loc["합계"] = show.sum()
        st.dataframe(show.style.format("{:,.0f}"), width="stretch")


def _ledger_section(book, rules):
    st.markdown("##### ✏️ 저장된 내역 고치기")
    if book.empty:
        return
    months = ["전체"] + sorted(book["date"].str[:7].unique(), reverse=True)
    c1, c2, c3 = st.columns([1, 1, 2])
    month = c1.selectbox("월", months, key="hh_edit_month")
    cat = c2.selectbox("분류", ["전체"] + H.CATEGORIES, key="hh_edit_cat")
    q = c3.text_input("가맹점 검색", key="hh_edit_q")
    view = book
    if month != "전체":
        view = view[view["date"].str.startswith(month)]
    if cat != "전체":
        view = view[view["category"] == cat]
    if q:
        view = view[view["merchant"].str.contains(q, case=False, na=False)]
    cols = ["date", "source", "direction", "amount", "merchant", "memo", "category", "note"]
    edited = st.data_editor(view[cols], column_config=_EDIT_COLS, hide_index=True, width="stretch",
                            key=f"hh_book_editor_{month}_{cat}_{q}",
                            height=min(420, 38 + 35 * (len(view) + 1)))
    c1, c2 = st.columns(2)
    apply_same = c1.checkbox("같은 가맹점의 다른 거래도 함께 바꾸기", value=True, key="hh_apply_same")
    if c2.button("💾 변경 저장", key="hh_save_book"):
        changed = edited[(edited["category"] != view["category"]) | (edited["note"] != view["note"])]
        book.loc[changed.index, ["category", "note"]] = changed[["category", "note"]]
        rows = book.loc[changed.index].to_dict("records")
        learned = H.learn_rules(rules, rows)
        n_extra = 0
        if apply_same:
            for r in rows:
                key = H.normalize_key(r["merchant"])
                if not key:
                    continue
                mask = (book["merchant"].map(H.normalize_key) == key) & (book["category"] != r["category"])
                n_extra += int(mask.sum())
                book.loc[mask, "category"] = r["category"]
        H.save(book)
        H.save_rules(rules)
        GDRIVE.autopush_toast("household.csv", "household_rules.csv")
        st.success(f"{len(changed)}건 수정, 같은 가맹점 {n_extra}건 함께 변경, 규칙 {learned}개 학습")
        st.rerun()

    with st.expander(f"🧠 학습된 분류 규칙 ({len(rules)}개)"):
        st.caption("가맹점 이름(숫자·기호 제거)과 분류의 짝입니다. 잘못 배운 규칙은 행을 지우고 저장하세요.")
        rdf = pd.DataFrame(sorted(rules.items()), columns=["key", "category"])
        r_edit = st.data_editor(rdf, num_rows="dynamic", hide_index=True, width="stretch", key="hh_rules_editor",
                                column_config={
                                    "key": st.column_config.TextColumn("가맹점 키"),
                                    "category": st.column_config.SelectboxColumn("분류", options=H.CATEGORIES)})
        if st.button("💾 규칙 저장", key="hh_rules_save"):
            new_rules = {str(k): str(v) for k, v in zip(r_edit["key"], r_edit["category"])
                         if str(k or "").strip() and str(v or "").strip() and str(v) != "None"}
            H.save_rules(new_rules)
            GDRIVE.autopush_toast("household_rules.csv")
            st.success(f"규칙 {len(new_rules)}개 저장")
            st.rerun()

    st.download_button("⬇ 가계부 내려받기 (household.csv)",
                       book.to_csv(index=False).encode("utf-8-sig"), "household.csv", mime="text/csv")


def render(ctx):
    st.markdown("#### 💳 가계부")
    st.caption(f"현재 프로필: **{PROFILE.get_profile()}**. 투자 거래원장과 분리된 생활비 장부입니다. "
               "여기 내용은 투자 현황·세금 계산에 영향을 주지 않습니다.")
    book = H.load()
    rules = H.load_rules()
    _upload_section(book, rules)
    st.divider()
    _summary_section(book)
    st.divider()
    _ledger_section(book, rules)
