# IFRS-9-ECL-Markov-chain-Model

> ## ⚠️ NOT FOR USE AS AUDIT-READY OUTPUT
> **This model does not produce audit-ready or IFRS 9 compliant results as it stands.** It requires a large amount of user intervention to become fully IFRS 9 compliant, and that intervention depends on knowledge of your own baseline data (grading and staging, accrual parameters, collateral treatment, recovery assumptions, forward-looking information, and so on).
>
> It is intended **only for explanatory purposes, or as a base for building your own IFRS 9 Markov chain model.** Do not use its output for financial reporting, regulatory submissions or audit without your own full validation and governance.

Python engine that turns loan rating histories into Markov-chain PDs and account-level nominal ECL, with a discounting step. The accrual, collateral and recovery treatments are left for you to implement.

A base for building a Markov-chain probability-of-default and expected-credit-loss calculation on a loan book.

`generate_pd_loanbook(valuation_month, lookback_years, recovery_rate, collateral_haircut_rate, ratings_path, other_account_path)`

Every argument is required: there are no default settings, paths or run command. The model will not run until you have implemented the accrual, collateral and recovery steps (see below).

## Pipeline
1. **Transition matrices** - per-product monthly grade-transition matrices over a lookback window you choose (a number of years, or the full available history). Products with no observed default fall back to the pooled all-product matrix.
2. **Marginal PD** - month-by-month default probability per product and grade from the matrix powers.
3. **Nominal ECL** - sum over months of marginal PD x exposure, where exposure is the PV of remaining instalments (12-month horizon for grades 1-2, full term for 3-4; grade 5 = balance).
4. **Adjustments**, applied in order, each its own column:
   - **Accrual Adjustment** - *not provided*: implement `apply_accrual_adjustment()` yourself.
   - **PresentValue** - discounts each month's loss at the effective rate.
   - **Collateral Relief** - *not provided*: implement `apply_collateral_relief()` yourself.
   - **Recovery** - *not provided*: implement `apply_recovery()` yourself.
5. **Output workbook** - a single sheet, `open_book_pd`, with one row per account carrying its balance, rate, instalment, remaining term and each ECL step (Nominal ECL, Accrual Adjustment, PresentValue, Collateral Relief, Recovery), plus a product-by-grade pivot of Nominal ECL alongside.

## Data you need to provide
Two Excel files, whose paths you pass as `ratings_path` and `other_account_path`. No loan-book data is included in this repo.

**1. Ratings history** (first sheet) - one row per account, laid out by position:

| Column | Content |
|---|---|
| 1 | Product ID |
| 2 | Account ID (must match the snapshot below) |
| 3 onward | One column per month, headed by a date (e.g. the first of the month), oldest to newest |

Each month cell holds the account's rating at that month: `1`-`5` (5 = default), `CLOSED` (account closed) or `NOT_ON_BOOK` (not yet on the book). Any other value stops the run. These two status codes are set by `STATUS_CLOSED` and `STATUS_NOT_ON_BOOK` at the top of `pd_engine.py`; change them to match your own file. The valuation month you choose must be one of the month columns, and only history up to it is used.

**2. Account snapshot** (first sheet unless you pass `other_account_sheet=`) - one row per account as at the valuation date, with these headers (rename the `COL_*` constants at the top of `pd_engine.py` to match your own export instead):

| Header | Content |
|---|---|
| `account_id` | Same ID as the ratings file |
| `balance` | Outstanding balance (exposure) |
| `interest_rate` | Annual contractual rate, as a decimal (0.12 = 12%) |
| `installment` | Level monthly instalment |
| `collateral` | Collateral value (0 if unsecured) |
| `rating` | Current rating 1-5 at the valuation date |

No maturity date or remaining-term field is needed: the remaining term is derived from balance, rate and instalment.

Notes: the snapshot must be dated at the valuation month. If an account ID appears more than once in the snapshot, that account is left out of the join. Accounts missing from the snapshot, or with a zero interest rate, cannot get a remaining term from the instalment formula and show blank ECL unless they are rated 5.

## Scope and IFRS 9 notes
- **Pure Markov chain.** PDs come from a pure, time-homogeneous Markov chain: observed monthly grade-to-grade transition frequencies, with default (grade 5) treated as absorbing. There is no regression, macroeconomic model or scorecard layer on top yet; a macroeconomic layer is work in progress (see below).
- **Further adjustments.** The nominal ECL is discounted to present value. Accrual, collateral and recovery are deliberately left for you to implement.
- **Interest receivable and suspended interest.** Exposure here is the outstanding balance you supply. Accrued **interest receivable** and **suspended interest** are not modelled by this engine and must still be accounted for by the user, for example by including them in the balance supplied or adjusting exposure in line with your accounting policy.
- **Forward-looking information (work in progress).** IFRS 9 requires forward-looking (macroeconomic) information. The forward-looking (FLI) adjustment and macroeconomic layers are work in progress and will be added in future commits. Until then no forward-looking adjustment is applied.
- **Illustrative model.** No parameters are shipped: the accrual, collateral and recovery treatments are yours to implement, and this code is not a substitute for your own validation and governance.

## Ratings
The 1-5 grade values are **derived in line with IFRS 9 methodologies and are unique to the data you import**. The engine does not assign grades; it takes the grades in your ratings file and snapshot as given, so you must arrive at them using your own IFRS 9 staging and rating methodology. The 1-5 scale itself is illustrative; map your own grades onto it, with 5 as default. How grades map to IFRS 9 stages is for you to define.

## Accrual adjustment
A user-defined step applied to the nominal ECL. Implement `apply_accrual_adjustment(ob, pv_base)` in `pd_engine.py`: it receives the account-level frame and the discounted nominal ECL, and returns the adjusted nominal ECL and the adjusted discounted ECL (two Series). As shipped it raises `NotImplementedError`, and the run stops before doing any work.

## Lookback window
`lookback_years` is required: pass a whole number of years (e.g. `4` for a 48-month window) to estimate only on the most recent N years, or `'Full'` to use all history in your ratings file. Choose to suit your data.

## What you must supply
- Your own `apply_accrual_adjustment()`, `apply_collateral_relief()` and `apply_recovery()` in `pd_engine.py` (they raise `NotImplementedError` as shipped).
- `recovery_rate`, `collateral_haircut_rate`, `lookback_years` and both file paths as arguments.

```
pip install -r requirements.txt
```
