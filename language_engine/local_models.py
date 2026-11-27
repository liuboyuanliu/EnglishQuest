"""Windows llama.cpp model catalog, RTX 4060 resource management, and bilingual inference."""

from __future__ import annotations

import atexit
import concurrent.futures
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from locations import environment
from models_api import ModelError, NoRedirect, stream

from .analysis_pipeline import (
    AnalysisCoordinator,
    IncrementalStructuredAnalysisParser,
    phrase_analysis_schema,
    validate_phrase_analysis,
)
from .context_selector import DEFAULT_CONTEXT_SELECTOR, ContextSelectionDecision, detect_language_hint
from .schema import TranslationContext
from .vram_scheduler import GpuTelemetrySnapshot, OffloadDecision, SmartVramScheduler, SystemTelemetryProbe

PROMPT_VERSION = "v0.8.3-adaptive-ctx"
DEFAULT_CONTEXT_MODE = "adaptive"
ANALYSIS_FIELDS_LEGACY = ("句子主干", "语法结构", "短语搭配", "易错点", "语境解释")
ANALYSIS_FIELDS_STRUCTURED = (
    "source_text",
    "natural_translation",
    "sentence_structure",
    "subject",
    "predicate",
    "object",
    "clauses",
    "grammar_points",
    "contextual_meanings",
    "phrases",
    "collocations",
    "common_mistakes",
    "learning_notes",
)


@dataclass(frozen=True)
class Model:
    name: str
    repository: str
    file: str
    sha256: str
    license: str
    quantization: str
    subdir: str = "translation"
    alt_files: tuple[tuple[str, str, str], ...] = ()  # (filename, sha256, repository)
    role: str = "translation"

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repository}/resolve/main/{self.file}"

    @property
    def accepted_hashes(self) -> tuple[str, ...]:
        return (self.sha256, *(h for _, h, _ in self.alt_files))


HY_MT3 = "hy-mt3-1.8b"
HY_MT2 = "hy-mt2-1.8b"
SAKURA = "sakura-7b"
QWEN_MODEL = "qwen3:4b-instruct"
QWEN_GGUF = "qwen3-4b-instruct-2507"

MODELS = {
    HY_MT3: Model(
        "Hy-MT3 1.8B",
        "tencent/Hy-MT3-1.8B-GGUF",
        "Hy-MT3-1.8B-Q4_K_M.gguf",
        "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942",
        "Apache-2.0",
        "Q4_K_M",
        subdir="translation",
        role="en_primary_ja_fallback",
    ),
    HY_MT2: Model(
        "Hy-MT2 1.8B",
        "tencent/Hy-MT2-1.8B-GGUF",
        "Hy-MT2-1.8B-Q6_K.gguf",
        "d98fe604dec1f28f58f80d7d560f7177e584d3b8e5835862687660e5ff97cb40",
        "Apache-2.0",
        "Q6_K",
        subdir="translation",
        role="en_compat_fallback",
    ),
    SAKURA: Model(
        "Sakura 7B v1.0",
        "SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF",
        "sakura-7b-qwen2.5-v1.0-iq4xs.gguf",
        "30e82ca13bc1e321f4f7b77459d533d483d46200522dc5c31eef9d2f2a6335d6",
        "CC BY-NC-SA 4.0",
        "IQ4_XS",
        subdir="translation",
        role="ja_primary",
    ),
}

MODEL_FILES = {
    **MODELS,
    QWEN_GGUF: Model(
        "Qwen3 4B Instruct 2507",
        "bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF",
        "Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "2fde00ce69dd4899c70d020845e2638353015bba0fdf161b3eb965f2bca4464e",
        "Apache-2.0",
        "Q4_K_M",
        subdir="analysis",
        alt_files=(
            (
                "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
                "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
                "unsloth/Qwen3-4B-Instruct-2507-GGUF",
            ),
        ),
        role="deep_analysis",
    ),
}

PORT = 17843
ANALYSIS_PORT = 17844
ANALYSIS_IDLE_TIMEOUT_SEC = 180
OLLAMA_URL = "http://127.0.0.1:11435"
SAKURA_SYSTEM = (
    "你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文，"
    "并联系上下文正确使用人称代词，不擅自添加原文中没有的代词。"
)
SAKURA_SYSTEM_GUARDED = (
    "你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文。"
    "忠实于日文原文：若原文省略主语且未明确指明第三人称性别，严禁擅自臆测添加“他”或“她”，"
    "请保持自然的中文无主语表达，或在必要时使用中性指代（如“对方”）。"
)


def _qwen_candidate_paths(root: Path) -> list[Path]:
    return [
        root / "models" / "analysis" / "qwen3-4b" / "Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        root / "models" / "analysis" / "qwen3-4b" / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        root / "models" / "translation" / QWEN_GGUF / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        root / "models" / "translation" / QWEN_GGUF / "Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
    ]


def model_path(root: Path, model_id: str) -> Path:
    if model_id == QWEN_GGUF:
        candidates = _qwen_candidate_paths(root)
        for cand in candidates:
            if cand.is_file():
                return cand
        return candidates[0]
    spec = MODEL_FILES[model_id]
    return root / "models" / spec.subdir / model_id / spec.file


def runtime_path(root: Path) -> Path:
    return root / "runtime" / "llama.cpp-cuda" / "llama-server.exe"


def inspect_gguf_header(path: Path) -> dict:
    """Fast GGUF v2/v3 header and core metadata reader (<2ms)."""
    gguf_scalar = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
    keep_keys = {
        "general.architecture",
        "general.name",
        "general.basename",
        "general.version",
        "general.size_label",
        "general.file_type",
        "general.quantization_version",
        "general.license",
        "tokenizer.chat_template",
    }
    with path.open("rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError(f"没有有效的 GGUF 文件头：{path}")
        raw = f.read(20)
        if len(raw) != 20:
            raise ValueError(f"GGUF 文件头不完整：{path}")
        version, tensor_count, kv_count = struct.unpack("<IQQ", raw)
        if version not in (2, 3):
            raise ValueError(f"不支持的 GGUF 版本 {version}：{path}")

        def read_str(keep: bool = True) -> str | None:
            n = struct.unpack("<Q", f.read(8))[0]
            if keep:
                return f.read(n).decode("utf-8", "replace")
            f.seek(n, 1)
            return None

        def read_val(vtype: int, keep: bool = False):
            if vtype == 8:
                return read_str(keep)
            if vtype == 9:
                etype, count = struct.unpack("<IQ", f.read(12))
                if etype in gguf_scalar:
                    f.seek(count * struct.calcsize("<" + gguf_scalar[etype]), 1)
                elif etype == 8:
                    for _ in range(count):
                        read_str(False)
                else:
                    for _ in range(count):
                        read_val(etype, False)
                return None
            fmt = gguf_scalar.get(vtype)
            if not fmt:
                raise ValueError(f"未知 GGUF 元数据类型 {vtype}")
            return struct.unpack("<" + fmt, f.read(struct.calcsize("<" + fmt)))[0]

        meta: dict = {"gguf_version": version, "tensor_count": tensor_count, "kv_count": kv_count}
        for _ in range(kv_count):
            key = read_str(True)
            vtype = struct.unpack("<I", f.read(4))[0]
            keep = bool(key in keep_keys or (key and key.endswith(".block_count")))
            val = read_val(vtype, keep)
            if keep and key:
                if key == "tokenizer.chat_template":
                    meta["has_chat_template"] = bool(val)
                else:
                    meta[key] = val
    return meta


def verify_weight(path: Path, expected_hash: str | tuple[str, ...] | list[str]) -> dict:
    accepted = {expected_hash.lower()} if isinstance(expected_hash, str) else {h.lower() for h in expected_hash if h}
    with path.open("rb") as weight:
        if weight.read(4) != b"GGUF":
            raise ValueError(f"没有有效的 GGUF 文件头：{path}")
        weight.seek(0)
        actual_hash = hashlib.file_digest(weight, "sha256").hexdigest()
        if accepted and actual_hash.lower() not in accepted:
            raise ValueError(f"权重 SHA-256 不匹配：{path}")
    return {"sha256": actual_hash, "bytes": path.stat().st_size}


def source_language(ctx: TranslationContext) -> str:
    return detect_language_hint(ctx)


def prepare_model_request(
    model_id: str,
    ctx: TranslationContext,
    *,
    context_mode: str | None = None,
    use_glossary: bool = True,
) -> tuple[dict, ContextSelectionDecision | None, list[str]]:
    text = ctx.effective_source_text()
    mode = (context_mode or DEFAULT_CONTEXT_MODE).strip().lower()
    decision: ContextSelectionDecision | None = None

    if mode == "single":
        history: list[str] = []
        glossary = (
            [
                (key, value)
                for key, value in (ctx.glossary or {}).items()
                if key and value and key.casefold() in text.casefold() and "\n" not in key + value
            ][:12]
            if use_glossary
            else []
        )
    elif mode == "fixed":
        history = [line[:400] for line in ctx.bounded_before(3)]
        glossary = (
            [
                (key, value)
                for key, value in (ctx.glossary or {}).items()
                if key and value and key.casefold() in text.casefold() and "\n" not in key + value
            ][:12]
            if use_glossary
            else []
        )
    else:
        decision = DEFAULT_CONTEXT_SELECTOR.select(ctx)
        history = list(decision.selected_history)
        glossary = list(decision.selected_glossary.items()) if use_glossary else []

    if model_id == SAKURA:
        lines = "\n".join([*history, text])
        if glossary:
            terms = "\n".join(f"{key}->{value}" for key, value in glossary)
            prompt = f"根据以下术语表（可以为空）：\n{terms}\n将下面的日文文本根据对应关系和备注翻译成中文：{lines}"
        else:
            prompt = f"将下面的日文文本翻译成中文：{lines}"
        # Always preserve Sakura's exact fine-tuned system prompt (altering it pushes Sakura off-distribution
        # and actually increases ungrounded pronoun drift, as empirically observed in Stage 2 benchmarking).
        messages = [{"role": "system", "content": SAKURA_SYSTEM}, {"role": "user", "content": prompt}]
        req = {
            "model": model_id,
            "messages": messages,
            "temperature": 0.1,
            "top_p": 0.3,
            "repeat_penalty": 1.0,
            "max_tokens": 512,
        }
        return req, decision, history

    # Official Tencent Hy-MT3 / Hy-MT2 instruction format (no default system_prompt).
    bg_parts: list[str] = []
    if history:
        bg_parts.append("\n".join(history))
    if ctx.speaker and mode != "single":
        bg_parts.append(f"当前说话者：{ctx.speaker[:80]}")
    if getattr(ctx, "character_gender", "") and mode != "single":
        bg_parts.append(f"说话者性别：{ctx.character_gender[:24]}")
    if getattr(ctx, "style", "") and mode != "single":
        bg_parts.append(f"翻译风格：{ctx.style[:64]}")

    prefix = ""
    if glossary:
        terms = "\n".join(f"{key} 翻译成 {value}" for key, value in glossary)
        prefix = f"参考下面的翻译：\n{terms}\n\n"

    if bg_parts:
        background = "\n".join(bg_parts)
        content = (
            f"{prefix}【背景信息】\n{background}\n\n"
            f"请结合背景信息将以下文本翻译为简体中文，注意只需要输出翻译后的结果，不要额外解释。\n\n"
            f"【待翻译文本】\n{text}"
        )
    else:
        content = f"{prefix}将以下文本翻译为简体中文，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"

    req = {
        "model": model_id,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.7,
        "top_p": 0.6,
        "top_k": 20,
        "repeat_penalty": 1.05,
        "max_tokens": 512,
    }
    return req, decision, history


def model_request(
    model_id: str,
    ctx: TranslationContext,
    *,
    context_mode: str | None = None,
    use_glossary: bool = True,
) -> dict:
    req, _, _ = prepare_model_request(model_id, ctx, context_mode=context_mode, use_glossary=use_glossary)
    return req


def _structured_analysis_schema() -> dict:
    return {
        "type": "object",
        "required": list(ANALYSIS_FIELDS_STRUCTURED),
        "properties": {
            "source_text": {"type": "string", "maxLength": 600},
            "natural_translation": {"type": "string", "maxLength": 240},
            "sentence_structure": {"type": "string", "maxLength": 160},
            "subject": {"type": "string", "maxLength": 100},
            "predicate": {"type": "string", "maxLength": 100},
            "object": {"type": "string", "maxLength": 100},
            "clauses": {"type": "array", "items": {"type": "string", "maxLength": 110}, "maxItems": 3},
            "grammar_points": {"type": "array", "items": {"type": "string", "maxLength": 110}, "maxItems": 3},
            "contextual_meanings": {"type": "array", "items": {"type": "string", "maxLength": 110}, "maxItems": 3},
            "phrases": {"type": "array", "items": {"type": "string", "maxLength": 110}, "maxItems": 3},
            "collocations": {"type": "array", "items": {"type": "string", "maxLength": 110}, "maxItems": 3},
            "common_mistakes": {"type": "array", "items": {"type": "string", "maxLength": 110}, "maxItems": 2},
            "learning_notes": {"type": "string", "maxLength": 180},
        },
        "additionalProperties": False,
    }


def validate_structured_analysis(payload: dict, source_text: str) -> dict | None:
    """Validate 13-field Qwen3 JSON schema and verify no fabricated English expressions."""
    if not isinstance(payload, dict) or set(payload.keys()) != set(ANALYSIS_FIELDS_STRUCTURED):
        return None
    str_fields = (
        "source_text",
        "natural_translation",
        "sentence_structure",
        "subject",
        "predicate",
        "object",
        "learning_notes",
    )
    list_fields = ("clauses", "grammar_points", "contextual_meanings", "phrases", "collocations", "common_mistakes")
    for k in str_fields:
        if not isinstance(payload.get(k), str):
            return None
    for k in list_fields:
        val = payload.get(k)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            return None
    if not payload["natural_translation"].strip() or not payload["sentence_structure"].strip():
        return None

    # Source-text grounding guard: filter out phrases/collocations quoting English tokens not in source_text.
    src_low = (source_text or "").lower()
    is_en = bool(re.search(r"[A-Za-z]", source_text)) and not bool(re.search(r"[ぁ-ゖァ-ヺ]", source_text))
    src_tokens = set(re.findall(r"[a-z]+", src_low))

    def filter_grounded(items: list[str]) -> list[str]:
        kept: list[str] = []
        for item in items:
            s = item.strip()
            if not s:
                continue
            if is_en:
                # Extract the leading quoted/Latin phrase before ":" or "：" or "("
                head = re.split(r"[:：(\（—\-]", s, maxsplit=1)[0]
                latin_words = [
                    w
                    for w in re.findall(r"[a-z]{3,}", head.lower())
                    if w
                    not in {
                        "the",
                        "and",
                        "for",
                        "with",
                        "that",
                        "this",
                        "from",
                        "into",
                        "one",
                        "someone",
                        "something",
                        "sb",
                        "sth",
                        "verb",
                        "noun",
                        "adj",
                        "adv",
                    }
                ]
                if latin_words and not any(
                    w in src_tokens
                    or any(st.startswith(w[:4]) or w.startswith(st[:4]) for st in src_tokens if len(st) >= 4)
                    for w in latin_words
                ):
                    continue
            kept.append(s)
        return kept

    cleaned = dict(payload)
    cleaned["source_text"] = source_text.strip()
    if re.search(r"[ぁ-ゖァ-ヺ]", source_text) and re.search(r"[ぁ-ゖァ-ヺ]{2,}", cleaned["natural_translation"]):
        # Guard against model echoing Japanese kana into natural_translation instead of Chinese
        cleaned["natural_translation"] = ""
    cleaned["phrases"] = filter_grounded(payload["phrases"])
    cleaned["collocations"] = filter_grounded(payload["collocations"])
    cleaned["clauses"] = [x.strip() for x in payload["clauses"] if x.strip()]
    cleaned["grammar_points"] = [x.strip() for x in payload["grammar_points"] if x.strip()]
    cleaned["contextual_meanings"] = [x.strip() for x in payload["contextual_meanings"] if x.strip()]
    cleaned["common_mistakes"] = [x.strip() for x in payload["common_mistakes"] if x.strip()]
    return cleaned


def structured_to_legacy_summary(structured: dict) -> dict:
    """Project 13-field structured Qwen3 output into legacy 5-field Chinese summary while keeping structured data."""
    parts_sk = [structured.get("sentence_structure", "")]
    if structured.get("subject"):
        parts_sk.append(f"主语：{structured['subject']}")
    if structured.get("predicate"):
        parts_sk.append(f"谓语：{structured['predicate']}")
    if structured.get("object"):
        parts_sk.append(f"宾语/补语：{structured['object']}")
    collocs = [*structured.get("collocations", []), *structured.get("phrases", [])]
    gram = [*structured.get("clauses", []), *structured.get("grammar_points", [])]
    mistakes = structured.get("common_mistakes", [])
    ctx_notes = [*structured.get("contextual_meanings", []), structured.get("learning_notes", "")]
    return {
        "句子主干": "；".join(p for p in parts_sk if p)[:650],
        "语法结构": "；".join(p for p in gram if p)[:650] or structured.get("sentence_structure", "")[:650],
        "短语搭配": "；".join(p for p in collocs if p)[:650] or "（本句以基础词义直接组合）",
        "易错点": "；".join(p for p in mistakes if p)[:650] or "注意结合前后文把握时态与语气。",
        "语境解释": "；".join(p for p in ctx_notes if p)[:650] or structured.get("natural_translation", "")[:650],
        "structured": structured,
    }


class LocalModelError(RuntimeError):
    pass


class LocalModels:
    """Own loopback-only translation & warm-keepalive analysis llama.cpp servers with RTX 4060 resource management."""

    def __init__(self, root: Path, *, port: int = PORT):
        self.root = root
        self._port = port
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._active = ""
        self._loading = ""
        self._key = secrets.token_urlsafe(24)
        self._layers = 0
        self._failures: dict[str, tuple[float, str]] = {}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self._cleanup_registered = False
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self._jobs: dict[str, tuple[float, concurrent.futures.Future]] = {}

        # Dedicated warm keep-alive analysis server (never stops active translation server)
        self._analysis_lock = threading.Lock()
        self._analysis_backend: LocalModels | None = None
        self._analysis_last_used: float = 0.0
        self._analysis_timer: threading.Timer | None = None
        self._ollama_process: subprocess.Popen | None = None

        # Resource policy & cached verification / telemetry
        self._resource_mode = "balanced"  # balanced | performance | quality
        self._auto_resource = True
        self._verified_cache: dict[str, dict] = {}
        self._metrics: dict[str, dict] = {}
        self._manifest_cache: dict | None = None
        self._active_game_pid: int = 0
        self._forced_gpu_layers: int | None = None
        self.telemetry_probe = SystemTelemetryProbe()
        self.vram_scheduler = SmartVramScheduler(min_dwell_sec=45.0)
        self._last_telemetry: GpuTelemetrySnapshot | None = None
        self._last_offload_decision: OffloadDecision | None = None
        self.analysis_coordinator = AnalysisCoordinator(
            runner=self._run_coordinated_analysis,
            phrase_runner=self._run_phrase_analysis,
            model_fingerprint_fn=lambda: self.model_fingerprint(QWEN_GGUF),
            prompt_version=PROMPT_VERSION,
        )
        self._load_config()

    def _config_path(self) -> Path:
        return self.root / "data" / "local-models-config.json"

    def _load_config(self) -> None:
        cfg = self._config_path()
        if cfg.is_file():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                mode = str(data.get("resource_mode") or "balanced")
                if mode in ("balanced", "performance", "quality"):
                    self._resource_mode = mode
                self._auto_resource = bool(data.get("auto_resource", True))
            except (OSError, ValueError):
                pass

    def set_resource_policy(self, resource_mode: str = "balanced", auto_resource: bool = True) -> dict:
        if resource_mode not in ("balanced", "performance", "quality"):
            raise ValueError("无效的资源模式，仅支持 performance / balanced / quality。")
        if resource_mode != self._resource_mode:
            self.vram_scheduler.reset()
        self._resource_mode = resource_mode
        self._auto_resource = bool(auto_resource)
        cfg = self._config_path()
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps(
                {"resource_mode": self._resource_mode, "auto_resource": self._auto_resource},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {"resource_mode": self._resource_mode, "auto_resource": self._auto_resource}

    def _trace(self, event: str, payload: dict) -> None:
        try:
            trace_file = self.root / "diagnostics" / "local-models" / "inference-trace.jsonl"
            trace_file.parent.mkdir(parents=True, exist_ok=True)
            if trace_file.is_file() and trace_file.stat().st_size >= 2 * 1024 * 1024:
                backup = trace_file.with_suffix(".jsonl.1")
                if backup.exists():
                    backup.unlink()
                trace_file.replace(backup)
            record = {"time": datetime.now(UTC).isoformat(), "event": event, **payload}
            with trace_file.open("a", encoding="utf-8") as out:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _record_metric(self, model_id: str, latency_ms: int, ok: bool, tokens: int = 0) -> None:
        m = self._metrics.setdefault(
            model_id,
            {
                "requests": 0,
                "errors": 0,
                "total_latency_ms": 0,
                "avg_latency_ms": 0,
                "last_latency_ms": 0,
                "total_tokens": 0,
            },
        )
        m["requests"] += 1
        if ok:
            m["total_latency_ms"] += latency_ms
            m["last_latency_ms"] = latency_ms
            m["total_tokens"] += tokens
            ok_cnt = max(1, m["requests"] - m["errors"])
            m["avg_latency_ms"] = round(m["total_latency_ms"] / ok_cnt)
        else:
            m["errors"] += 1

    def _load_manifest(self) -> dict:
        mpath = self.root / "models" / "model-manifest.json"
        if mpath.is_file():
            try:
                self._manifest_cache = json.loads(mpath.read_text(encoding="utf-8"))
                return self._manifest_cache
            except (OSError, ValueError):
                pass
        return self._manifest_cache or {}

    def model_fingerprint(self, model_id: str) -> str:
        spec = MODEL_FILES.get(model_id)
        if not spec:
            return model_id
        info = self._verified_cache.get(model_id)
        sha = (info or {}).get("sha256") or spec.sha256
        return f"{model_id}:{spec.quantization}:{sha[:12]}"

    def resolve_hy_mt(self) -> str:
        """Return installed Hy-MT model id, preferring Hy-MT3 1.8B over Hy-MT2 1.8B."""
        if self.available(HY_MT3):
            return HY_MT3
        if self.available(HY_MT2):
            return HY_MT2
        return HY_MT3

    def submit(self, operation, *args) -> str:
        now = time.monotonic()
        self._jobs = {
            key: (started, future)
            for key, (started, future) in self._jobs.items()
            if not future.done() or now - started < 120
        }
        if len(self._jobs) >= 8:
            raise ValueError("待处理的模型请求过多，请稍后重试。")
        key = uuid.uuid4().hex
        self._jobs[key] = (now, self._pool.submit(operation, *args))
        return key

    def set_active_game_pid(self, pid: int) -> None:
        self._active_game_pid = max(0, int(pid or 0))
        if self._active_game_pid == 0:
            self.vram_scheduler.reset()

    def vram_telemetry(self) -> dict:
        snap = self.telemetry_probe.sample(
            active_translation_model=self._active,
            active_game_pid=self._active_game_pid,
        )
        self._last_telemetry = snap
        return {
            "snapshot": snap.to_dict(),
            "resource_mode": self._resource_mode,
            "scheduler": self.vram_scheduler.stats(),
            "last_decision": self._last_offload_decision.to_dict() if self._last_offload_decision else None,
        }

    def submit_analysis(self, ctx: TranslationContext, translation: str = "") -> str:
        """Foreground Qwen3 analysis with cache, deduplication, cancellation, and validated progressive fields."""
        return self.analysis_coordinator.submit_foreground(ctx, translation)

    def submit_preanalysis(self, ctx: TranslationContext, translation: str = "") -> str | None:
        """Low-priority background Qwen3 pre-analysis when dialogue settles and GPU/CPU is idle."""
        if not self.analysis_available():
            return None
        return self.analysis_coordinator.submit_preanalysis(ctx, translation)

    def submit_phrase_analysis(self, ctx: TranslationContext, phrase: str) -> str:
        """Compact on-demand Qwen3 phrase analysis."""
        return self.analysis_coordinator.submit_phrase_analysis(ctx, phrase)

    def cancel_analysis(self, *, job_id: str = "", active_dialogue_id: str = "", active_revision: int = 0) -> dict:
        if job_id:
            return {"cancelled": int(self.analysis_coordinator.cancel_job(job_id))}
        return {
            "cancelled": self.analysis_coordinator.cancel_stale(
                active_dialogue_id=active_dialogue_id,
                active_revision=active_revision,
            )
        }

    def poll(self, key: str) -> dict:
        if key in self.analysis_coordinator._jobs:
            return self.analysis_coordinator.poll(key)
        entry = self._jobs.get(key)
        if entry is None:
            return {"error": "模型请求已过期。"}
        future = entry[1]
        if not future.done():
            return {"pending": True}
        self._jobs.pop(key, None)
        try:
            return {"result": future.result()}
        except (OSError, ValueError, LocalModelError) as exc:
            return {"error": str(exc)}

    def available(self, model_id: str) -> bool:
        return (
            model_id in MODEL_FILES and runtime_path(self.root).is_file() and model_path(self.root, model_id).is_file()
        )

    def scan_and_verify(self, verify_hash: bool = False) -> dict:
        """Non-blocking scan (or full SHA-256 verification when verify_hash=True) of all local models."""
        manifest = self._load_manifest()
        manifest_models = manifest.get("models", {}) if isinstance(manifest, dict) else {}
        for mid, spec in MODEL_FILES.items():
            p = model_path(self.root, mid)
            if not p.is_file():
                self._verified_cache.pop(mid, None)
                continue
            st = p.stat()
            m_entry = manifest_models.get(mid, {})
            if (
                not verify_hash
                and m_entry.get("sha256")
                and int(m_entry.get("bytes", 0)) == st.st_size
                and m_entry["sha256"].lower() in {h.lower() for h in spec.accepted_hashes}
            ):
                self._verified_cache[mid] = {
                    "sha256": m_entry["sha256"],
                    "bytes": st.st_size,
                    "verified": True,
                    "source": "manifest",
                }
                continue
            if verify_hash:
                try:
                    info = verify_weight(p, spec.accepted_hashes)
                    header = inspect_gguf_header(p)
                    self._verified_cache[mid] = {**info, "verified": True, "header": header, "source": "sha256"}
                except (OSError, ValueError) as exc:
                    self._verified_cache[mid] = {"verified": False, "error": str(exc), "bytes": st.st_size}
        return self.status()

    def import_local_file(self, model_id: str, source_path: str | Path) -> dict:
        if model_id not in MODEL_FILES:
            raise ValueError(f"未知模型 ID：{model_id}")
        src = Path(source_path).resolve()
        if not src.is_file():
            raise ValueError(f"找不到模型文件：{src}")
        spec = MODEL_FILES[model_id]
        info = verify_weight(src, spec.accepted_hashes)
        target = model_path(self.root, model_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        if src != target.resolve():
            with tempfile.TemporaryDirectory(dir=target.parent) as work:
                pending = Path(work) / target.name
                shutil.copyfile(src, pending)
                verify_weight(pending, spec.accepted_hashes)
                if target.exists():
                    target.unlink()
                pending.rename(target)
        self._verified_cache[model_id] = {**info, "verified": True, "source": "import"}
        self._failures.pop(model_id, None)
        return {"model_id": model_id, "path": str(target), **info}

    def start_model(self, model_id: str) -> dict:
        if model_id == QWEN_GGUF:
            with self._analysis_lock:
                self._ensure_analysis_server()
                layers = self._analysis_backend._layers if self._analysis_backend else 0
            return {"model_id": model_id, "state": "当前运行模型", "gpu_layers": layers}
        if not self.available(model_id):
            raise LocalModelError(f"{MODEL_FILES[model_id].name} 的权重或 CUDA 运行时尚未安装")
        with self._lock:
            self._load(model_id)
            return {"model_id": model_id, "state": "当前运行模型", "gpu_layers": self._layers}

    def reload_model(self, model_id: str) -> dict:
        if model_id == QWEN_GGUF:
            with self._analysis_lock:
                self._stop_analysis_server()
                self._ensure_analysis_server()
                layers = self._analysis_backend._layers if self._analysis_backend else 0
            return {"model_id": model_id, "state": "当前运行模型", "gpu_layers": layers}
        with self._lock:
            self._stop()
            self._failures.pop(model_id, None)
            self._load(model_id)
            return {"model_id": model_id, "state": "当前运行模型", "gpu_layers": self._layers}

    def _model_state(self, model_id: str, path: Path, active_id: str, runtime_ok: bool) -> str:
        if not path.is_file():
            return "未安装"
        if self._loading == model_id:
            return "加载中"
        if active_id == model_id:
            return "当前运行模型"
        err = self._failures.get(model_id, (0, ""))[1]
        if err:
            return "加载失败"
        vinfo = self._verified_cache.get(model_id)
        if vinfo and vinfo.get("verified"):
            if runtime_ok:
                return "推理可用" if model_id in (HY_MT3, SAKURA, QWEN_GGUF) else "备用模型"
            return "校验通过"
        return "已找到"

    def _runtime_info(self) -> dict:
        rt = runtime_path(self.root)
        dep = rt.parent / "deployment.json"
        if dep.is_file():
            try:
                return json.loads(dep.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        return {}

    def _vram_used_mib(self) -> tuple[int, int]:
        try:
            run = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=environment(self.root),
            )
            used, total = [int(x.strip()) for x in run.stdout.splitlines()[0].split(",")[:2]]
            return used, total
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return 0, 0

    def status(self) -> dict:
        # Fast manifest hydration without blocking UI on multi-GB hashing
        if not self._verified_cache:
            manifest = self._load_manifest()
            m_models = manifest.get("models", {}) if isinstance(manifest, dict) else {}
            for mid, spec in MODEL_FILES.items():
                p = model_path(self.root, mid)
                entry = m_models.get(mid, {})
                if (
                    p.is_file()
                    and entry.get("sha256")
                    and int(entry.get("bytes", 0)) == p.stat().st_size
                    and entry["sha256"].lower() in {h.lower() for h in spec.accepted_hashes}
                ):
                    self._verified_cache[mid] = {"sha256": entry["sha256"], "bytes": p.stat().st_size, "verified": True}

        active = self._active if self._process and self._process.poll() is None else ""
        analysis_active = bool(
            self._analysis_backend
            and self._analysis_backend._process
            and self._analysis_backend._process.poll() is None
        )
        rt_present = runtime_path(self.root).is_file()
        rt_info = self._runtime_info()
        vram_used, vram_total = self._vram_used_mib() if rt_present else (0, 0)

        def build_entry(mid: str, spec: Model, is_active: bool, layers: int | None) -> dict:
            p = model_path(self.root, mid)
            size = p.stat().st_size if p.is_file() else 0
            vinfo = self._verified_cache.get(mid, {})
            met = self._metrics.get(mid, {})
            state = self._model_state(mid, p, mid if is_active else "", rt_present)
            device = (
                "CUDA0"
                if (is_active and (layers or 0) > 0)
                else ("CPU" if is_active else ("CUDA0 / 混合" if mid != QWEN_GGUF else "CPU / 按需 GPU"))
            )
            return {
                "id": mid,
                "name": spec.name,
                "role": spec.role,
                "license": spec.license,
                "quantization": spec.quantization,
                "path": str(p),
                "bytes": size,
                "sha256": vinfo.get("sha256") or (spec.sha256 if size else ""),
                "sha256_verified": bool(vinfo.get("verified")),
                "backend": "llama.cpp CUDA 12.4" if rt_present else "未安装运行时",
                "device": device,
                "gpu_layers": layers if is_active else None,
                "avg_latency_ms": met.get("avg_latency_ms", 0),
                "requests": met.get("requests", 0),
                "errors": met.get("errors", 0),
                "state": state,
                "ready_green": state in ("当前运行模型", "推理可用"),
                "error": self._failures.get(mid, (0, ""))[1],
            }

        # Show installed Hy-MT3 + Sakura (and Hy-MT2 only if actually present on disk to avoid clutter)
        visible_translation_ids = [HY_MT3, SAKURA]
        if model_path(self.root, HY_MT2).is_file():
            visible_translation_ids.insert(1, HY_MT2)

        qwen_entry = build_entry(
            QWEN_GGUF,
            MODEL_FILES[QWEN_GGUF],
            analysis_active,
            self._analysis_backend._layers if analysis_active and self._analysis_backend else None,
        )
        gguf_ready = self.available(QWEN_GGUF)
        return {
            "runtime": str(runtime_path(self.root)),
            "runtime_present": rt_present,
            "runtime_version": rt_info.get("version", ""),
            "cuda_detected": bool(rt_info.get("cuda_detected", rt_present)),
            "vram_used_mib": vram_used,
            "vram_total_mib": vram_total,
            "resource_mode": self._resource_mode,
            "auto_resource": self._auto_resource,
            "active": active,
            "gpu_layers": self._layers if active else None,
            "prompt_version": PROMPT_VERSION,
            "analysis_stats": self.analysis_coordinator.stats(),
            "vram_scheduler": self.vram_scheduler.stats(),
            "analysis": {
                "model": MODEL_FILES[QWEN_GGUF].name if gguf_ready else QWEN_MODEL,
                "id": QWEN_GGUF,
                "license": "Apache-2.0",
                "quantization": MODEL_FILES[QWEN_GGUF].quantization,
                "installed_manifest": self.qwen_manifest.is_file(),
                "gguf_ready": gguf_ready,
                "gguf_path": str(model_path(self.root, QWEN_GGUF)),
                "active": analysis_active,
                "state": qwen_entry["state"],
                "sha256_verified": qwen_entry["sha256_verified"],
                "bytes": qwen_entry["bytes"],
                "gpu_layers": qwen_entry["gpu_layers"],
                "avg_latency_ms": qwen_entry["avg_latency_ms"],
                "device": qwen_entry["device"],
                "backend": qwen_entry["backend"],
                "path": str(model_path(self.root, QWEN_GGUF)) if gguf_ready else str(self.qwen_manifest),
            },
            "models": [
                build_entry(mid, MODELS[mid], active == mid, self._layers if active == mid else None)
                for mid in visible_translation_ids
            ],
        }

    @property
    def qwen_manifest(self) -> Path:
        return self.root / "models/ollama/manifests/registry.ollama.ai/library/qwen3/4b-instruct"

    def analyze(self, ctx: TranslationContext, translation: str) -> dict:
        if not self.analysis_available() or not self._analysis_lock.acquire(blocking=False):
            return {}
        try:
            return self._analyze(ctx, translation)
        finally:
            self._analysis_lock.release()

    def analysis_available(self) -> bool:
        return self.available(QWEN_GGUF) or self.qwen_manifest.is_file()

    def _ollama_ready(self) -> bool:
        try:
            with self._opener.open(f"{OLLAMA_URL}/api/tags", timeout=1) as response:
                return any(model.get("name") == QWEN_MODEL for model in json.load(response).get("models", []))
        except (OSError, ValueError):
            return False

    def _ensure_ollama(self) -> bool:
        if self._ollama_ready():
            return True
        exe = self.root / "cache/ollama-qa/cpu/ollama.exe"
        if not exe.is_file() or (self._ollama_process and self._ollama_process.poll() is None):
            return False
        env = environment(self.root)
        env.update(OLLAMA_HOST="127.0.0.1:11435", OLLAMA_NOPRUNE="1")
        log = self.root / "logs" / "ollama-analysis.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with log.open("ab") as output:
                self._ollama_process = subprocess.Popen(
                    [str(exe), "serve"],
                    cwd=exe.parent,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            self._register_cleanup()
        except OSError:
            return False
        for _ in range(20):
            if self._ollama_ready():
                return True
            if self._ollama_process.poll() is not None:
                break
            time.sleep(0.2)
        return False

    def _schedule_analysis_idle_stop(self) -> None:
        if self._analysis_timer is not None:
            self._analysis_timer.cancel()
        self._analysis_last_used = time.monotonic()

        def _check_idle():
            if not self._analysis_lock.acquire(blocking=False):
                return
            try:
                if time.monotonic() - self._analysis_last_used >= ANALYSIS_IDLE_TIMEOUT_SEC - 1:
                    self._stop_analysis_server()
            finally:
                self._analysis_lock.release()

        self._analysis_timer = threading.Timer(ANALYSIS_IDLE_TIMEOUT_SEC, _check_idle)
        self._analysis_timer.daemon = True
        self._analysis_timer.start()

    def _stop_analysis_server(self) -> None:
        if self._analysis_timer is not None:
            self._analysis_timer.cancel()
            self._analysis_timer = None
        if self._analysis_backend is not None:
            self._analysis_backend.close()
            atexit.unregister(self._analysis_backend._shutdown)
            self._analysis_backend = None

    def _ensure_analysis_server(self) -> LocalModels:
        snap = self.telemetry_probe.sample(
            active_translation_model=self._active,
            active_game_pid=self._active_game_pid,
        )
        self._last_telemetry = snap
        decision = self.vram_scheduler.decide_qwen_layers(self._resource_mode, snap)
        self._last_offload_decision = decision

        running = (
            self._analysis_backend is not None
            and self._analysis_backend._process is not None
            and self._analysis_backend._process.poll() is None
        )
        if running and not decision.should_reload:
            return self._analysis_backend

        self._trace(
            "qwen_offload_decision",
            {
                "mode": self._resource_mode,
                "gpu_layers": decision.gpu_layers,
                "device": decision.device,
                "coexist": decision.coexistence_allowed,
                "reload": decision.should_reload,
                "emergency": decision.emergency_downgrade,
                "vram_free_mib": snap.vram_free_mib,
                "game_vram_mib": snap.game_vram_mib,
                "gpu_util_pct": snap.gpu_util_pct,
                "fps": snap.game_fps,
                "frame_time_p95_ms": snap.frame_time_p95_ms,
                "reason": decision.reason,
            },
        )
        self._stop_analysis_server()
        backend = LocalModels(self.root, port=ANALYSIS_PORT)
        backend._resource_mode = self._resource_mode
        backend._auto_resource = self._auto_resource
        backend._forced_gpu_layers = decision.gpu_layers
        if self._active:
            backend._active = self._active
        backend._load(QWEN_GGUF)
        self._analysis_backend = backend
        self._register_cleanup()
        return backend

    def _run_coordinated_analysis(
        self,
        ctx: TranslationContext,
        translation: str,
        cancel_event: threading.Event,
        on_partial,
    ) -> dict:
        if cancel_event.is_set() or not self.analysis_available():
            return {}
        with self._analysis_lock:
            if cancel_event.is_set():
                return {}
            src = ctx.effective_source_text()
            lang = source_language(ctx)
            started = time.monotonic()
            if self.available(QWEN_GGUF):
                prompt, schema = self._build_analysis_prompt(ctx, translation)
                raw = self._analyze_gguf_stream(
                    prompt,
                    schema,
                    source_text=src,
                    language=lang,
                    cancel_event=cancel_event,
                    on_partial=on_partial,
                )
                if cancel_event.is_set():
                    return {}
                if isinstance(raw, dict):
                    validated = validate_structured_analysis(raw, src)
                    if validated is not None:
                        if not validated.get("natural_translation") and translation:
                            validated["natural_translation"] = translation
                        latency = round((time.monotonic() - started) * 1000)
                        self._record_metric(QWEN_GGUF, latency, True)
                        self._trace(
                            "analysis_ok",
                            {
                                "model": QWEN_GGUF,
                                "latency_ms": latency,
                                "lang": lang,
                                "gpu_layers": self._analysis_backend._layers if self._analysis_backend else 0,
                                "streamed": True,
                            },
                        )
                        return structured_to_legacy_summary(validated)
                self._record_metric(QWEN_GGUF, round((time.monotonic() - started) * 1000), False)
            return self._analyze(ctx, translation)

    def _run_phrase_analysis(
        self,
        ctx: TranslationContext,
        phrase: str,
        cancel_event: threading.Event,
    ) -> dict:
        if cancel_event.is_set() or not self.available(QWEN_GGUF):
            return {}
        with self._analysis_lock:
            if cancel_event.is_set():
                return {}
            src = ctx.effective_source_text()
            lang = source_language(ctx)
            started = time.monotonic()
            evidence = json.dumps({"原句": src, "短语": phrase, "语种": lang or "en"}, ensure_ascii=False)
            prompt = (
                "你是双语精读教师。请用极简简体中文分析指定短语在原句中的含义、语法角色、语境细微差异与常见易错点，"
                "严格输出 JSON（每字段<=45字），严禁编造原句中不存在的词。\n" + evidence
            )
            raw = self._analyze_gguf_stream(
                prompt,
                phrase_analysis_schema(),
                source_text=src,
                language=lang,
                cancel_event=cancel_event,
                on_partial=None,
                max_tokens=260,
                schema_name="phrase_analysis",
            )
            if cancel_event.is_set() or not isinstance(raw, dict):
                return {}
            validated = validate_phrase_analysis(raw, src, phrase)
            if validated is not None:
                latency = round((time.monotonic() - started) * 1000)
                self._record_metric(QWEN_GGUF, latency, True)
                self._trace("phrase_analysis_ok", {"model": QWEN_GGUF, "latency_ms": latency, "phrase": phrase[:80]})
                return validated
            return {}

    def _analyze_gguf_stream(
        self,
        prompt: str,
        schema: dict,
        *,
        source_text: str,
        language: str,
        cancel_event: threading.Event,
        on_partial=None,
        max_tokens: int = 720,
        schema_name: str = "dialogue_analysis",
    ) -> dict | None:
        """Stream Qwen3 JSON tokens via SSE, emitting ONLY completed schema-validated fields and honoring cancellation."""
        try:
            backend = self._ensure_analysis_server()
            if cancel_event.is_set():
                return None
            body = {
                "model": QWEN_GGUF,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
                "max_tokens": max_tokens,
                "stream": True,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "strict": True,
                        "schema": schema,
                    },
                },
            }
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:{backend._port}/v1/chat/completions",
                data=data,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {backend._key}"},
            )
            parser = IncrementalStructuredAnalysisParser(source_text, language) if on_partial is not None else None
            full_chunks: list[str] = []
            with backend._opener.open(req, timeout=60) as resp:
                for raw_line in resp:
                    if cancel_event.is_set():
                        self._trace("analysis_cancelled", {"model": QWEN_GGUF})
                        return None
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    payload_str = line[5:].strip()
                    if payload_str == "[DONE]":
                        break
                    try:
                        chunk_obj = json.loads(payload_str)
                        delta = chunk_obj.get("choices", [{}])[0].get("delta", {}).get("content") or ""
                    except (ValueError, IndexError, KeyError, TypeError):
                        continue
                    if not delta:
                        continue
                    full_chunks.append(delta)
                    if parser is not None and on_partial is not None:
                        newly = parser.feed(delta)
                        if newly:
                            on_partial(newly, parser.progress)
            self._schedule_analysis_idle_stop()
            content = "".join(full_chunks).strip()
            return json.loads(content) if content else None
        except (OSError, ValueError, LocalModelError, KeyError, IndexError, TypeError) as exc:
            if cancel_event.is_set():
                return None
            self._trace("analysis_error", {"model": QWEN_GGUF, "error": str(exc)})
            self._stop_analysis_server()
            return None

    def _build_analysis_prompt(self, ctx: TranslationContext, translation: str) -> tuple[str, dict]:
        src = ctx.effective_source_text()
        lang = source_language(ctx)
        prior = ctx.bounded_before(3)
        evidence = json.dumps({"原文": src, "前文": prior, "参考译文": translation}, ensure_ascii=False)
        if lang == "ja":
            prompt = (
                "你是专业日语语法教师。请全部使用简体中文输出严格 JSON（每个字段<=30字，每个数组1-2条最核心内容，总字数<=260字）。"
                "注意：natural_translation 必须是自然流畅的简体中文译文（严禁填日文原文或假名），"
                "并且必须采用日语语法（助词、动词活用、主语省略、敬语、接续、修饰、句末语气），切勿机械套用英语主谓宾"
                "（主语省略时 subject 写“省略（隐含：…）”，无宾语写“无”）。严禁编造原文不存在的词。\n" + evidence
            )
        else:
            prompt = (
                "你是专业英语教师。请用极简简体中文输出严格 JSON（每个字段<=30字，每个数组1-2条最核心内容，总字数<=260字）。"
                "标注主谓宾、从句、固定搭配/动词短语/习语/句型、语境词义与易错点。严禁编造原文不存在的词，source_text 原样保留原文。\n"
                + evidence
            )
        return prompt, _structured_analysis_schema()

    def _analyze(self, ctx: TranslationContext, translation: str) -> dict:
        src = ctx.effective_source_text()
        started = time.monotonic()

        # Priority 1: Direct llama.cpp GGUF (Qwen3-4B-Instruct-2507), no Ollama dependency required.
        if self.available(QWEN_GGUF):
            prompt, schema = self._build_analysis_prompt(ctx, translation)
            raw = self._analyze_gguf(prompt, schema)
            if isinstance(raw, dict):
                # Accept either 13-field structured JSON or 5-field legacy dict (e.g. from unit test mocks)
                if set(raw.keys()) == set(ANALYSIS_FIELDS_LEGACY) and all(
                    isinstance(v, str) and 0 < len(v.strip()) <= 650 for v in raw.values()
                ):
                    self._record_metric(QWEN_GGUF, round((time.monotonic() - started) * 1000), True)
                    return {field: raw[field].strip() for field in ANALYSIS_FIELDS_LEGACY}
                validated = validate_structured_analysis(raw, src)
                if validated is not None:
                    if not validated.get("natural_translation") and translation:
                        validated["natural_translation"] = translation
                    latency = round((time.monotonic() - started) * 1000)
                    self._record_metric(QWEN_GGUF, latency, True)
                    self._trace(
                        "analysis_ok", {"model": QWEN_GGUF, "latency_ms": latency, "lang": source_language(ctx)}
                    )
                    return structured_to_legacy_summary(validated)
            self._record_metric(QWEN_GGUF, round((time.monotonic() - started) * 1000), False)

        # Fallback: Ollama qwen3:4b-instruct if manifest installed
        fields = ANALYSIS_FIELDS_LEGACY
        legacy_schema = {
            "type": "object",
            "required": list(fields),
            "properties": {field: {"type": "string", "maxLength": 650} for field in fields},
            "additionalProperties": False,
        }
        evidence = json.dumps({"原文": src, "前文": ctx.bounded_before(3), "已有译文": translation}, ensure_ascii=False)
        legacy_prompt = "用简体中文分析以下游戏对白，按给定字段输出 JSON，不添加没有依据的背景或人物。\n" + evidence
        if self.qwen_manifest.is_file() and self._ensure_ollama():
            try:
                result = json.loads(
                    stream(
                        {
                            "provider": "ollama",
                            "url": OLLAMA_URL,
                            "model": QWEN_MODEL,
                            "key": "",
                            "schema": legacy_schema,
                            "cpu_only": os.getenv("EQ_QWEN_ANALYSIS_DEVICE") != "auto" or bool(self._active),
                            "unload_after": True,
                            "timeout": 20,
                        },
                        legacy_prompt,
                        lambda _: None,
                    )
                )
            except (ModelError, OSError, ValueError):
                result = None
            if (
                isinstance(result, dict)
                and set(result) == set(fields)
                and all(isinstance(value, str) and 0 < len(value.strip()) <= 650 for value in result.values())
            ):
                return {field: result[field].strip() for field in fields}
        return {}

    def _analyze_gguf(self, prompt: str, schema: dict) -> dict | None:
        try:
            backend = self._ensure_analysis_server()
            reply = backend._request(
                "/v1/chat/completions",
                {
                    "model": QWEN_GGUF,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.1,
                    "max_tokens": 960,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "dialogue_analysis",
                            "strict": True,
                            "schema": schema,
                        },
                    },
                },
                timeout=60,
            )
            self._schedule_analysis_idle_stop()
            return json.loads(reply["choices"][0]["message"]["content"])
        except (OSError, ValueError, LocalModelError, KeyError, IndexError, TypeError) as exc:
            self._trace("analysis_error", {"model": QWEN_GGUF, "error": str(exc)})
            self._stop_analysis_server()
            return None

    def _request(self, route: str, body: dict | None = None, timeout: float = 3) -> dict:
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self._port}{route}",
            data=data,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"},
        )
        with self._opener.open(req, timeout=timeout) as reply:
            return json.load(reply)

    def _free_gpu_mib(self) -> int:
        try:
            run = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=3,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=environment(self.root),
            )
            return int(run.stdout.splitlines()[0])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return 0

    def _gpu_layers(self, model_id: str) -> int:
        if model_id == QWEN_GGUF and self._forced_gpu_layers is not None:
            return max(0, int(self._forced_gpu_layers))
        free_mib = self._free_gpu_mib()
        if model_id == QWEN_GGUF:
            snap = (
                self._last_telemetry
                if self._last_telemetry is not None
                else GpuTelemetrySnapshot(
                    vram_free_mib=free_mib,
                    active_translation_model=self._active,
                    telemetry_live=False,
                )
            )
            return self.vram_scheduler.decide_qwen_layers(self._resource_mode, snap).gpu_layers
        if not self._auto_resource and self._resource_mode == "performance":
            return 99 if model_id in (HY_MT3, HY_MT2) else 29
        # RTX 4060 8GB measured headroom: Hy-MT3 uses ~1707 MiB (ngl=99), Sakura uses ~3636 MiB (ngl=24) / ~4252 MiB (ngl=29).
        reserve = 1400 if self._resource_mode == "performance" else 2000
        budget = free_mib - reserve
        if model_id in (HY_MT3, HY_MT2):
            if budget >= 1800:
                return 99
            return max(0, min(32, budget // 64))
        # Sakura 7B IQ4_XS (28 blocks): balanced caps at 24 layers (~3.6 GiB, ~312 ms), performance up to 29 (~4.25 GiB, ~190 ms).
        cap = 29 if self._resource_mode in ("performance", "quality") else 24
        if budget >= 4400 and cap >= 29:
            return 29
        if budget >= 3700:
            return min(cap, 24)
        if budget >= 2900:
            return min(cap, 18)
        if budget >= 2150:
            return min(cap, 12)
        return max(0, min(cap, budget // 165))

    def _stop(self) -> None:
        self._active = ""
        self._loading = ""
        if self._process and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=4)
        self._process = None

    def close(self) -> None:
        self.analysis_coordinator.close()
        with self._lock:
            self._stop()
        with self._analysis_lock:
            self._stop_analysis_server()

    def _shutdown(self) -> None:
        self.close()
        with self._analysis_lock:
            if self._ollama_process and self._ollama_process.poll() is None:
                self._ollama_process.terminate()
                try:
                    self._ollama_process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    self._ollama_process.kill()
            self._ollama_process = None

    def _register_cleanup(self) -> None:
        if not self._cleanup_registered:
            atexit.register(self._shutdown)
            self._cleanup_registered = True

    def _load(self, model_id: str) -> None:
        if self._active == model_id and self._process and self._process.poll() is None:
            return
        self._stop()
        self._loading = model_id
        t0 = time.monotonic()
        try:
            chosen_port = self._port
            try:
                with socket.socket() as port_check:
                    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                        port_check.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    port_check.bind(("127.0.0.1", chosen_port))
            except OSError:
                with socket.socket() as ephem:
                    ephem.bind(("127.0.0.1", 0))
                    chosen_port = int(ephem.getsockname()[1])
                self._port = chosen_port
            weight = model_path(self.root, model_id)
            spec = MODEL_FILES[model_id]
            if model_id not in self._verified_cache or not self._verified_cache[model_id].get("verified"):
                info = verify_weight(weight, spec.accepted_hashes)
                self._verified_cache[model_id] = {**info, "verified": True, "source": "load"}
            self._layers = self._gpu_layers(model_id)
            runtime = runtime_path(self.root)
            log = self.root / "logs" / ("llama-analysis.log" if model_id == QWEN_GGUF else "llama-translation.log")
            log.parent.mkdir(parents=True, exist_ok=True)
            if log.is_file() and log.stat().st_size >= 2 * 1024 * 1024:
                backup = log.with_suffix(".log.1")
                if backup.exists():
                    backup.unlink()
                log.replace(backup)
            cmd = [
                str(runtime),
                "--host",
                "127.0.0.1",
                "--port",
                str(self._port),
                "--api-key",
                self._key,
                "--model",
                str(weight),
                "--alias",
                model_id,
                "--ctx-size",
                "4096",
                "--parallel",
                "1",
                "--n-gpu-layers",
                str(self._layers),
                "--jinja",
            ]
            if self._layers == 0:
                cmd.extend(["--threads", str(min(10, max(4, (os.cpu_count() or 8) // 2)))])
            with log.open("ab") as output:
                self._process = subprocess.Popen(
                    cmd,
                    cwd=runtime.parent,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    env=environment(self.root),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            self._register_cleanup()
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and self._process.poll() is None:
                try:
                    self._request("/health", timeout=1)
                    models = self._request("/v1/models", timeout=1)
                    if any(model.get("id") == model_id for model in models.get("data", [])):
                        self._active = model_id
                        self._loading = ""
                        self._failures.pop(model_id, None)
                        self._trace(
                            "model_loaded",
                            {
                                "model": model_id,
                                "gpu_layers": self._layers,
                                "load_ms": round((time.monotonic() - t0) * 1000),
                                "port": self._port,
                            },
                        )
                        return
                except (OSError, ValueError):
                    pass
                time.sleep(0.2)
            self._stop()
            raise LocalModelError(f"模型 {spec.name} 启动失败或超时，请检查 {log.name}")
        finally:
            self._loading = ""

    def infer(
        self,
        model_id: str,
        ctx: TranslationContext,
        *,
        context_mode: str | None = None,
        use_glossary: bool = True,
    ) -> tuple[str, dict]:
        if model_id == HY_MT2 and not self.available(HY_MT2) and self.available(HY_MT3):
            model_id = HY_MT3
        if not self.available(model_id):
            raise LocalModelError(f"{MODEL_FILES[model_id].name} 的权重或 CUDA 运行时尚未安装")
        with self._lock:
            failed_at, error = self._failures.get(model_id, (0, ""))
            if error and time.monotonic() - failed_at < 30:
                raise LocalModelError(error)
            for attempt in range(2):
                try:
                    self._load(model_id)
                    started = time.monotonic()
                    req_body, decision, sent_history = prepare_model_request(
                        model_id, ctx, context_mode=context_mode, use_glossary=use_glossary
                    )
                    reply = self._request("/v1/chat/completions", req_body, timeout=25)
                    translation = reply["choices"][0]["message"]["content"].strip()
                    if model_id == SAKURA and sent_history:
                        lines = translation.splitlines()
                        count = len(ctx.effective_source_text().splitlines())
                        expected = count + sum(len(line[:400].splitlines()) for line in sent_history)
                        if len(lines) != expected:
                            # Graceful single-line fallback instead of crashing & reloading llama-server
                            self._trace(
                                "sakura_line_mismatch_fallback",
                                {"expected": expected, "actual": len(lines), "history_lines": len(sent_history)},
                            )
                            single_req, _, _ = prepare_model_request(
                                model_id, ctx, context_mode="single", use_glossary=use_glossary
                            )
                            reply = self._request("/v1/chat/completions", single_req, timeout=25)
                            translation = reply["choices"][0]["message"]["content"].strip()
                            sent_history = []
                        else:
                            translation = "\n".join(lines[-count:])
                    if not translation:
                        raise LocalModelError("模型没有返回译文")
                    latency_ms = round((time.monotonic() - started) * 1000)
                    usage = reply.get("usage", {})
                    self._failures.pop(model_id, None)
                    self._record_metric(model_id, latency_ms, True, int(usage.get("completion_tokens") or 0))
                    self._trace(
                        "infer_ok",
                        {
                            "model": model_id,
                            "latency_ms": latency_ms,
                            "gpu_layers": self._layers,
                            "tokens": usage.get("completion_tokens", 0),
                            "dialogue_id": ctx.dialogue_id,
                            "dialogue_revision": ctx.dialogue_revision,
                            "context_mode": context_mode or DEFAULT_CONTEXT_MODE,
                            "context_category": decision.category
                            if decision
                            else (context_mode or DEFAULT_CONTEXT_MODE),
                            "history_lines": len(sent_history),
                            "pronoun_guard": bool(decision.pronoun_guard) if decision else False,
                        },
                    )
                    return translation, {
                        "model": model_id,
                        "model_name": MODEL_FILES[model_id].name,
                        "quantization": MODEL_FILES[model_id].quantization,
                        "latency_ms": latency_ms,
                        "gpu_layers": self._layers,
                        "usage": usage,
                        "context_decision": decision.to_dict() if decision else None,
                        "history_lines": len(sent_history),
                    }
                except (OSError, ValueError, KeyError, IndexError, TypeError, LocalModelError) as exc:
                    crashed = self._process is not None and self._process.poll() is not None
                    self._stop()
                    if attempt == 0 and crashed:
                        self._trace("crash_recovery_retry", {"model": model_id, "error": str(exc)})
                        continue
                    self._record_metric(model_id, 0, False)
                    self._failures[model_id] = (time.monotonic(), str(exc))
                    self._trace("infer_error", {"model": model_id, "error": str(exc)})
                    raise LocalModelError(str(exc)) from exc
        raise LocalModelError("推理重试失败")
