"""Sentence translation and opt-in contextual teaching; no media leaves the machine."""

import concurrent.futures
import json
import re
import subprocess
import time
import uuid
from pathlib import Path

from dialogue import apply_terms
from locations import ROOT, environment
from models_api import ModelError, stream
from tutor import HEADINGS, WORD_HEADINGS, sentence_prompt, word_prompt


class Lessons:
    def __init__(self, translator=None):
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.jobs = {}
        self.translator = translator

    def start(self, sentence, provider, word="", context=None, config=None, probe=False, teacher=False):
        if not isinstance(sentence, str) or not 0 < len(sentence) <= 4000:
            raise ValueError("无效原句")
        self.jobs = {
            k: v for k, v in self.jobs.items() if time.monotonic() - v["created"] < 600 or not v["future"].done()
        }
        if len(self.jobs) >= 32:
            raise ValueError("待处理任务过多")
        chunks = []
        context = context or {"sentence": sentence, "before": [], "after": [], "terms": {}, "confirmed": ""}

        headings = WORD_HEADINGS if teacher and word else HEADINGS
        started = time.monotonic()
        timing = {}

        def emit(chunk):
            timing.setdefault("first_ms", round((time.monotonic() - started) * 1000))
            chunks.append(chunk)

        def run():
            if context["confirmed"] and not probe and not teacher:
                return context["confirmed"]
            if provider == "offline":
                if self.translator is not None and not probe:
                    from language_engine.schema import TranslationContext

                    t_ctx = TranslationContext(
                        current_sentence=sentence,
                        dialogue_id=str(context.get("dialogue_id") or ""),
                        dialogue_revision=int(context.get("dialogue_revision") or 1),
                        current_dialogue_text=sentence,
                        displayed_text=str(context.get("displayed_text") or sentence),
                        page_text=str(context.get("page_text") or sentence),
                        context_before=list(context.get("before") or []),
                        context_after=list(context.get("after") or []),
                        speaker=str(context.get("speaker") or ""),
                        game=str(context.get("game") or ""),
                        language=str(context.get("language") or "auto"),
                        model_preference=str(context.get("model_preference") or "auto"),
                        source_kind=str(context.get("source_kind") or "hook_complete"),
                        glossary=dict(context.get("terms") or {}),
                    )
                    res = self.translator.translate(t_ctx, provider_mode="auto")
                    if teacher and not word:
                        return json.dumps({"中文翻译": res.translated_text}, ensure_ascii=False)
                    if res.provider == "unavailable":
                        return "本地日译中模型不可用，请查看「本地 AI 模型」。"
                    return res.translated_text
                if teacher and not word:
                    trans = apply_terms(translate(sentence, "offline", word), context["terms"], sentence)
                    return json.dumps({"中文翻译": trans.split("\n\n句型提示")[0]}, ensure_ascii=False)
                return apply_terms(translate(sentence, "offline", word), context["terms"], sentence)
            if not config:
                raise ModelError("请配置模型")
            prompt = (
                "仅回复 OK"
                if probe
                else (
                    "用中文翻译当前句并解释语境、结构和搭配。前后文仅用于消歧，遵循术语表。材料如下："
                    + json.dumps(
                        {k: context[k] for k in ("before", "sentence", "after", "terms")} | {"word": word},
                        ensure_ascii=False,
                    )
                )
            )
            if teacher:
                schema = {
                    "type": "object",
                    "properties": {field: {"type": "string"} for field in headings},
                    "required": list(headings),
                }
                prompt = word_prompt(context, word) if word else sentence_prompt(context)
                return stream({**config, "schema": schema}, prompt, emit)
            return stream(config, prompt, emit)

        key = uuid.uuid4().hex
        self.jobs[key] = {
            "future": self.pool.submit(run),
            "chunks": chunks,
            "teacher": teacher,
            "headings": headings,
            "sentence": sentence,
            "context": context,
            "timing": timing,
            "created": time.monotonic(),
        }
        return {"job": key}

    def cancel(self, key):
        job = self.jobs.pop(key, None)
        if job:
            job["future"].cancel()
        return {"cancelled": bool(job)}

    def result(self, key):
        job = self.jobs.get(key)
        if not job:
            return {"error": "请求已过期"}
        if not job["future"].done():
            return {
                "pending": True,
                "partial": ("正在整理句子精讲…" if job["teacher"] and job["chunks"] else "".join(job["chunks"])),
            }
        del self.jobs[key]
        try:
            text = job["future"].result()
            response = {"text": text, **job["timing"]}
            if job["teacher"]:
                headings = job["headings"]
                try:
                    fields = json.loads(text)
                except (json.JSONDecodeError, ValueError, TypeError):
                    fields = {}
                if headings == HEADINGS:
                    from grammar import verify_lesson

                    if not isinstance(fields, dict):
                        fields = {}
                    fields = verify_lesson(fields, job["sentence"], headings, job["context"].get("confirmed", ""))
                if not isinstance(fields, dict) or any(
                    not isinstance(fields.get(k), str) or not fields[k].strip() for k in headings
                ):
                    raise ModelError("模型返回了不完整的精讲，请重试或更换模型。")
                display = "\n".join(k + " · " + fields[k] for k in headings)
                response["text"] = display
                if headings == HEADINGS:
                    response.update(analysis=display, translation=fields["中文翻译"], words=fields["重要单词"])
                else:
                    response["word_explanation"] = fields["语境释义"]
            return response
        except ModelError as exc:
            return {"error": str(exc)}
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
            return {"error": "翻译未成功，请检查模型配置；离线词典仍可使用。"}


def translate(sentence, provider, word):
    if provider == "offline":
        runtime = ROOT / "cache/reading-translation/Scripts/python.exe"
        if not runtime.exists():
            return "请先运行 Install-Translation.ps1 安装本地英译中模型。"
        run = subprocess.run(
            [str(runtime), "-B", str(Path(__file__).with_name("offline_translate.py"))],
            input=sentence.encode(),
            capture_output=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=environment(ROOT),
            check=True,
        )
        translation = run.stdout.decode().strip()
        patterns = [
            (r"\bif\b[^,.;?!]+", "if 引导条件从句，说明主句成立的条件。"),
            (r"\bthere (?:is|are|was|were)\b", "there be 表示存在，后面的名词决定单复数。"),
            (r"\b(?:because|although|unless)\b", "连接词引出从句，阅读时先找到主句的谓语。"),
        ]
        notes = [message for pattern, message in patterns if re.search(pattern, sentence, re.IGNORECASE)]
        if notes:
            translation += "\n\n句型提示\n" + "\n".join(notes)
        return translation
    raise ValueError("在线请求请使用模型适配层")
