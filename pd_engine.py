# ==================================================================
# Markov-chain PD engine. EXPLANATORY BASE ONLY - not audit-ready, see README.
# ==================================================================
import numpy as np
import pandas as pd
from xlsxwriter.utility import xl_col_to_name

# column headers expected in the account snapshot file - map your own export's headers here
COL_ID, COL_BALANCE, COL_RATE = 'account_id', 'balance', 'interest_rate'
COL_INSTALMENT, COL_COLLATERAL, COL_RATING = 'installment', 'collateral', 'rating'

H = 360
# non-grade status codes expected in the monthly rating cells - set these to match your own ratings file
STATUS_NOT_ON_BOOK, STATUS_CLOSED = 'NOT_ON_BOOK', 'CLOSED'
SEG_OF = lambda p: p
def apply_accrual_adjustment(ob, pv_base):
    """USER-IMPLEMENTED. `ob` is the account-level frame (columns include product, grade, ClearBalance,
    InterestRate, Installment, Nominal ECL). `pv_base` is a Series, indexed like `ob`, holding the
    discounted nominal ECL before any adjustment. Return a tuple of two Series indexed like `ob`:
    (the adjusted nominal ECL, the adjusted discounted ECL)."""
    raise NotImplementedError("Implement apply_accrual_adjustment() with your own accrual treatment.")


def apply_collateral_relief(ob, haircut_rate):
    """USER-IMPLEMENTED. `ob` is the account-level frame (columns include product, grade, ClearBalance,
    Collateral, PresentValue). Return a Series, indexed like `ob`, of the loss after collateral."""
    raise NotImplementedError("Implement apply_collateral_relief() with your own collateral treatment.")


def apply_recovery(ob, recovery_rate):
    """USER-IMPLEMENTED. `ob` now also has 'Collateral Relief'. Return a Series, indexed like `ob`,
    of the loss after recoveries."""
    raise NotImplementedError("Implement apply_recovery() with your own recovery treatment.")


def cum_default(P, h):
    M, out = np.eye(6), np.zeros((h + 1, 4))
    for k in range(1, h + 1):
        M = M @ P
        out[k] = M[:4, 4]
    return out


def list_available_valuation_months(ratings_path, sheet=0):
    """Month columns available in the ratings file, as 'YYYY-MM' strings, oldest first."""
    df = pd.read_excel(ratings_path, sheet_name=sheet, nrows=0, engine="calamine")
    month_cols = list(df.columns[2:])
    return [pd.Timestamp(c).strftime('%Y-%m') for c in month_cols]


def max_lookback_years(valuation_month, ratings_path, sheet=0):
    """Whole years of transition history available up to and including the valuation month."""
    months = list_available_valuation_months(ratings_path, sheet)
    v_label = pd.Timestamp(valuation_month).strftime('%Y-%m')
    v_idx = months.index(v_label)
    return max(1, (v_idx + 1) // 12)


def generate_pd_loanbook(valuation_month, lookback_years, recovery_rate, collateral_haircut_rate,
                         ratings_path, other_account_path, other_account_sheet=None,
                         output_path=None, verbose=True):
    """
    Build the account-level workbook as of `valuation_month` ('YYYY-MM'). `lookback_years` is a whole
    number of years, or 'Full', of transition history used to estimate the per-product Markov matrices.
    `collateral_haircut_rate` and `recovery_rate` are passed to your own apply_collateral_relief() and
    apply_recovery(). All of these must be provided. Returns the saved workbook's path.
    """
    def _log(*a):
        if verbose:
            print(*a)

    for _hook in (apply_accrual_adjustment, apply_collateral_relief, apply_recovery):
        try:
            _hook(pd.DataFrame(), pd.Series(dtype=float))
        except NotImplementedError as e:
            raise NotImplementedError(f"{e} This model does not ship with that step.") from None
        except Exception:
            pass
    valuation_month = pd.Timestamp(valuation_month).strftime('%Y-%m')

    # ---------- 1. load & structure, truncated to the valuation month (no look-ahead) ----------
    df = pd.read_excel(ratings_path, sheet_name=0, engine="calamine")
    cols = list(df.columns)
    df = df.rename(columns={cols[0]: 'product_id', cols[1]: 'account_id'})
    all_month_cols = list(df.columns[2:])
    all_month_labels = [pd.Timestamp(c).strftime('%Y-%m') for c in all_month_cols]
    if valuation_month not in all_month_labels:
        raise ValueError(f"'{valuation_month}' is not one of the available months "
                          f"({all_month_labels[0]}..{all_month_labels[-1]})")
    v_idx = all_month_labels.index(valuation_month)
    month_cols = all_month_cols[:v_idx + 1]
    N = len(month_cols)

    # ---------- 2. encode & clean ----------
    CODE = {STATUS_NOT_ON_BOOK.upper(): 0, '1': 1, '2': 2, '3': 3, '4': 4, '5': 5, STATUS_CLOSED.upper(): 6}
    Gs = np.char.strip(np.char.upper(df[month_cols].to_numpy(dtype=object).astype(str)))
    S = np.full(Gs.shape, -1, dtype=np.int8)
    for k, v in CODE.items():
        S[Gs == k] = v
    assert (S != -1).all(), "unmappable rating cells"
    idx = np.arange(N)[None, :]

    isnum = (S >= 1) & (S <= 5)
    has_num = isnum.any(1)
    first_num = np.where(has_num, isnum.argmax(1), N)
    first_def = np.where((S == 5).any(1), (S == 5).argmax(1), N)
    iscl = (S == 6) & (idx >= first_num[:, None])
    first_cl = np.where(iscl.any(1), iscl.argmax(1), N)
    t_end = np.minimum(first_def, first_cl)

    keep = has_num & (first_num != first_def)
    stop = np.where(t_end < N, t_end, N - 1)

    # ---------- 3. transition pairs, restricted to the lookback window ----------
    if lookback_years == 'Full':
        lookback_start_idx = 0
    else:
        cutoff = pd.Period(valuation_month, freq='M') - int(lookback_years) * 12
        month_periods = pd.PeriodIndex(month_cols, freq='M')
        ge = np.nonzero(month_periods >= cutoff)[0]
        lookback_start_idx = int(ge[0]) if len(ge) else N - 1

    vm = (keep[:, None] & (idx[:, :N - 1] >= first_num[:, None]) & (idx[:, :N - 1] < stop[:, None])
          & (idx[:, :N - 1] >= lookback_start_idx))
    ri, ti = np.nonzero(vm)
    frm, to = S[ri, ti], S[ri, ti + 1]
    f = np.where(frm == 6, 5, frm - 1).astype(np.int64)
    t = np.where(to == 6, 5, to - 1).astype(np.int64)
    prod = df['product_id'].to_numpy()[ri]
    seg = np.array([SEG_OF(p) for p in prod])

    Call = np.bincount(f * 6 + t, minlength=36).reshape(6, 6)
    assert Call[4:].sum() == 0

    n_all = Call[:4].sum(1)
    P_pool = np.zeros((6, 6))
    P_pool[:4] = Call[:4] / n_all[:, None]
    P_pool[4, 4] = P_pool[5, 5] = 1.0
    cpool = cum_default(P_pool, 12)
    window_from = month_cols[lookback_start_idx]
    window_to = month_cols[-2] if N >= 2 else month_cols[-1]
    _log(f"Valuation month: {valuation_month} | lookback: {lookback_years} "
         f"| window: {window_from:%Y-%m}..{window_to:%Y-%m} (destinations to {valuation_month})")
    _log("Pooled check | hazards %:", (P_pool[:4, 4] * 100).round(3), "| pd12 %:", (cpool[12] * 100).round(3))

    # ---------- 4. segment matrices ----------
    segP = {}
    products = sorted(pd.unique(seg))
    _log(f"\nSegment matrices (per-product, {len(products)} products):")
    for sg in products:
        mk = seg == sg
        Cs = np.bincount(f[mk] * 6 + t[mk], minlength=36).reshape(6, 6).astype(float)
        ns = Cs[:4].sum(1)
        zero = ns == 0
        Ps = np.zeros((6, 6))
        Ps[:4][~zero] = Cs[:4][~zero] / ns[~zero, None]
        Ps[np.nonzero(zero)[0], np.nonzero(zero)[0]] = 1.0
        Ps[4, 4] = Ps[5, 5] = 1.0
        sparse = ','.join(f'g{g + 1}={n}' for g, n in enumerate(ns) if n < 100)
        flag = f"  [SPARSE: {sparse}]" if sparse else ""
        if Cs[:4, 4].sum() == 0:
            # no observed move to default at all -> every PD would be 0; use the pooled matrix instead
            Ps = P_pool.copy()
            flag += "  [FALLBACK: pooled matrix - no observed defaults]"
        segP[sg] = (Ps, cum_default(Ps, H), ns.astype(int))
        _log(f"  {sg:<5} pairs {int(mk.sum()):>7,} | row n {ns.astype(int)} "
             f"| h->5 % {(Ps[:4, 4] * 100).round(3)} | pd12 % {(segP[sg][1][12] * 100).round(3)}{flag}")

    # ---------- 5. open book ----------
    open_mask = keep & (S[:, N - 1] >= 1) & (S[:, N - 1] <= 4)
    cured_mask = open_mask & (t_end < N)
    gr = S[open_mask, N - 1].astype(int)
    assert ((gr >= 1) & (gr <= 4)).all()
    ids, prods = df['account_id'].to_numpy(), df['product_id'].to_numpy()
    def5_mask = keep & (S[:, N - 1] == 5)      # stage 5: currently defaulted, still on book
    _log(f"\nOpen book: {open_mask.sum():,} (incl. {cured_mask.sum():,} cured-from-default) "
         f"| stage-5 (defaulted, on book) {def5_mask.sum():,}")
    ob_export = pd.concat([
        pd.DataFrame({'account_id': ids[open_mask], 'product': prods[open_mask], 'grade': gr}),
        pd.DataFrame({'account_id': ids[def5_mask], 'product': prods[def5_mask], 'grade': 5}),
    ], ignore_index=True)

    # ---------- 5c. bring in ClearBalance / Rating / InterestRate / Installment / Collateral ----------
    sheet_name = other_account_sheet
    if sheet_name is None:
        xl = pd.ExcelFile(other_account_path, engine="calamine")
        sheet_name = xl.sheet_names[0]     # only one snapshot exists today; picked automatically
    oad = pd.read_excel(other_account_path, sheet_name=sheet_name, engine="calamine")
    oad_dupe_ids = set(oad.loc[oad[COL_ID].duplicated(keep=False), COL_ID])
    oad_u = (oad[~oad[COL_ID].isin(oad_dupe_ids)]
             .set_index(COL_ID)[[COL_BALANCE, COL_RATING, COL_RATE, COL_INSTALMENT, COL_COLLATERAL]]
             .rename(columns={COL_BALANCE: 'ClearBalance', COL_RATING: 'Rating',
                              COL_RATE: 'InterestRate', COL_INSTALMENT: 'Installment',
                              COL_COLLATERAL: 'Collateral'}))
    ob_export = ob_export.merge(oad_u, how='left', left_on='account_id', right_index=True)
    no_src = ob_export['ClearBalance'].isna()
    if no_src.all():
        _log(f"\nNote: the account snapshot, sheet '{sheet_name}' does not match the selected "
             f"valuation month ({valuation_month}) - ClearBalance/Collateral/InterestRate/Installment "
             f"and everything derived from them will be blank for every account.")
    _log(f"\nAccount snapshot: matched {int((~no_src).sum()):,} | unmatched/held-back "
         f"{int(no_src.sum()):,} {sorted(int(a) for a in ob_export.loc[no_src, 'account_id'])}")
    # only overwrite where the snapshot actually has a value - a blank Rating keeps the ratings-file grade
    has_rating = ob_export['Rating'].notna()
    ob_export.loc[has_rating, 'grade'] = ob_export.loc[has_rating, 'Rating']
    ob_export = ob_export.drop(columns=['Rating'])

    # ---------- 5d. grade after the snapshot overwrite ----------
    grade_f = ob_export['grade'].to_numpy().astype(int)

    i_m = ob_export['InterestRate'] / 12
    ob_export['RemainingTerm'] = (-np.log(1 - ob_export['ClearBalance'] * i_m / ob_export['Installment'])
                                   / np.log(1 + i_m))

    ceil_rt = np.ceil(ob_export['RemainingTerm'].to_numpy())
    ob_export['ifrs9_rt'] = np.where(
        grade_f == 5, 1.0,
        np.where(np.isin(grade_f, [1, 2]), np.clip(ceil_rt, 1, 12), np.maximum(ceil_rt, 1)))

    ob_export = ob_export[
        ['account_id', 'product', 'grade', 'ClearBalance', 'Collateral', 'InterestRate',
         'Installment', 'RemainingTerm', 'ifrs9_rt']]

    # ---------- 6. ECL ----------
    segMPD = {sg: np.diff(segP[sg][1], axis=0, prepend=0) for sg in segP}

    def _nominal_ecl(row):
        b, i, inst, rt, g, p = (row['ClearBalance'], row['InterestRate'], row['Installment'],
                                 row['RemainingTerm'], row['grade'], row['product'])
        if g == 5:
            # already defaulted: 100% of ClearBalance, needs no rate/instalment/term (0% accounts included)
            return pd.Series({'Nominal ECL': b, 'PV_base': b})
        if pd.isna(b) or pd.isna(i) or pd.isna(inst) or pd.isna(rt):
            return pd.Series({'Nominal ECL': np.nan, 'PV_base': np.nan})
        n = int(np.clip(np.ceil(rt), 1, H))
        horizon = min(12, n) if g in (1, 2) else n
        i_eff = (1 + i) ** (1 / 12) - 1
        t_arr = np.arange(1, horizon + 1)
        m_arr = n - t_arr
        a = m_arr.astype(float) if i_eff == 0 else (1 - (1 + i_eff) ** (-m_arr.astype(float))) / i_eff
        mpd = segMPD[p][t_arr, int(g) - 1]
        terms = mpd * inst * a
        v_t = np.ones_like(t_arr, dtype=float) if i_eff == 0 else (1 + i_eff) ** (-t_arr.astype(float))
        return pd.Series({'Nominal ECL': float(np.sum(terms)), 'PV_base': float(np.sum(terms * v_t))})

    _ecl_res = ob_export.apply(_nominal_ecl, axis=1)
    ob_export['Nominal ECL'] = _ecl_res['Nominal ECL']

    ob_export['Accrual Adjustment'], ob_export['PresentValue'] = apply_accrual_adjustment(
        ob_export, _ecl_res['PV_base'])

    ob_export['Collateral Relief'] = apply_collateral_relief(ob_export, collateral_haircut_rate)
    ob_export['Recovery'] = apply_recovery(ob_export, recovery_rate)

    window_label = 'Full' if lookback_years == 'Full' else f'{lookback_years}-year'

    # ---------- resolve output path ----------
    if output_path is None:
        output_path = (f"pd_model_{valuation_month}_{window_label.replace(' ', '')}"
                       f"_rec{recovery_rate:.0%}_hc{collateral_haircut_rate:.0%}.xlsx")

    def _autosize(ws, labels, pad=2, min_w=8):
        """Widen each column just enough to show its own header text in full."""
        for i, lbl in enumerate(labels):
            ws.set_column(i, i, max(min_w, len(str(lbl)) + pad))

    with pd.ExcelWriter(output_path, datetime_format="dd-mmm-yy") as xw:
        # open_book_pd first, so it's the first tab in the workbook
        ob_export.to_excel(xw, sheet_name='open_book_pd', index=False)
        ws_ob = xw.sheets['open_book_pd']
        ws_ob.freeze_panes(1, 0)
        _autosize(ws_ob, list(ob_export.columns))
        ws_ob.set_column(0, 0, 14, xw.book.add_format({'num_format': '0'}))

        # Nominal ECL pivot (product x rating), positioned dynamically past the last data column
        piv_ecl = ob_export.pivot_table(index='product', columns='grade', values='Nominal ECL',
                                         aggfunc='sum', fill_value=0.0)
        label_col = len(ob_export.columns) + 1
        grade_col0 = label_col + 1
        total_col = grade_col0 + 5
        label_L = xl_col_to_name(label_col)
        total_L = xl_col_to_name(total_col)
        grade_L = {g: xl_col_to_name(grade_col0 + g - 1) for g in range(1, 6)}

        ws_ob.write(1, label_col, 'Nominal ECL')
        ws_ob.write_row(2, grade_col0, [1, 2, 3, 4, 5])
        ws_ob.write(2, total_col, 'Total')
        for k, p in enumerate(products):
            excel_row = 4 + k
            ws_ob.write(excel_row - 1, label_col, p)
            for g in range(1, 6):
                val = float(piv_ecl.loc[p, g]) if (p in piv_ecl.index and g in piv_ecl.columns) else 0.0
                ws_ob.write(excel_row - 1, grade_col0 + g - 1, val)
            ws_ob.write_formula(f'{total_L}{excel_row}',
                                 f'=SUM({grade_L[1]}{excel_row}:{grade_L[5]}{excel_row})')
        last_row, total_row = 3 + len(products), 4 + len(products)
        ws_ob.write(f'{label_L}{total_row}', 'Total')
        for col_letter in list(grade_L.values()) + [total_L]:
            ws_ob.write_formula(f'{col_letter}{total_row}', f'=SUM({col_letter}4:{col_letter}{last_row})')

    _log(f"\nSaved {output_path} (sheet: open_book_pd)")
    _log(f"Accounts {len(ob_export):,} | Nominal ECL {ob_export['Nominal ECL'].sum():,.0f} "
         f"| Final ECL {ob_export['Recovery'].sum():,.0f}")
    return output_path
