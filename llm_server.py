# -*- coding: utf-8 -*-
"""轻量 OpenAI 兼容 LLM 服务 — 用镜像内置的 llama.cpp + GGUF 模型

复用 AutoDL「MINIMAX-H3提速500高画质」镜像里已经预置的本地 Qwen GGUF 模型
（无需重新下载），通过 llama_cpp 加载，暴露 OpenAI 兼容接口：
  GET  /v1/models           -> 模型列表
  POST /v1/chat/completions -> 兼容 OpenAI Chat Completions 接口

启动：/root/miniconda3/bin/python /root/llm_server.py --port 8001
"""
import argparse
import os
from contextlib import asynccontextmanager
import time
import uuid
import threading

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from llama_cpp import Llama

# 镜像预置的无审查 8B VL 模型（abliterated，非 thinking 型，软链接已就位，无需下载）
MODEL_PATH = os.environ.get("TSSL_REMOTE_GGUF") or "/root/ComfyUI/models/LLM/Qwen3-VL-8B-Instruct-abliterated-v2.0.Q4_K_M.gguf"
MODEL_NAME = os.environ.get("TSSL_LLM_MODEL") or "Qwen3-VL-8B-Instruct-abliterated"

@asynccontextmanager
async def lifespan(app):
    load_model()
    try:
        yield
    finally:
        _llm.close()


app = FastAPI(title="TSSL-LLM", version="0.3.0", lifespan=lifespan)

_llm = None
_lock = threading.Lock()


def load_model():
    global _llm
    print(f"[llm] loading {MODEL_PATH} ...", flush=True)
    _llm = Llama(
        model_path=MODEL_PATH,
        n_ctx=8192,           # 上下文长度（剧本较长，给足）
        n_gpu_layers=0,        # 视频生成占据显存。备用编剧只用 CPU。
        n_threads=8,
        verbose=False,
    )
    print("[llm] model loaded", flush=True)


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    model: str = MODEL_NAME
    messages: list[dict]
    temperature: float = 0.8
    max_tokens: int = 2048
    stream: bool = False


@app.get("/v1/models")
def list_models():
    return {"object": "list", "data": [{"id": MODEL_NAME, "object": "model"}]}


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL_NAME}


@app.post("/v1/chat/completions")
def chat_completions(req: ChatRequest):
    with _lock:
        return _complete(req)


def _complete(req):
    # llama_cpp 直接吃 OpenAI 格式的 messages
    result = _llm.create_chat_completion(
        messages=req.messages,
        temperature=req.temperature,
        max_tokens=req.max_tokens,
        top_p=0.9,
        repeat_penalty=1.05,
    )

    answer = result["choices"][0]["message"]["content"]
    usage = result.get("usage", {})

    resp = {
        "id": f"chatcmpl-{uuid.uuid4().hex[:16]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": req.model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": answer},
            "finish_reason": result["choices"][0].get("finish_reason", "stop"),
        }],
        "usage": {
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
        },
    }
    return JSONResponse(resp)


if __name__ == "__main__":
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)
