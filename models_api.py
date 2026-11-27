"""OpenAI SSE, Gemini SSE and Ollama NDJSON over a common incremental interface."""

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULTS = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash", "GEMINI_API_KEY"),
    "ollama": ("http://127.0.0.1:11434", "qwen2.5:7b", "EQ_OLLAMA_KEY"),
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ModelError(ValueError):
    pass


class Models:
    def __init__(self, db):
        self.db = db
        self.keys = {}
        db.execute("CREATE TABLE IF NOT EXISTS models(provider TEXT PRIMARY KEY,url TEXT,model TEXT,timeout INTEGER)")

    def config(self, provider):
        base, model, env = DEFAULTS[provider]
        base = os.environ.get("EQ_" + provider.upper() + "_URL", base)
        row = self.db.execute("SELECT url,model,timeout FROM models WHERE provider=?", (provider,)).fetchone()
        url, model, timeout = row or (base, os.environ.get("EQ_" + provider.upper() + "_MODEL", model), 25)
        key = self.keys.get((provider, url), os.environ.get(env, "") if url == base else "")
        return {"provider": provider, "url": url, "model": model, "timeout": timeout, "key": key}

    def public(self):
        return [{k: (bool(v) if k == "key" else v) for k, v in self.config(p).items()} for p in DEFAULTS]

    def save(self, d):
        p = d["provider"]
        if p not in DEFAULTS:
            raise ValueError("供应商无效")
        url = d["url"].strip().rstrip("/")
        parts = urlsplit(url)
        if (
            not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or not (
                parts.scheme == "https"
                or (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1"))
            )
        ):
            raise ValueError("请使用 HTTPS 或本机回环地址")
        model = d["model"].strip()
        timeout = int(d.get("timeout", 25))
        if not model or not 1 <= timeout <= 120:
            raise ValueError("模型或超时无效")
        if d.get("key"):
            self.keys[p, url] = d["key"]
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO models VALUES(?,?,?,?)", (p, url, model, timeout))


def stream(config, prompt, emit):
    p, url, model, key = (config[k] for k in ("provider", "url", "model", "key"))
    if p == "gemini" and not key:
        raise ModelError("缺少 Gemini API Key")
    if p == "openai" and not key and urlsplit(url).hostname == "api.openai.com":
        raise ModelError("缺少 OpenAI API Key")
    headers = {"Content-Type": "application/json"}
    if p == "gemini":
        url += "/models/" + quote(model, safe="") + ":streamGenerateContent?alt=sse"
        headers["x-goog-api-key"] = key
        body = {"contents": [{"parts": [{"text": prompt}]}]}
    else:
        url += "/api/chat" if p == "ollama" else "/chat/completions"
        if key:
            headers["Authorization"] = "Bearer " + key
        body = {"model": model, "stream": True, "messages": [{"role": "user", "content": prompt}]}
    if config.get("schema"):
        schema = config["schema"]
        if p == "ollama":
            body.update(format=schema, options={"temperature": 0})
            if config.get("cpu_only"):
                body["options"]["num_gpu"] = 0
            if config.get("unload_after"):
                body["keep_alive"] = 0
        elif p == "gemini":
            body["generationConfig"] = {"responseMimeType": "application/json", "responseSchema": schema}
        else:
            body["response_format"] = {"type": "json_object"}
    request = Request(url, data=json.dumps(body).encode(), headers=headers)
    for attempt in range(2):
        chunks = []
        try:
            with build_opener(NoRedirect()).open(request, timeout=config["timeout"]) as response:
                done = False
                for raw in response:
                    raw = raw.decode().strip()
                    if not raw:
                        continue
                    if p != "ollama":
                        if not raw.startswith("data:"):
                            continue
                        raw = raw[5:].strip()
                        if raw == "[DONE]":
                            done = True
                            break
                    data = json.loads(raw)
                    if "error" in data:
                        raise ModelError("服务返回错误，请检查模型名称和权限")
                    if p == "ollama":
                        delta = data.get("message", {}).get("content", "")
                        done = data.get("done", False)
                    elif p == "gemini":
                        item = (data.get("candidates") or [{}])[0]
                        delta = "".join(x.get("text", "") for x in item.get("content", {}).get("parts", []))
                        done = bool(item.get("finishReason"))
                    else:
                        item = (data.get("choices") or [{}])[0]
                        delta = (item.get("delta") or {}).get("content") or ""
                        done = bool(item.get("finish_reason")) or done
                    if delta:
                        chunks.append(delta)
                        emit(delta)
                if not done or not chunks:
                    raise ModelError("响应未完整结束，请重试")
                return "".join(chunks)
        except (HTTPError, URLError, TimeoutError, ConnectionError) as exc:
            code = getattr(exc, "code", None)
            if chunks or attempt or (code is not None and code not in (408, 429, 500, 502, 503, 504)):
                message = f"HTTP {code}" if code else "连接失败或超时"
                raise ModelError(message + "，请检查服务地址、凭据和模型") from None
            time.sleep(0.35)
    raise ModelError("请求失败")
