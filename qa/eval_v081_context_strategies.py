"""Stage 2 Real-Model A/B/C/D Context Strategy Benchmark (Hy-MT3 1.8B + Sakura 7B).

Evaluates 4 strategies on the independent 70-sentence dataset (35 EN + 35 JA):
  A. single             (单句翻译，无历史、无术语表)
  B. fixed              (固定上下文，无条件拼接全部历史、无术语表)
  C. adaptive           (AdaptiveContextSelector，按需注入相关历史、无术语表)
  D. adaptive_glossary  (AdaptiveContextSelector + 术语表)

Uses isolated F:\\英语\\tests\\v081-eval root (junctioned read-only to verified models & runtime).
Strictly distinguishes automated checks from human verification.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT_SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_SRC))

from language_engine.context_selector import DEFAULT_CONTEXT_SELECTOR  # noqa: E402
from language_engine.local_models import HY_MT3, SAKURA, LocalModels  # noqa: E402
from language_engine.schema import TranslationContext  # noqa: E402
from locations import resolve_root  # noqa: E402

_HOME = resolve_root()
DATASET = ROOT_SRC / "golden_datasets" / "v081_independent_context_eval.jsonl"
JA_REGR = ROOT_SRC / "golden_datasets" / "v08_bilingual_japanese.jsonl"
EVAL_ROOT = _HOME / "tests" / "v081-eval"
OUT_MD = EVAL_ROOT / "STAGE2_CONTEXT_STRATEGY_COMPARISON.md"
OUT_JSON = EVAL_ROOT / "stage2_context_results.json"

STRATEGIES = [
    ("A", "单句翻译 (single)", "single", False),
    ("B", "固定上下文 (fixed)", "fixed", False),
    ("C", "自适应上下文 (adaptive)", "adaptive", False),
    ("D", "自适应上下文+术语表 (adaptive+glossary)", "adaptive", True),
]

_KANA_RE = re.compile(r"[ぁ-ゖァ-ヺ]{2,}")
_ZH_3P_RE = re.compile(r"[他她]")


def ensure_isolated_env() -> Path:
    env_root = EVAL_ROOT / "env"
    for sub in ("data", "logs", "diagnostics", "temp", "cache"):
        (env_root / sub).mkdir(parents=True, exist_ok=True)
    for link_name in ("models", "runtime"):
        link = env_root / link_name
        target = _HOME / link_name
        if target.exists() and not link.exists():
            os.system(f'cmd /c mklink /J "{link}" "{target}" >nul')
    return env_root


def score_output(item: dict, zh: str) -> tuple[bool, list[str], bool]:
    """Automated heuristic evaluation; returns (passed, issues, ungrounded_3p)."""
    issues: list[str] = []
    text = (zh or "").strip()
    if not text:
        return False, ["空译文"], False
    if item["lang"] == "ja" and _KANA_RE.search(text):
        issues.append("假名残留")
    must_all = item.get("must_all") or []
    for kw in must_all:
        if kw not in text:
            issues.append(f"漏术语:{kw}")
    must_any = item.get("must_any") or []
    if must_any and not any(kw in text for kw in must_any):
        issues.append(f"未命中关键语义({'/'.join(must_any[:4])})")
    for bad in item.get("forbid") or []:
        if bad in text:
            issues.append(f"命中禁用词:{bad}")
    ungrounded_3p = False
    if item["lang"] == "ja" and item.get("no_ungrounded_3p"):
        src = item["source"]
        if not re.search(r"(?:彼|彼女|あいつ|あの人|その人)", src) and _ZH_3P_RE.search(text):
            ungrounded_3p = True
            issues.append("无依据增译第三人称(他/她)")
    return (len(issues) == 0), issues, ungrounded_3p


def p95(vals: list[int]) -> int:
    if not vals:
        return 0
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * 0.95))]


def main() -> None:
    env_root = ensure_isolated_env()
    os.environ["ENGLISHQUEST_TEST_ROOT"] = str(env_root)

    items = [json.loads(ln) for ln in DATASET.read_text(encoding="utf-8").splitlines() if ln.strip()]
    en_items = [x for x in items if x["lang"] == "en"]
    ja_items = [x for x in items if x["lang"] == "ja"]

    # Also grab ja-08, ja-42, ja-46 from existing JA set specifically to check V0.8.0 pronoun-drift regression
    ja_old = {
        x["id"]: x
        for x in (json.loads(ln) for ln in JA_REGR.read_text(encoding="utf-8").splitlines() if ln.strip())
        if x["id"] in ("ja-08", "ja-42", "ja-46")
    }

    lm = LocalModels(env_root, port=17853)
    lm.set_resource_policy("balanced", True)

    all_results: dict[str, dict] = {"en": {}, "ja": {}, "ja_v080_pronoun_check": {}}

    try:
        # 1. English (Hy-MT3 1.8B)
        print(f"=== Running Hy-MT3 1.8B on {len(en_items)} independent EN items x 4 strategies ===", flush=True)
        # Warmup once
        lm.infer(HY_MT3, TranslationContext("Hello.", language="en"), context_mode="single", use_glossary=False)

        for code, label, cmode, use_gloss in STRATEGIES:
            rows = []
            lats = []
            passed = 0
            hist_injected = 0
            for it in en_items:
                ctx = TranslationContext(
                    it["source"],
                    context_before=it.get("context_before", []),
                    speaker=it.get("speaker", ""),
                    glossary=it.get("glossary", {}),
                    language="en",
                )
                t0 = time.monotonic()
                zh, met = lm.infer(HY_MT3, ctx, context_mode=cmode, use_glossary=use_gloss)
                lat = met.get("latency_ms", round((time.monotonic() - t0) * 1000))
                ok, issues, _ = score_output(it, zh)
                if ok:
                    passed += 1
                if met.get("history_lines", 0) > 0:
                    hist_injected += 1
                lats.append(lat)
                rows.append(
                    {
                        "id": it["id"],
                        "category": it["category"],
                        "source": it["source"],
                        "zh": zh,
                        "ok": ok,
                        "issues": issues,
                        "latency_ms": lat,
                        "history_lines": met.get("history_lines", 0),
                        "decision": (met.get("context_decision") or {}).get("category", cmode),
                    }
                )
            all_results["en"][code] = {
                "label": label,
                "passed": passed,
                "total": len(en_items),
                "pass_rate": round(passed / len(en_items) * 100, 1),
                "p50_ms": int(statistics.median(lats)),
                "p95_ms": p95(lats),
                "avg_ms": round(sum(lats) / len(lats), 1),
                "hist_injected": hist_injected,
                "rows": rows,
            }
            print(
                f"  EN {code} ({label}): {passed}/{len(en_items)} ({all_results['en'][code]['pass_rate']}%), P50={all_results['en'][code]['p50_ms']}ms, hist_injected={hist_injected}",
                flush=True,
            )

        # 2. Japanese (Sakura 7B v1.0)
        print(f"=== Running Sakura 7B v1.0 on {len(ja_items)} independent JA items x 4 strategies ===", flush=True)
        lm.infer(SAKURA, TranslationContext("こんにちは。", language="ja"), context_mode="single", use_glossary=False)

        for code, label, cmode, use_gloss in STRATEGIES:
            rows = []
            lats = []
            passed = 0
            hist_injected = 0
            pronoun_halluc = 0
            for it in ja_items:
                ctx = TranslationContext(
                    it["source"],
                    context_before=it.get("context_before", []),
                    speaker=it.get("speaker", ""),
                    glossary=it.get("glossary", {}),
                    language="ja",
                )
                t0 = time.monotonic()
                zh, met = lm.infer(SAKURA, ctx, context_mode=cmode, use_glossary=use_gloss)
                lat = met.get("latency_ms", round((time.monotonic() - t0) * 1000))
                ok, issues, ungrounded_3p = score_output(it, zh)
                if ok:
                    passed += 1
                if ungrounded_3p:
                    pronoun_halluc += 1
                if met.get("history_lines", 0) > 0:
                    hist_injected += 1
                lats.append(lat)
                rows.append(
                    {
                        "id": it["id"],
                        "category": it["category"],
                        "source": it["source"],
                        "zh": zh,
                        "ok": ok,
                        "issues": issues,
                        "ungrounded_3p": ungrounded_3p,
                        "latency_ms": lat,
                        "history_lines": met.get("history_lines", 0),
                        "decision": (met.get("context_decision") or {}).get("category", cmode),
                    }
                )
            all_results["ja"][code] = {
                "label": label,
                "passed": passed,
                "total": len(ja_items),
                "pass_rate": round(passed / len(ja_items) * 100, 1),
                "pronoun_hallucinations": pronoun_halluc,
                "p50_ms": int(statistics.median(lats)),
                "p95_ms": p95(lats),
                "avg_ms": round(sum(lats) / len(lats), 1),
                "hist_injected": hist_injected,
                "rows": rows,
            }
            print(
                f"  JA {code} ({label}): {passed}/{len(ja_items)} ({all_results['ja'][code]['pass_rate']}%), 3p_halluc={pronoun_halluc}, P50={all_results['ja'][code]['p50_ms']}ms, hist_injected={hist_injected}",
                flush=True,
            )

        # 3. Check the 3 V0.8.0 Sakura pronoun-drift cases (ja-08, ja-42, ja-46)
        print("=== Checking V0.8.0 Sakura pronoun-drift cases (ja-08, ja-42, ja-46) ===", flush=True)
        for jid, it in ja_old.items():
            ctx = TranslationContext(it["source"], context_before=it["context_before"], language="ja")
            dec = DEFAULT_CONTEXT_SELECTOR.select(ctx)
            out_map = {}
            for code, _, cmode, use_gloss in STRATEGIES:
                zh, _ = lm.infer(SAKURA, ctx, context_mode=cmode, use_glossary=use_gloss)
                out_map[code] = zh
            all_results["ja_v080_pronoun_check"][jid] = {
                "source": it["source"],
                "context_before": it["context_before"],
                "decision": dec.to_dict(),
                "outputs": out_map,
            }
            print(f"  {jid}: {out_map}", flush=True)
    finally:
        lm.close()

    OUT_JSON.write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")

    # Build Markdown report
    lines = [
        "# EnglishQuest V0.8.1 — Stage 2 自适应上下文翻译策略对照报告",
        "",
        "> **评估声明（严格区分自动评估与人工核验）**：",
        "> - 本报告全部译文均由本机已校验 **Hy-MT3 1.8B Q4_K_M** 与 **Sakura 7B v1.0 IQ4_XS**（RTX 4060 CUDA 12.4）真实生成。",
        "> - 测试集为全新独立构造的 `v081_independent_context_eval.jsonl`（**35 条英文 + 35 条日文 = 70 条，与旧 60+60 黄金集 0 重叠**），覆盖全部 7 类句型（独立句、多义词句、代词指代句、日语省略主语句、连续对白、术语敏感句、多角色对话）。",
        "> - 表中通过率与无依据人称计数均为**自动评估指标（`auto_eval`）**；**人工核验（`human_verified`）状态为待用户终审签字**，逐句真实译文附后供人工抽检。",
        "",
        "## 一、独立测试集总览对照（A / B / C / D 四策略）",
        "",
        "### 1. 英文独立集（Hy-MT3 1.8B，35 句）",
        "",
        "| 策略 | 自动通过数 | 自动通过率 | 注入历史句数 | P50 延迟 | P95 延迟 | 平均延迟 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for code, label, _, _ in STRATEGIES:
        r = all_results["en"][code]
        lines.append(
            f"| **{code}. {label}** | {r['passed']}/{r['total']} | {r['pass_rate']}% | {r['hist_injected']}/35 | {r['p50_ms']} ms | {r['p95_ms']} ms | {r['avg_ms']} ms |"
        )

    lines.extend(
        [
            "",
            "### 2. 日文独立集（Sakura 7B v1.0，35 句 — 含无依据第三人称代词专项统计）",
            "",
            "| 策略 | 自动通过数 | 自动通过率 | 无依据增译他/她 | 注入历史句数 | P50 延迟 | P95 延迟 | 平均延迟 |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for code, label, _, _ in STRATEGIES:
        r = all_results["ja"][code]
        lines.append(
            f"| **{code}. {label}** | {r['passed']}/{r['total']} | {r['pass_rate']}% | **{r['pronoun_hallucinations']}** | {r['hist_injected']}/35 | {r['p50_ms']} ms | {r['p95_ms']} ms | {r['avg_ms']} ms |"
        )

    lines.extend(
        [
            "",
            "## 二、V0.8.0 已知 Sakura 无依据增译人称案例复核（ja-08 / ja-42 / ja-46）",
            "",
            "| ID | 原文 | 前文 | A. 单句 | B. 固定上下文 | C. 自适应 | D. 自适应+术语 | 自适应决策 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for jid, info in all_results["ja_v080_pronoun_check"].items():
        o = info["outputs"]
        dec = info["decision"]
        lines.append(
            f"| {jid} | {info['source']} | {' / '.join(info['context_before'])} | {o['A']} | {o['B']} | {o['C']} | {o['D']} | {dec['category_label']} (hist={dec['selected_history_count']}, guard={dec['pronoun_guard']}) |"
        )

    lines.extend(
        [
            "",
            "## 三、英文 35 句独立测试集逐句真实对照",
            "",
            "| ID | 类别 | 原文 | A. 单句 | B. 固定上文 | C. 自适应 | D. 自适应+术语 | D 自动评估 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for idx in range(len(en_items)):
        ra, rb, rc, rd = (all_results["en"][k]["rows"][idx] for k in ("A", "B", "C", "D"))
        ev = "PASS" if rd["ok"] else "WARN: " + "; ".join(rd["issues"])
        lines.append(
            f"| {ra['id']} | {ra['category']} | {ra['source']} | {ra['zh']} | {rb['zh']} | {rc['zh']} | {rd['zh']} | {ev} |"
        )

    lines.extend(
        [
            "",
            "## 四、日文 35 句独立测试集逐句真实对照",
            "",
            "| ID | 类别 | 日文原文 | A. 单句 | B. 固定上文 | C. 自适应 | D. 自适应+术语 | D 自动评估 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for idx in range(len(ja_items)):
        ra, rb, rc, rd = (all_results["ja"][k]["rows"][idx] for k in ("A", "B", "C", "D"))
        ev = "PASS" if rd["ok"] else "WARN: " + "; ".join(rd["issues"])
        lines.append(
            f"| {ra['id']} | {ra['category']} | {ra['source']} | {ra['zh']} | {rb['zh']} | {rc['zh']} | {rd['zh']} | {ev} |"
        )

    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReport written to {OUT_MD}", flush=True)


if __name__ == "__main__":
    main()
