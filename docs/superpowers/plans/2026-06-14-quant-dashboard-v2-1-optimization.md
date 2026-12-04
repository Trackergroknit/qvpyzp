# Quant Dashboard V2.1 Optimization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the first practical V2.1 upgrade for the existing Dash quant dashboard.

**Architecture:** Keep the current Dash + Plotly + Pandas structure. Add scoring diagnostics in `model.py`, data-quality helpers in `features.py`, realistic backtest metrics in `backtest.py`, then surface those fields in `app.py`.

**Tech Stack:** Python, Dash, Plotly, Pandas, NumPy, scikit-learn, unittest.

---

### Task 1: Add V2.1 Score Diagnostics

**Files:**
- Modify: `src/quant_dashboard/model.py`
- Test: `tests/test_model.py`

- [ ] Write tests for score component fields, data completeness, confidence downgrade, and predicted return interval.
- [ ] Run targeted model tests and confirm the new tests fail before implementation.
- [ ] Implement `technical_score`, `capital_score`, `fundamental_score`, `sentiment_score`, `risk_penalty`, `data_completeness`, `model_confidence`, `predicted_return_5d_low`, and `predicted_return_5d_high`.
- [ ] Re-run targeted model tests.

### Task 2: Add Model Status and Factor Availability

**Files:**
- Modify: `src/quant_dashboard/features.py`
- Modify: `src/quant_dashboard/model.py`
- Test: `tests/test_features.py`
- Test: `tests/test_model.py`

- [ ] Write tests for factor availability by factor group.
- [ ] Write tests for model status fields: sample count, positive label rate, feature availability, and training mode.
- [ ] Run targeted tests and confirm failures.
- [ ] Implement helpers with neutral-value aware availability detection.
- [ ] Re-run targeted tests.

### Task 3: Improve Backtest Realism

**Files:**
- Modify: `src/quant_dashboard/backtest.py`
- Test: `tests/test_backtest.py`

- [ ] Write tests proving transaction costs reduce net value and summary metrics are produced.
- [ ] Run targeted backtest tests and confirm failure.
- [ ] Add a cost-aware `run_realistic_backtest` and `summarize_backtest`.
- [ ] Re-run targeted backtest tests.

### Task 4: Surface V2.1 Fields in Dash

**Files:**
- Modify: `app.py`
- Test: `tests/test_layout.py`

- [ ] Write layout/data-format tests for renamed columns, score component columns, model status cards, and tooltip text.
- [ ] Run layout tests and confirm failures.
- [ ] Update table columns, summary cards, status area, and chart data payloads.
- [ ] Re-run layout tests.

### Task 5: Verify End-to-End

**Files:**
- No production file changes expected.

- [ ] Run full unit test suite.
- [ ] Compile Python files.
- [ ] Reload `http://127.0.0.1:8050/` in the in-app browser.
- [ ] Verify table and top cards render without duplicate tooltips.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
