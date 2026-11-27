"""Unified Contextual Translation Engine (TranslationProvider + Persistent Local NMT + Ollama/AI + Cache)."""

from __future__ import annotations

import atexit
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Protocol

from .collocations import extract_sentence_collocations
from .game_script_provider import OfficialScriptStore
from .local_models import HY_MT2, HY_MT3, PROMPT_VERSION, SAKURA, LocalModelError, LocalModels, source_language
from .schema import KeyExpression, TranslationContext, TranslationResult

# Context domain detectors for disambiguation
_MEDICAL_RE = re.compile(
    r"\b(?:surg\w*|hospitals?|clinics?|nurses?|doctors?|physicians?|patients?|oncolog\w*|dentists?|"
    r"receptionist|outpatient|pediatric\w*|ward|examination|radiology|therapist|medic\w*|icu|"
    r"operating room|prescription|discharged?|hospitalized|7th floor|seventh floor|hospice)\b",
    re.IGNORECASE,
)
_RAIL_RE = re.compile(
    r"\b(?:trains?|railway|platform|railroad|bus|coach station|conductor|station|ticket office|track)\b",
    re.IGNORECASE,
)
_AIR_RE = re.compile(
    r"\b(?:airport|boarding|flights?|airline|terminal|gate\s*\d+|aircraft|runway)\b",
    re.IGNORECASE,
)
_STAGE_RE = re.compile(
    r"\b(?:stage|curtain|play|concert|performance|show|rehears\w*|audition|theater|theatre)\b", re.IGNORECASE
)
_CAFE_RE = re.compile(r"\b(?:cafe|coffee|bar|restaurant|drink|menu|waiter|bartender|bill|check)\b", re.IGNORECASE)

_NEGATION_SRC_RE = re.compile(
    r"\b(?:not|never|no|none|neither|nor|nothing|nobody|nowhere|hardly|scarcely|rarely|seldom|without|"
    r"can't|cannot|couldn't|won't|wouldn't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|haven't|hasn't|hadn't|shouldn't)\b",
    re.IGNORECASE,
)
_NEGATION_ZH_RE = re.compile(
    r"[不没无非未别莫休绝毫无从不从未不再并没并非毫不懒得忍不住禁不住免得]|很少|极少|罕见|难得"
)


def _clean_dialogue_surface(text: str) -> str:
    """Strip visual-novel quote markup (` / '' / ^@^ / leading stray punctuation) for clean NMT input."""
    s = (text or "").strip()
    s = s.replace("\r\n", " ").replace("\n", " ")
    s = s.replace("^@^", "")
    # Strip PONScripter backtick/quote wrappers while preserving inner apostrophes
    s = re.sub(r"^\s*[`'\".*\u201c\u201d]+\s*", "", s)
    s = re.sub(r"\s*['\"*\u201c\u201d]+\s*$", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _normalize_zh_punctuation(text: str) -> str:
    """Normalize half-width punctuation produced by Argos/CTranslate2 into natural Chinese typography."""
    s = (text or "").strip()
    if not s:
        return s
    # Replace ASCII punctuation adjacent to CJK characters
    s = re.sub(r"(?<=[\u4e00-\u9fff0-9》”）])\s*,\s*", "，", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff0-9》”）])\s*\.\s*(?!\.)", "。", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff0-9》”）])\s*!\s*", "！", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff0-9》”）])\s*\?\s*", "？", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff0-9》”）])\s*;\s*", "；", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff0-9》”）])\s*:\s*", "：", s)
    # Remove stray spaces between Chinese characters
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", s)
    # Clean duplicated punctuation
    s = re.sub(r"。{2,}", "……", s)
    s = re.sub(r"，{2,}", "，", s)
    return s.strip()


def detect_tone_and_intent(sentence: str, context: TranslationContext) -> str:
    """Summarize the emotional tone, mood, or literary nuance of the sentence."""
    s = sentence.strip()
    notes: list[str] = []
    if re.search(r"\b(if\s+I\s+were|wish\s+\w+\s+(?:were|had)|would\s+have\s+\w+(?:ed|en))\b", s, re.IGNORECASE):
        notes.append("虚拟语气（表达与现实相反的假设、遗憾或愿望）")
    if re.search(r"\b(couldn't|can't)\s+help\s+(?:but\s+\w+|\w+ing)\b", s, re.IGNORECASE):
        notes.append("克制而难以抑制的内心情绪/好奇")
    if re.search(
        r"^(Never|Seldom|Rarely|Hardly|Not only|Only\s+\w+)\s+(have|has|had|did|do|does|was|were|will|would|can|could)\b",
        s,
        re.IGNORECASE,
    ):
        notes.append("倒装强调语气（突出情感强度或罕见程度）")
    if s.endswith("?") and re.search(
        r"\b(isn't|aren't|wasn't|don't|doesn't|didn't|won't|wouldn't|why\s+would|who\s+would|what's\s+the\s+point)\b",
        s,
        re.IGNORECASE,
    ):
        notes.append("反问/质疑语气（重在表达态度而非单纯询问）")
    elif s.endswith("?"):
        notes.append("疑问语气")
    elif s.endswith("!"):
        notes.append("感叹/强调语气")
    if re.search(
        r"\b(seemed?|appears?|at some point|numerous seasons|pure white|disappearing|erased|brand new|stopped)\b",
        s,
        re.IGNORECASE,
    ):
        notes.append("回忆与文学叙事口吻，带疏离或淡然伤感")
    if context.speaker:
        notes.append(f"说话人：{context.speaker}")
    return "；".join(notes) if notes else "平和陈述语气"


def detect_ambiguity(sentence: str, ctx: TranslationContext) -> tuple[bool, str]:
    """Flag genuine ambiguity instead of pretending certainty."""
    before = ctx.bounded_before()
    after = ctx.bounded_after()
    has_ctx = bool(before or after)
    reasons: list[str] = []

    if re.search(r"\bwaiting rooms?\b", sentence, re.IGNORECASE):
        all_ctx = " ".join([sentence, *before, *after])
        if not (_MEDICAL_RE.search(all_ctx) or _RAIL_RE.search(all_ctx) or _AIR_RE.search(all_ctx)):
            reasons.append("“waiting room”缺少场景上文，可能指医院候诊室、车站候车室或机场候机室")

    if (
        re.search(r"\b(?:it|that|this|they|them|he|she)\b", sentence, re.IGNORECASE)
        and len(sentence.split()) <= 5
        and not has_ctx
    ):
        reasons.append("短句含代词且缺少前文对白，代词指代对象需结合前后句确认")

    if (
        re.search(r"\b(?:bank|charge|spring|light|fair|fine|mean|right)\b", sentence, re.IGNORECASE)
        and len(sentence.split()) <= 4
        and not has_ctx
    ):
        reasons.append("短句包含高频多义词且无上下文，具体义项可能随场景变化")

    if ctx.source_kind == "typewriter_partial":
        reasons.append("当前对白仍在逐字显示中，待完整出现后将自动刷新译文")

    if reasons:
        return True, "；".join(reasons)
    return False, ""


def validate_translation_fidelity(source: str, translated: str) -> tuple[bool, list[str]]:
    """Guardrail for LLM/AI translations: catch code-switching, dropped negation, or truncation."""
    issues: list[str] = []
    zh = (translated or "").strip()
    if not zh:
        return False, ["译文为空"]

    # 1. Detect leaked lowercase English common verbs/adverbs inside Chinese translation (e.g., "不禁 wonder 她在想什么")
    leaked = re.findall(r"(?<=[\u4e00-\u9fff])\s*[a-z]{3,}\s*(?=[\u4e00-\u9fff])", zh)
    if leaked:
        issues.append(f"译文夹杂未翻译英文词：{', '.join(x.strip() for x in leaked)}")

    # 2. Check negation preservation (ignore idioms like 'no wonder' / 'not only' where Chinese expresses differently)
    src_has_neg = bool(_NEGATION_SRC_RE.search(source)) and not bool(
        re.search(r"\b(no\s+wonder|not\s+only)\b", source, re.IGNORECASE)
    )
    if src_has_neg and not _NEGATION_ZH_RE.search(zh):
        issues.append("原文含否定关系，但译文缺少否定表达")

    # 3. Check 'except for / unless / although / but' clause retention
    if re.search(r"\bexcept\s+for\b", source, re.IGNORECASE) and not re.search(r"[除只仅唯独]", zh):
        issues.append("原文含 except for 例外限定，但译文疑似漏译该从句")

    # 4. Check severe truncation for longer sentences
    src_words = len(re.findall(r"[A-Za-z]+", source))
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", zh))
    if src_words >= 8 and zh_chars < max(4, src_words // 3):
        issues.append("译文过短，疑似存在信息遗漏")

    return len(issues) == 0, issues


class _PersistentOfflineWorker:
    """Thread-safe persistent subprocess running offline_translate.py --server (warm CTranslate2)."""

    def __init__(self, project_root: Path | None = None):
        from locations import resolve_root

        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._root = project_root or resolve_root()
        self._script = Path(__file__).resolve().parent.parent / "offline_translate.py"

    def _runtime_path(self) -> Path:
        return self._root / "cache/reading-translation/Scripts/python.exe"

    def is_available(self) -> bool:
        return self._runtime_path().is_file() and self._script.is_file()

    def _ensure_started(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        runtime = self._runtime_path()
        if not runtime.is_file() or not self._script.is_file():
            return False
        env = os.environ.copy()
        env.setdefault("TEMP", str(self._root / "temp"))
        env.setdefault("TMP", str(self._root / "temp"))
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            self._proc = subprocess.Popen(
                [str(runtime), "-B", str(self._script), "--server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=env,
            )
            # Wait for ready banner
            assert self._proc.stdout is not None
            ready_line = self._proc.stdout.readline().decode("utf-8", errors="replace").strip()
            return bool(ready_line and "ready" in ready_line)
        except OSError:
            self._proc = None
            return False

    def translate(self, text: str, timeout: float = 15.0) -> str:
        clean = (text or "").strip()
        if not clean:
            return ""
        with self._lock:
            if not self._ensure_started():
                raise RuntimeError("离线翻译运行时未安装")
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            try:
                payload = (json.dumps({"text": clean}, ensure_ascii=False) + "\n").encode("utf-8")
                self._proc.stdin.write(payload)
                self._proc.stdin.flush()
                raw = self._proc.stdout.readline().decode("utf-8", errors="replace").strip()
                if not raw:
                    raise RuntimeError("离线翻译进程无响应")
                resp = json.loads(raw)
                if not resp.get("ok"):
                    raise RuntimeError(str(resp.get("error") or "离线翻译失败"))
                return str(resp.get("text") or "").strip()
            except Exception:
                self.close()
                raise

    def close(self):
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None


_SHARED_WORKERS: dict[str, _PersistentOfflineWorker] = {}
_SHARED_WORKERS_LOCK = threading.Lock()


def _get_shared_worker(project_root: Path | None = None) -> _PersistentOfflineWorker:
    from locations import resolve_root

    root = project_root or resolve_root()
    key = str(root.resolve())
    with _SHARED_WORKERS_LOCK:
        w = _SHARED_WORKERS.get(key)
        if w is None:
            w = _PersistentOfflineWorker(project_root=root)
            _SHARED_WORKERS[key] = w
            atexit.register(w.close)
        return w


class TranslationProvider(Protocol):
    name: str
    model_name: str

    def is_available(self) -> bool: ...

    def translate(
        self,
        ctx: TranslationContext,
        key_expressions: list[KeyExpression],
    ) -> TranslationResult: ...


class LocalContextualNMTProvider:
    """Fast, always-offline contextual NMT provider (warm Argos 1.9 + idiom/collocation/context pipeline)."""

    name = "local_contextual_nmt"
    model_name = "argos-en-zh-1.9+contextual"

    def __init__(self, worker: _PersistentOfflineWorker | None = None, project_root: Path | None = None):
        self._worker = worker or _get_shared_worker(project_root=project_root)

    def is_available(self) -> bool:
        return self._worker.is_available()

    def _context_disambiguate_terms(self, source: str, ctx: TranslationContext) -> tuple[dict[str, str], list[str]]:
        terms: dict[str, str] = {}
        notes: list[str] = []
        before = ctx.bounded_before()
        after = ctx.bounded_after()
        window = [source, *reversed(before), *after]

        if re.search(r"\bwaiting rooms?\b", source, re.IGNORECASE):
            resolved = ""
            reason = ""
            for frag in window:
                if _MEDICAL_RE.search(frag):
                    resolved, reason = "候诊室", "结合医院/就诊语境，waiting room 译为“候诊室”而非“候车室”"
                    break
                if _RAIL_RE.search(frag):
                    resolved, reason = "候车室", "结合车站/列车语境，waiting room 译为“候车室”"
                    break
                if _AIR_RE.search(frag):
                    resolved, reason = "候机室", "结合机场/航班语境，waiting room 译为“候机室”"
                    break
            if resolved:
                terms["waiting room"] = resolved
                notes.append(reason)
            else:
                terms["waiting room"] = "等候室"
                notes.append("缺少明确场所语境，waiting room 暂采用中性译法“等候室”")

        if re.search(r"\b(?:7th floor|seventh floor)\b", source, re.IGNORECASE) and any(
            _MEDICAL_RE.search(f) or "narcissu" in (ctx.game or "").lower() for f in window
        ):
            terms["7th floor"] = "7楼（临终关怀病房）"
            notes.append("结合医院/Narcissu 语境，7th floor 特指临终关怀病房所在的 7 楼")

        if re.search(r"\bdischarged?\b", source, re.IGNORECASE) and any(_MEDICAL_RE.search(f) for f in window):
            terms["discharge"] = "出院"
            notes.append("医院语境下 discharged 指“出院”，而非“放电/解雇”")

        for k, v in (ctx.glossary or {}).items():
            if k and v and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", source, re.IGNORECASE):
                terms[k] = v
                notes.append(f"遵循游戏术语表：{k} → {v}")

        return terms, notes

    def _naturalize_translation(
        self,
        clean_source: str,
        raw_nmt: str,
        key_expressions: list[KeyExpression],
        terms: dict[str, str],
        disambig_notes: list[str],
    ) -> tuple[str, list[str]]:
        """Refine raw NMT output into natural, faithful Chinese using verified expressions and context."""
        t_notes: list[str] = []
        zh = _normalize_zh_punctuation(raw_nmt)

        # Direct high-precision literary/idiomatic overrides where Argos 1.9 fails systematically
        low = clean_source.lower().rstrip(".!?")

        # 1. Idiom protection (never allow literal '打断一条腿' / '在房子上' / '一块蛋糕')
        if re.search(r"\bbreak\s+a\s+leg\b", clean_source, re.IGNORECASE):
            if "打断" in zh or "断" in zh or "腿" in zh or not zh:
                time_hint = "今晚" if re.search(r"\btonight\b", clean_source, re.IGNORECASE) else ""
                zh = f"祝你{time_hint}演出顺利！" if time_hint else "祝演出顺利！"
                t_notes.append("“break a leg”是英语祝福习语，意为“祝演出顺利/祝你好运”，不能按字面直译。")

        if re.search(r"\bon\s+the\s+house\b", clean_source, re.IGNORECASE) and re.search(
            r"在房子上|在屋子上|在屋里|在家里", zh
        ):
            zh = re.sub(
                r"是在房子上|是在屋子上|是在屋里|是在家里|在房子上|在屋子上|在屋里|在家里", "由店家免费招待", zh
            )
            t_notes.append("“on the house”为固定习语，指由店家免费请客。")

        if re.search(r"\bpiece\s+of\s+cake\b", clean_source, re.IGNORECASE) and "蛋糕" in zh:
            zh = re.sub(r"一块蛋糕|一片蛋糕", "小菜一碟", zh)
            t_notes.append("“a piece of cake”为习语，意为“小菜一碟/轻而易举”。")

        if re.search(r"\bonce\s+in\s+a\s+blue\s+moon\b", clean_source, re.IGNORECASE) and re.search(r"蓝色的?月亮", zh):
            zh = re.sub(r"曾经在蓝色的?月亮[里中]|在蓝色的?月亮[里中]一次|蓝月亮中一次", "极少", zh)
            t_notes.append("“once in a blue moon”为习语，意为“千载难逢/极其罕见”。")

        # 2. Collocation & fixed-pattern naturalization
        if re.search(r"\bexchange(?:s|d|ing)?\s+words\b", clean_source, re.IGNORECASE):
            zh = re.sub(r"交换言论|交换言语|交换词汇|交换话语|交换词语|交流言论", "交谈", zh)
            if "需要与任何人交谈" in zh and low.startswith("the need to exchange words"):
                zh = "与任何人交谈的必要。"
            t_notes.append("“exchange words (with someone)”在语境中指“与人交谈/搭话”，避免直译为“交换言论”。")

        if re.search(r"\b(couldn't|could not)\s+help\s+but\s+wonder\b", clean_source, re.IGNORECASE):
            zh = re.sub(r"忍不住想着|不禁想着|不得不怀疑", "忍不住想知道", zh)
            if zh and not zh.endswith(("。", "！", "？")):
                zh += "。"
            t_notes.append("“couldn't help but wonder”译作“忍不住想知道”，比“忍不住想着”更自然。")

        if re.search(r"\bon\s+the\s+healthy\s+side\b", clean_source, re.IGNORECASE):
            zh = re.sub(r"不是健康的一面|在健康的一边|在健康方面", "身体不算健康", zh)
            t_notes.append("“not on the healthy side”是委婉表达，意为“身体不算健康/偏弱”。")

        if re.search(r"\bmiddle\s+school\b", clean_source, re.IGNORECASE) and "中书门下" in zh:
            zh = zh.replace("入中书门下", "升入中学").replace("中书门下", "中学")

        if re.search(r"\b(spring|summer|fall|autumn|winter)\s+left\b", clean_source, re.IGNORECASE) and "左边" in zh:
            zh = zh.replace("左边", "离去")
            t_notes.append("“left”在此是动词 leave（离开/逝去）的过去式，而非方向“左边”。")

        if re.search(r"\bat\s+some\s+point\b", clean_source, re.IGNORECASE):
            zh = re.sub(r"在某一点上|在某个点上", "不知从何时起", zh)

        if re.search(r"\bin\s+the\s+midst\s+of\b", clean_source, re.IGNORECASE):
            zh = re.sub(r"在.*?的中间", lambda m: m.group(0).replace("的中间", "之中"), zh)

        if re.search(r"\bunder\s+the\s+weather\b", clean_source, re.IGNORECASE) and "天气" in zh:
            zh = re.sub(r"在天气之下|在天气下面", "身体不太舒服", zh)
            t_notes.append("“under the weather”为习语，指“身体不适/有点小病”。")

        if re.search(r"\bat\s+a\s+loss\b", clean_source, re.IGNORECASE) and ("损失" in zh or "亏损" in zh):
            zh = re.sub(r"处于损失状态|蒙受损失|亏本", "不知所措", zh)

        # 3. Context term replacements (waiting room, glossary, etc.)
        for term, meaning in terms.items():
            if term.lower() == "waiting room":
                zh = re.sub(
                    r"(?:候车|候诊|候机|候客|等候|等待)(?:的)?(?:房间|大厅|室|厅|区)",
                    meaning,
                    zh,
                )
            elif meaning and meaning not in zh and len(clean_source.split()) <= 4:
                zh = meaning

        # 4. Polish common NMT awkwardness
        zh = re.sub(r"除了([^外]+?)外是空的", r"空无一人，只有\1", zh)
        zh = re.sub(r"看着雪落。", "看着雪花飘落。", zh)
        zh = _normalize_zh_punctuation(zh)

        # Ensure sentence-final punctuation matches source sentence if it is a complete sentence
        if zh and clean_source.endswith(".") and not zh.endswith(("。", "！", "？", "……", "”", "」")):
            zh += "。"
        elif zh and clean_source.endswith("?") and not zh.endswith(("？", "！")):
            zh = zh.rstrip("。") + "？"
        elif zh and clean_source.endswith("!") and not zh.endswith(("！", "？")):
            zh = zh.rstrip("。") + "！"

        return zh, t_notes

    def translate(
        self,
        ctx: TranslationContext,
        key_expressions: list[KeyExpression],
    ) -> TranslationResult:
        t0 = time.perf_counter()
        original = ctx.effective_source_text()
        clean = _clean_dialogue_surface(original)
        terms, disambig_notes = self._context_disambiguate_terms(original, ctx)
        ambig_flag, ambig_reason = detect_ambiguity(original, ctx)
        tone = detect_tone_and_intent(original, ctx)

        raw_nmt = ""
        used_fallback = False
        if clean:
            try:
                raw_nmt = self._worker.translate(clean)
            except Exception:
                used_fallback = True
                raw_nmt = ""

        if raw_nmt:
            translated, t_notes = self._naturalize_translation(clean, raw_nmt, key_expressions, terms, disambig_notes)
        else:
            # Graceful offline fallback if CTranslate2 runtime is unavailable in an isolated unit test
            translated, t_notes = self._naturalize_translation(clean, "", key_expressions, terms, disambig_notes)
            if not translated:
                translated = "（离线翻译模型未就绪，请结合下方句型与搭配拆解理解）"

        # Add expression notes for non-literal key expressions
        for expr in key_expressions[:3]:
            if expr.category in ("习语", "固定句型", "动词短语", "固定搭配"):
                note = f"“{expr.text}”（{expr.category}）意为“{expr.meaning}”"
                if note not in t_notes:
                    t_notes.append(note)

        # Build concise context summary
        before = ctx.bounded_before()
        ctx_parts = []
        if ctx.game:
            ctx_parts.append(f"游戏：{ctx.game}")
        if ctx.speaker:
            ctx_parts.append(f"说话人：{ctx.speaker}")
        if before:
            ctx_parts.append(f"上文：“{before[-1][:56]}”")
        context_summary = " · ".join(ctx_parts) if ctx_parts else "单句独立语境"

        confidence = "low" if used_fallback else ("medium" if ambig_flag else "high")
        latency_ms = int((time.perf_counter() - t0) * 1000)

        return TranslationResult(
            dialogue_id=ctx.dialogue_id,
            dialogue_revision=ctx.dialogue_revision,
            original_text=original,
            translated_text=translated,
            literal_gloss=_normalize_zh_punctuation(raw_nmt)
            if raw_nmt and _normalize_zh_punctuation(raw_nmt) != translated
            else "",
            tone_and_intent=tone,
            key_expressions=key_expressions,
            translation_notes=t_notes,
            disambiguation_notes=disambig_notes,
            context_summary=context_summary,
            provider=self.name,
            model=self.model_name,
            confidence=confidence,
            ambiguity_flag=ambig_flag,
            ambiguity_reason=ambig_reason,
            cached=False,
            latency_ms=latency_ms,
        )


class LocalOllamaProvider:
    """Optional local LLM contextual translation provider using F-drive Ollama (e.g., qwen2.5:3b)."""

    name = "local_ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model_name: str = "qwen2.5:3b",
        timeout: float = 12.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.timeout = timeout

    def is_available(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=0.6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                names = {m.get("name", "") for m in data.get("models", [])}
                return self.model_name in names or any(n.startswith(self.model_name.split(":")[0]) for n in names)
        except Exception:
            return False

    def translate(
        self,
        ctx: TranslationContext,
        key_expressions: list[KeyExpression],
    ) -> TranslationResult:
        t0 = time.perf_counter()
        original = ctx.effective_source_text()
        clean = _clean_dialogue_surface(original)
        before = ctx.bounded_before(2)
        after = ctx.bounded_after(1)
        expr_hints = [f"{e.text} = {e.meaning}" for e in key_expressions[:4] if e.verified]

        prompt = (
            "你是精通文学与视觉小说对白的英译中专家。请输出严格 JSON 对象，字段如下：\n"
            '{"translated_text":"自然流畅、忠实原意的中文译文，绝不夹杂英文单词、不漏译否定或从句",'
            '"tone_and_intent":"原句语气与情绪简述",'
            '"disambiguation":"若有多义词或代词消歧，说明原因；否则留空"}\n'
            f"游戏：{ctx.game or '未知'}\n"
            f"上文：{json.dumps(before, ensure_ascii=False)}\n"
            f"下文：{json.dumps(after, ensure_ascii=False)}\n"
            f"已验证关键表达：{json.dumps(expr_hints, ensure_ascii=False)}\n"
            f"术语表：{json.dumps(ctx.glossary, ensure_ascii=False)}\n"
            f"当前英文台词：{clean}"
        )
        body = json.dumps(
            {
                "model": self.model_name,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.1, "num_predict": 220},
                "messages": [{"role": "user", "content": prompt}],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        content = raw.get("message", {}).get("content", "").strip()
        parsed = json.loads(content)
        zh = _normalize_zh_punctuation(str(parsed.get("translated_text") or ""))
        ok, issues = validate_translation_fidelity(clean, zh)
        if not ok:
            raise ValueError("Ollama 译文未通过忠实度校验：" + "；".join(issues))

        ambig_flag, ambig_reason = detect_ambiguity(original, ctx)
        disambig_list = [str(parsed.get("disambiguation")).strip()] if parsed.get("disambiguation") else []
        latency_ms = int((time.perf_counter() - t0) * 1000)

        return TranslationResult(
            dialogue_id=ctx.dialogue_id,
            dialogue_revision=ctx.dialogue_revision,
            original_text=original,
            translated_text=zh,
            literal_gloss="",
            tone_and_intent=str(parsed.get("tone_and_intent") or detect_tone_and_intent(original, ctx)),
            key_expressions=key_expressions,
            translation_notes=[f"本地大模型 {self.model_name} 结合上下文窗口生成并通过忠实度校验。"],
            disambiguation_notes=disambig_list,
            context_summary=f"游戏：{ctx.game}" if ctx.game else "本地上下文翻译",
            provider=self.name,
            model=self.model_name,
            confidence="medium" if ambig_flag else "high",
            ambiguity_flag=ambig_flag,
            ambiguity_reason=ambig_reason,
            cached=False,
            latency_ms=latency_ms,
        )


class TranslationService:
    """Unified translation orchestrator with revision-gated caching, async jobs, fallback, and telemetry."""

    def __init__(
        self,
        library=None,
        primary_provider: TranslationProvider | None = None,
        fallback_provider: TranslationProvider | None = None,
        max_cache: int = 512,
        project_root: Path | None = None,
        official_scripts: OfficialScriptStore | None = None,
    ):
        self.library = library
        self._nmt = fallback_provider or LocalContextualNMTProvider(project_root=project_root)
        self._primary = primary_provider or self._nmt
        self._ollama = LocalOllamaProvider()
        from locations import resolve_root

        self.local_models = LocalModels(project_root or resolve_root())
        self.official_scripts = official_scripts or OfficialScriptStore(
            db_path=(project_root / "cache/official-scripts/official_translations.db") if project_root else None
        )
        self._cache: OrderedDict[str, TranslationResult] = OrderedDict()
        self._max_cache = max_cache
        self._lock = threading.Lock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self._jobs: dict[str, dict] = {}
        self._latest_revision: dict[str, int] = {}  # dialogue_id -> latest revision

        # Telemetry metrics
        self._total_requests = 0
        self._cache_hits = 0
        self._fallback_count = 0
        self._error_count = 0
        self._total_latency_ms = 0
        self._provider_counts: dict[str, int] = {}

    def _candidates_for(self, ctx: TranslationContext, language: str) -> tuple[str, ...]:
        if ctx.model_preference == "legacy":
            return ()
        if language == "ja":
            base = (SAKURA, HY_MT3, HY_MT2)
        elif language == "en":
            base = (HY_MT3, HY_MT2)
        else:
            return ()
        pref = ctx.model_preference
        if pref == HY_MT2 and not self.local_models.available(HY_MT2) and self.local_models.available(HY_MT3):
            pref = HY_MT3
        if pref in base:
            return (pref, *(m for m in base if m != pref))
        return base

    def _cache_key(self, ctx: TranslationContext, mode: str) -> str:
        language = source_language(ctx)
        cands = self._candidates_for(ctx, language)
        resolved_model = next((m for m in cands if self.local_models.available(m)), "legacy_nmt")
        model_ver = (
            self.local_models.model_fingerprint(resolved_model) if resolved_model != "legacy_nmt" else "argos-1.9+ctx"
        )
        gloss_items = sorted((ctx.glossary or {}).items())
        gloss_ver = (
            ctx.glossary_version
            or hashlib.sha1(json.dumps(gloss_items, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
        )
        payload = {
            "id": ctx.dialogue_id,
            "rev": ctx.dialogue_revision,
            "src": ctx.effective_source_text(),
            "kind": ctx.source_kind,
            "before": ctx.bounded_before(3),
            "after": ctx.bounded_after(1),
            "speaker": ctx.speaker,
            "character_gender": ctx.character_gender,
            "style": ctx.style,
            "game": ctx.game,
            "language": language or ctx.language,
            "model_preference": ctx.model_preference,
            "model_version": model_ver,
            "prompt_version": PROMPT_VERSION,
            "glossary_version": gloss_ver,
            "glossary": gloss_items,
            "params": {"resource_mode": self.local_models._resource_mode},
            "mode": mode,
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def invalidate_dialogue(self, dialogue_id: str, new_revision: int):
        """Record latest revision so older cached/in-flight revisions are never confused with current dialogue."""
        with self._lock:
            self._latest_revision[dialogue_id] = max(new_revision, self._latest_revision.get(dialogue_id, 0))

    def is_stale(self, dialogue_id: str, revision: int) -> bool:
        if not dialogue_id:
            return False
        with self._lock:
            latest = self._latest_revision.get(dialogue_id, 0)
            return revision < latest

    def translate(self, ctx: TranslationContext, provider_mode: str = "auto") -> TranslationResult:
        """Translate synchronously using cache -> preferred provider -> safe local fallback."""
        if ctx.dialogue_id:
            self.invalidate_dialogue(ctx.dialogue_id, ctx.dialogue_revision)

        ckey = self._cache_key(ctx, provider_mode)
        with self._lock:
            self._total_requests += 1
            if ckey in self._cache:
                self._cache_hits += 1
                hit = self._cache[ckey]
                self._cache.move_to_end(ckey)
                cached_copy = TranslationResult(
                    dialogue_id=hit.dialogue_id,
                    dialogue_revision=hit.dialogue_revision,
                    original_text=hit.original_text,
                    translated_text=hit.translated_text,
                    literal_gloss=hit.literal_gloss,
                    tone_and_intent=hit.tone_and_intent,
                    key_expressions=list(hit.key_expressions),
                    translation_notes=list(hit.translation_notes),
                    disambiguation_notes=list(hit.disambiguation_notes),
                    context_summary=hit.context_summary,
                    provider=hit.provider,
                    model=hit.model,
                    confidence=hit.confidence,
                    ambiguity_flag=hit.ambiguity_flag,
                    ambiguity_reason=hit.ambiguity_reason,
                    cached=True,
                    latency_ms=0,
                    created_at=hit.created_at,
                )
                return cached_copy

        original = ctx.effective_source_text()
        key_exprs = extract_sentence_collocations(
            original,
            library=self.library,
            context_before=ctx.bounded_before(),
            limit=5,
        )

        result: TranslationResult | None = None

        language = source_language(ctx)
        candidates = self._candidates_for(ctx, language)
        has_local_llm = any(self.local_models.available(m) for m in candidates)

        # Priority #1: Official game parallel translation (e.g., Danganronpa built-in Traditional Chinese -> Simplified).
        # Stage-1 fix: never let legacy synthetic batch translations (qwen3b_* / narcissu_literary_*) preempt real Hy-MT3/Sakura.
        if self.official_scripts is not None and original:
            off_hit = self.official_scripts.lookup(ctx.game, original)
            src_tag = str((off_hit or {}).get("source_file") or "").lower()
            is_legacy_synthetic = src_tag.startswith(("qwen3b_", "qwen2", "narcissu_literary"))
            if off_hit is not None and not (is_legacy_synthetic and has_local_llm):
                note = (
                    "优先采用游戏自带官方中文译文（已自动从繁体中文转为简体中文）。"
                    if off_hit["converted_from_trad"]
                    else "优先采用游戏自带官方中文译文。"
                )
                result = TranslationResult(
                    dialogue_id=ctx.dialogue_id,
                    dialogue_revision=ctx.dialogue_revision,
                    original_text=original,
                    translated_text=off_hit["zh_simp"],
                    literal_gloss="",
                    tone_and_intent=detect_tone_and_intent(original, ctx),
                    key_expressions=key_exprs,
                    translation_notes=[note],
                    disambiguation_notes=[],
                    context_summary=f"游戏官方剧本：{ctx.game}" if ctx.game else "游戏官方剧本",
                    provider="game_official_script",
                    model="official-parallel-zh-tw->zh-cn"
                    if off_hit["converted_from_trad"]
                    else "official-parallel-zh-cn",
                    confidence="high",
                    ambiguity_flag=False,
                    ambiguity_reason="",
                    cached=False,
                    latency_ms=0,
                )

        attempted = False
        if result is None and provider_mode == "auto" and ctx.source_kind != "typewriter_partial":
            # Inject domain disambiguation hints (e.g. waiting room -> 候诊室/候车室/候机室) into glossary
            enriched_glossary = dict(ctx.glossary or {})
            disambig_notes: list[str] = []
            if language == "en":
                if re.search(r"\bwaiting rooms?\b", original, re.IGNORECASE):
                    ctx_blob = " ".join([original, *ctx.bounded_before(3), *ctx.bounded_after(1)])
                    if _MEDICAL_RE.search(ctx_blob):
                        enriched_glossary.setdefault("waiting room", "候诊室")
                        disambig_notes.append("根据医院/病房上下文将 waiting room 消歧为“候诊室”。")
                    elif _RAIL_RE.search(ctx_blob):
                        enriched_glossary.setdefault("waiting room", "候车室")
                        disambig_notes.append("根据车站/列车上下文将 waiting room 消歧为“候车室”。")
                    elif _AIR_RE.search(ctx_blob):
                        enriched_glossary.setdefault("waiting room", "候机室")
                        disambig_notes.append("根据机场/航班上下文将 waiting room 消歧为“候机室”。")
                if re.search(r"\bexchange\s+words\b", original, re.IGNORECASE):
                    enriched_glossary.setdefault("exchange words", "交谈")
                if re.search(r"\bbreak\s+a\s+leg\b", original, re.IGNORECASE):
                    enriched_glossary.setdefault("break a leg", "祝演出顺利")
                if re.search(r"\bon\s+the\s+house\b", original, re.IGNORECASE):
                    enriched_glossary.setdefault("on the house", "由店家免费招待")
                if re.search(r"\b(?:7th|seventh)\s+floor\b", original, re.IGNORECASE):
                    enriched_glossary.setdefault("7th floor", "7楼（临终关怀病房）")
            infer_ctx = (
                TranslationContext(
                    current_sentence=ctx.current_sentence,
                    dialogue_id=ctx.dialogue_id,
                    dialogue_revision=ctx.dialogue_revision,
                    current_dialogue_text=ctx.current_dialogue_text,
                    displayed_text=ctx.displayed_text,
                    page_text=ctx.page_text,
                    context_before=list(ctx.context_before),
                    context_after=list(ctx.context_after),
                    speaker=ctx.speaker,
                    game=ctx.game,
                    language=language or ctx.language,
                    model_preference=ctx.model_preference,
                    selected_text=ctx.selected_text,
                    source_kind=ctx.source_kind,
                    glossary=enriched_glossary,
                    character_gender=ctx.character_gender,
                    style=ctx.style,
                    glossary_version=ctx.glossary_version,
                )
                if enriched_glossary != ctx.glossary
                else ctx
            )
            for model_id in candidates:
                if not self.local_models.available(model_id):
                    continue
                attempted = True
                try:
                    text, metrics = self.local_models.infer(model_id, infer_ctx)
                    zh = _normalize_zh_punctuation(text)
                    ambig_flag, ambig_reason = detect_ambiguity(original, ctx)
                    model_display = metrics.get("model_name") or model_id
                    quant = metrics.get("quantization") or ""
                    ctx_dec = metrics.get("context_decision") or {}
                    ctx_tag = ctx_dec.get("category_label") or ""
                    hist_n = int(metrics.get("history_lines", 0) or 0)
                    ctx_info = f" · {ctx_tag}({hist_n}句上文)" if ctx_tag else ""
                    note = f"本地 CUDA 推理模型：{model_display} {quant}（GPU 层数 {metrics.get('gpu_layers', 0)}，{metrics.get('latency_ms', 0)} ms{ctx_info}）".strip()
                    result = TranslationResult(
                        dialogue_id=ctx.dialogue_id,
                        dialogue_revision=ctx.dialogue_revision,
                        original_text=original,
                        translated_text=zh,
                        tone_and_intent=detect_tone_and_intent(original, ctx),
                        key_expressions=key_exprs,
                        translation_notes=[note],
                        disambiguation_notes=disambig_notes,
                        context_summary=(
                            f"游戏：{ctx.game}{ctx_info}" if ctx.game else f"本地模型：{model_display}{ctx_info}"
                        ),
                        provider=metrics.get("model") or model_id,
                        model=metrics.get("model") or model_id,
                        confidence="medium" if ambig_flag else "high",
                        ambiguity_flag=ambig_flag,
                        ambiguity_reason=ambig_reason,
                        latency_ms=metrics["latency_ms"],
                    )
                    break
                except LocalModelError:
                    with self._lock:
                        self._fallback_count += 1

        if result is None and provider_mode == "ollama" and self._ollama.is_available():
            try:
                result = self._ollama.translate(ctx, key_exprs)
            except Exception:
                with self._lock:
                    self._fallback_count += 1
                result = None

        if result is None and language == "ja" and self._primary is self._nmt:
            result = TranslationResult(
                dialogue_id=ctx.dialogue_id,
                dialogue_revision=ctx.dialogue_revision,
                original_text=original,
                translated_text="",
                translation_notes=["Sakura 与 Hy-MT 当前不可用，请在本地 AI 模型设置查看状态。"],
                provider="unavailable",
                model="",
                confidence="low",
            )

        if result is None:
            try:
                result = self._primary.translate(ctx, key_exprs)
            except Exception:
                with self._lock:
                    self._fallback_count += 1
                    self._error_count += 1
                result = self._nmt.translate(ctx, key_exprs)

        with self._lock:
            self._total_latency_ms += result.latency_ms
            self._provider_counts[result.provider] = self._provider_counts.get(result.provider, 0) + 1
            if result.provider != "unavailable" and (not attempted or result.provider in candidates):
                self._cache[ckey] = result
                if len(self._cache) > self._max_cache:
                    self._cache.popitem(last=False)

        return result

    def submit(self, ctx: TranslationContext, provider_mode: str = "auto") -> str:
        """Start background async translation job without blocking caller."""
        if ctx.dialogue_id:
            self.invalidate_dialogue(ctx.dialogue_id, ctx.dialogue_revision)
        job_id = uuid.uuid4().hex
        future = self._pool.submit(self.translate, ctx, provider_mode)
        with self._lock:
            # Prune old completed jobs
            if len(self._jobs) > 48:
                done_keys = [k for k, v in self._jobs.items() if v["future"].done()]
                for k in done_keys[:24]:
                    self._jobs.pop(k, None)
            self._jobs[job_id] = {
                "future": future,
                "dialogue_id": ctx.dialogue_id,
                "dialogue_revision": ctx.dialogue_revision,
                "created": time.monotonic(),
            }
        return job_id

    def poll(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return {"error": "翻译任务已过期"}
        if not job["future"].done():
            return {"pending": True}
        with self._lock:
            self._jobs.pop(job_id, None)
        if self.is_stale(job["dialogue_id"], job["dialogue_revision"]):
            return {"stale": True, "dialogue_id": job["dialogue_id"], "dialogue_revision": job["dialogue_revision"]}
        try:
            res: TranslationResult = job["future"].result()
            return {"done": True, "result": res.to_dict()}
        except Exception as exc:
            return {"error": str(exc)}

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.pop(job_id, None)
        if job:
            job["future"].cancel()
            return True
        return False

    def stats(self) -> dict:
        with self._lock:
            total = self._total_requests
            misses = max(1, total - self._cache_hits)
            return {
                "total_requests": total,
                "cache_hits": self._cache_hits,
                "cache_hit_rate": round(self._cache_hits / total, 4) if total else 0.0,
                "cache_size": len(self._cache),
                "avg_latency_ms": round(self._total_latency_ms / misses, 1) if total > self._cache_hits else 0.0,
                "fallback_count": self._fallback_count,
                "error_count": self._error_count,
                "failure_rate": round(self._error_count / total, 4) if total else 0.0,
                "provider_usage": dict(self._provider_counts),
            }

    def close(self):
        self.local_models.close()
        if isinstance(self._nmt, LocalContextualNMTProvider):
            self._nmt._worker.close()
        self._pool.shutdown(wait=False)
