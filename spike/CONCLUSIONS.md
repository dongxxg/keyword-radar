# Spike 结论（任务 1.2 交付）

运行时间：2026-11-26T08:17 UTC（pytrends 4.9.2 / Python 3.14.3 / 本机直连）
fixture：`spike/fixtures/iot_now_7-d.json`、`iot_today_1-m.json`、`rq_wordle.json`
（trending_searches 无 fixture——接口 404，见下）

## 确认项

| 项 | 结论 | 证据 |
|---|---|---|
| `today 1-m` 粒度 | **日粒度**（32 行，步长 1 天） | `granularity=1 days` |
| `now 7-d` 粒度 | **小时粒度**（169 行，步长 1 小时）——设计 D3 原假设错误 | `granularity=0 days 01:00` |
| T-1 语义 | `today 1-m` 末行（当日）`isPartial=True`，倒数第二行为完结日 → **取最后一个 isPartial=False 行** | 11-26 True / 11-25 False |
| 值语义 | 批内归一化 0~100，weather 在两窗口分别 28~82 / 81~100——**同词跨窗口不可比**（窗口归一化） | fixture |
| related queries | pytrends 可用：top（相对值 0~100）+ rising（增长百分比，Breakout 为大数） | `rq_wordle.json` |
| 时延 | 正常时 connect~1.5s、build_payload~2s、interest_over_time~2s | spike 运行日志 |
| 平台 | pytrends 4.9.2 在 Python 3.14 完整工作 | 安装 + 双窗口实跑 |

## 重大发现：trending_searches 端点已死

`pt.trending_searches(pn="united_states")` → **Google 404**。
Google 已下线 pytrends 4.9.2 所用的 `/trendingsearches/daily` 端点（2024 改版 Trending Now）。

**影响**：池子冷启动的"热搜榜"通道不可用（design D7 前提部分失效）。
**替代路径**：related queries（已验证可用）+ 种子词（`kradar watch add`）。
原"热搜榜复活 dormant 词"机制同步失效，dormant 词复活通道暂只剩人工 watch add。

## 对实现的影响

1. config.window = `today 1-m` 定案（设计 D3 回改：原 `now 7-d` 假设作废）
2. 数据行 date 取响应完结日（T-1），实现已按此（extract_t1）
3. 池子冷启动改为：种子词 → related queries 扩展（5.6 任务范围修订）
4. trending 新端点（Trending Now 改版后的 JSON API）为可选探索项，不阻塞主流程

## 限速行为

未做破坏性压测（单次 spike 仅 5 个请求，全部成功、无 429）。
限速默认值（15~30s 抖动、退避 ≤3、熔断 K=4）按 design D6 保守设定，
待 Phase 3 GHA 运行 2 周后按健康日志复盘（design Open Questions 既有条目）。
