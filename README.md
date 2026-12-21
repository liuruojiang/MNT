# A-Share / US Momentum Combo Strategy

V8.0 自 2026-12-03 起检查美股 ETF 分红、复权因子和异常跳变。PDBC 漏复权补正与回归门禁见 [美股 ETF 分红复权核验](research/data_quality/20261205_v80_us_cash_guard/README.md)。

Latest query repair: [2026-10-26 performance amount cutoff and Poe bootstrap compatibility](docs/v80_amount_query_fix_20261026.md), with a [portable offline evidence package](research/data_quality/20261026_amount_query/README.md). Strategy parameters unchanged; online Poe acceptance remains pending.

Shared research data service: [Tiingo / Wind storage, incremental validation and project field contracts](docs/data_source_service.md). Reuses completed DBMF/KMLM/Sub-A studies; no production source switch or Poe deployment.

Latest KMLM adjustment/cache adversarial follow-up: [2026-10-25 independent review and repair](docs/v80_independent_review_20261025.md). Parameters unchanged; not deployed to Poe.

Shared V1.6 / V8.0 [read-only Tiingo / Yahoo source audit](docs/us_source_audit.md): 22 ETFs, archived responses and conflict reports; no production feed changes or Poe deployment.

DBMF distribution follow-up: [independent adjudication and isolated V1.6 / V8.0 candidate](research/data_quality/20261025_dbmf/README.md). Full native replay completed; candidate patches remain unapplied to the formal bots and undeployed to Poe.

This workspace contains the A-share / US momentum combo strategy family, including the unified V8.0 `mnt_bot` production query path.

## V8.1 三策略组合

V8.1 的初始资金按 **A 20%、B 40%、C 40%** 分配。B7.8 与 B7.9 按 40% / 60% 分账，占组合初始资金的 16% / 24%，两套账户分别执行、扣费并累积收益。PV 组合沿用期初分配、随后按各账户净值自然漂移的计算方式。

[独立 V8.1 脚本](mnt_bot%20V%208.1%20plus.py) 提供信号、实时信号、参数、实时参数、历史信号、表现和净值曲线。ADK 已退出 V8.1 的取数、计算、信号和报表。绩效、净值图和 Excel 展示 A、B、C 及 PV，B 的调仓记录仍标明实际执行的 B7.8 或 B7.9。2026-12-04 的七入口回放属于调整前版本。Poe 托管端需另行验收。

### 2026-12-21 B 策略更新

在各腿筛选后，按动量从高到低给逆波动率权重乘以 50/30/20（B7.8）或 60/40（B7.9），归一至原有风险仓。未通过门槛的 BIL 预算保持不变。保留缩仓、IBIT 上限和 VolReg，B 两账户均禁止杠杆放大。A、C 及组合自然漂移规则不变。新模型重算全历史，不代表实际账户已切换。

按代理与实盘标的的开盘拼接日核对成交量。切换锚点仍用代理，次日起用实盘标的。全 B 篮子中已上市品种零成交时仅估值，交易顺延到具备条件的开盘；缺成交量证据则拒绝正式计算。历史缓存需包含实际成交量。独立脚本使用原生分红核验，私有日报另外核查全池、公告和券商行情，并管理历史纠错及收件记录。

### V8.1 本地验收

在项目根目录运行以下命令，验证待用的原始单文件。可用 `--sha256 <文件摘要>` 显式指定待验候选。回执记录候选、测试和夹具的摘要，以及实际通过的用例。

```powershell
python -B tools/v81_release_gate.py
```

信号、实时信号和参数页显示各策略的初始资金比例。历史与 Excel 使用同一份已确认调仓记录，涵盖 A 的杠杆调整及 B 两个账户的实际交易变化。独立区间从区间起点建仓。标准窗口沿用全历史账户的自然漂移，缺失必需交易日会给出相应账户的数据缺口。Poe 上传使用通过本地验收的 V8.1 原始脚本，托管端需单独验证。

## V8.0 Reference

V8.0 is the prior Poe production line and rollback reference. It shares the synchronized A,
ADK, and C implementations, while running the V7.8 and V7.9 B strategies
independently. Portfolio/PV weights are Sub-A 15%, Sub-A-DK 15%, B7.8 20%,
B7.9 20%, and Sub-C 30%. V7.8 and V7.9 remain the source baselines used to
build and audit the two B variants.

The shared production invariants are:

- Sub-A is one production strategy: MA60/20-day weighted momentum, original
  Top-1 only, `score > 0` and 20-day R2 at least 0.15, with no second-place
  replacement. Its target-volatility layer is 20%/80 days and is capped at
  0.10x-1.25x. The stock-only turnover overlay uses completed-session
  amounts. It reduces qualifying stock exposure to zero if the CSI 2000
  amount is below 102.5% of its MA20 for three sessions or the ChiNext
  amount is below 102.5% of its MA20 for four sessions.
- ADK is one production strategy across all ten index pairs, using MA45/20-day
  bias momentum. Its score-hot
  enter/recover/scale rule is 80/40/0x; target volatility is 14%/40 days,
  leverage is 0.10x-1.50x, and the scale-change deadband is 0.25.
- Sub-B uses `T close signal -> T+1 adjusted open execution -> T+1 close return`.
- The final Sub-B account rebuild carries actual security holdings and debt.
  Holdings drift between confirmed events; model and daily VolReg events trade
  at the next adjusted open, paying actual net transaction costs once. Debt
  accrues BIL plus 100 bps financing. Daily VolReg actions do not wait for the
  weekly model signal day.
- Formal US history is checked against XNYS sessions. Yahoo gaps are retried and
  may be repaired only with same-ticker Nasdaq history after a scale check; a
  remaining required gap fails closed and is never hidden by forward-fill.
- Proxy/live pairs use the live ETF after listing, including BTC-USD/IBIT. A
  missing required live ETF price is not replaced by a proxy price.
- Adjusted-open and close splices use the same combined B7.8/B7.9 asset map,
  including the B7.8-only VEA/EFA pair, with one common price scale.
- Sub-C scales only the equity and gold sleeves, executes scale changes at the
  next adjusted open, and uses a 0.35 scale-change deadband. BTC, bonds, and CTA
  remain unscaled.
- Sub-C annual base-portfolio rebalancing executes at the last US trading day's
  close (MOC), with a separate pending action and timestamped history. Its
  existing 10 bps annual cost convention uses unscaled base-portfolio turnover.
- CN/ADK raw prices must be finite, positive, internally complete, and current
  through the latest required completed session, including pre-open/weekends.

B7.8 uses Top-3, a 0% absolute-momentum threshold, and a 1.05x replacement
buffer; B7.9 uses Top-2, a 0% threshold, and no replacement buffer. Both use
EMA score half-life 70 US trading days and a 15% annualized score threshold. Each keeps
its own target-vol and VolReg rules, execution costs, holdings, and NAV. The
retired SPY-volume/LogVol-high-vol discounts and DBC/PDBC profit guard are not
part of the current production paths.

## Main Files

- `mnt_bot V 8.1 plus.py`: self-contained V8.1 A/B/C candidate.
- `mnt_bot V 8.0 plus.py`: self-contained V8.0 rollback reference.
- `tools/compact_v80_poe_semantic.py`: rebuilds the compact upload file from the release's pinned readable source and verifies Python 3.11 AST identity.
- `tools/prune_v80_poe.py`: idempotent production pruner; removes retired money/position-management queries and unreachable verbose query paths, then verifies Python 3.11 syntax.
- `tools/build_v80_unified.py`: legacy V7.9-to-V8 bootstrap generator. It predates later direct V8 production changes and must not overwrite the current authority without first synchronizing its transforms.
- `mnt_bot V 7.9 plus.py`: V7.9 shared host and B7.9 source baseline.
- `mnt_bot V 7.8 plus.py`: B7.8 source baseline.
- `poe_adk_16_spread_v1_0_bot.py`: Poe-native online ADK 16-leg bot.
- `run_v78_substrategy_poe_overlay_test.py`: V7.8 overlay comparison runner.
- `docs/V7.8_PRODUCTION_SPEC.md`: production assumptions, execution policy, external-gate freshness policy, and manual run checklist.
- `docs/V7.8_AUDIT_RESOLUTION.md`: P0/P1/P2 audit resolution record and required revalidation commands.
- `docs/subc_v78_v79_sleeve_vol_promotion_20260812.md`: Sub-C 0.35 deadband decision, formal window, and real-data evidence.
- `tests/test_v78_v79_adversarial_repairs.py`: consolidated cross-version execution, calendar, live-price, retry, financing, and fail-closed regressions.
- `tests/test_v78_v79_subc_sleeve_vol.py`: cross-version Sub-C production parity and accounting tests.
- `tests/test_poe_adk_16_spread_decay.py`: retained ADK online-rebuild and query-surface regression suite.
- `docs/v80_adversarial_repairs_20260907.md`: V8 repairs, matched backtest impact,
  validation evidence, and remaining accounting/data assumptions.
- `docs/v80_external_review_20260907.md`: external-review dispositions, follow-up
  repairs, and matched-data return parity against the preceding accepted fixes.

Research-only reproducibility utilities:

- `backtest_v78_v79_proxy_compare.py`: matched V7.8/V7.9 formal-window and long-proxy comparison runner; proxy output is not a formal conclusion.
- `research_suba_fallback_symmetry_v79.py`: symmetric Sub-A fallback-rule comparison without changing production defaults.
- `research_v79_inflation_compass_50_50.py`: reconciled 50/50 V7.9 core plus frozen Inflation Compass study.
- `research_v79_inflation_compass_weight_scan.py`: 0%-30% Inflation Compass allocation scan built on the reconciled runner.

## Verified Data Repairs (2026-10-25)

- The V8.0 Yahoo reader corrects only the independently verified KMLM
  2022-12-28 omitted distribution, preserving the existing adjustment method.
  Complete upstream factors are retained; mixed prefixes and unknown factors
  fail closed without falling back to an ordinary position signal.
- Sub-A fills only the verified 2018-12-14 ChiNext constituent-turnover gap,
  after checking its neighbouring amount basis, including already-filled data.
- `tools/wind_interval_guard.py` is an independent pre-consumption gate. It is
  not registered as a production feed. It compares recent OHLCV and full date
  coverage; it does not certify older values or TURNOVER.
- `tests/test_v80_verified_data_repairs.py` retains offline counterexamples and
  small real-data fixtures. No account, chat workspace, or network is required.

See [repair and verification record](docs/v80_verified_data_repairs_20261025.md).
The code is synchronized locally/remotely; this does not deploy to Poe or trade.

## Verification

### V8.0 发版必检

每次发布 V8.0 前，以下两项离线检查必须通过。它们由完整的 `pytest tests` 自动收集。在本机只验收这两项时，从项目根目录运行：

```powershell
python -B tools/v80_release_gate.py
```

- **调仓记录**。用截至 T 日和下一交易日的真实行情分别运行“信号”和“表现”，回读两个入口各自发出的 Excel。T 日必须有已确认调仓，前后两次的记录数量和每个字段都要一致。
- **报告与净值图**。用单收益日、仅 ADK 有收益两种样本，核对实际附件、文字与工作簿中的日期、策略、收益和最大回撤。检查 Excel 百分比显示、净值和回撤点是否落在绘图区内，以及最终图例是否对应曲线。下载文件名的请求区间、实际覆盖区间和报告编号必须与该次查询一致。

### Repository verification

V8.0 release status is **BLOCKED** unless all four gates are run on the exact
candidate: (1) market-data finality, cross-source amount and calendar coverage;
(2) independent calculation and execution reconciliation; (3) rebalance
history prefix; (4) report, workbook, chart and standard-window parity.
The suites and their fixture dependencies are permanent release assets, not
disposable research files. A missing suite/fixture, collection error, skipped
or xfailed case, permission failure, or nonzero exit code cannot be replaced
by a syntax check or a prior release's pass. Record the candidate's SHA-256,
fixture hashes, collected/passed test IDs and complete test receipt before any
deployment. In addition, exercise the live Poe query in its actual runtime
against the latest completed sessions; an offline test does not prove provider
availability. The 2026-11-25 EastMoney outage replay is a permanent regression
case, with synthetic values clearly distinguished from real market evidence.
The gate launcher uses the existing managed test lifecycle and emits
`V80_RELEASE_MANIFEST` and `V80_RELEASE_RESULT` in its test receipt. The offline
pass is deliberately separate from the required live-runtime acceptance.

Run these commands after touching production behavior:

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
python "tools/prune_v80_poe.py" --check "mnt_bot V 8.0 plus.py"
python -m py_compile "mnt_bot V 7.8 plus.py" "mnt_bot V 7.9 plus.py" "mnt_bot V 8.0 plus.py" "tools/prune_v80_poe.py" "poe_adk_16_spread_v1_0_bot.py"
python -m pytest tests/test_v78_v79_adversarial_repairs.py tests/test_v78_v79_subc_sleeve_vol.py -q
python -m pytest tests/test_poe_adk_16_spread_decay.py -q
python -m pytest tests -q
git diff --check
```

For the Sub-C promotion evidence, `python verify_subc_v78_v79_production.py`
performs a real Yahoo-data parity run. It is network-dependent and is separate
from the deterministic regression suite.

## Manual Execution Notes

V8.0 is a signal and manual-execution workflow. It does not submit broker orders.

- Sub-A and ADK intentionally use near-close live signal -> same-day close manual execution.
- Sub-B uses T close signal -> T+1 adjusted open execution -> T+1 close return.
- Sub-C scale changes preserve the old scale overnight and use the new scale from T+1 open to close.
- Before using the four-sleeve portfolio, refresh every sleeve and record its usable start and end dates.

See `docs/V7.8_PRODUCTION_SPEC.md` for the full manual run checklist.

## Dependency Note

This repository currently does not include a pinned `requirements.txt`, `pyproject.toml`, or lockfile. The verified commands above were run in the local project environment. If this workspace is moved to another machine, create a dependency snapshot before relying on formal runs.
