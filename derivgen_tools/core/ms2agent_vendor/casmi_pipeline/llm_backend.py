# -*- coding: utf-8 -*-
"""统一 LLM 后端适配层。

设计目标：
    同一份 MS2Agent 流水线，既能跑在本地小模型（transformers CPU/GPU 直接加载），
    也能跑在任意 OpenAI 兼容的云 API（阿里云百炼 DashScope 等）。

    通过 "provider:model" 形式的模型串决定路由，例如：
        local:./models/ms2rep_0.8b_grpo      -> 本地 transformers 推理
        dashscope:qwen3.5-flash              -> 阿里云百炼
        openai:gpt-5.4-mini                  -> 官方 OpenAI
        裸名字（如 Qwen3.5-0.8B-GRPO）      -> 走 legacy 逻辑（兼容原仓库行为）

对外只暴露一个函数 `chat_completion(...)`，返回 OpenAI 风格的 dict：
    {"choices": [{"message": {"content": "..."}}], ...}
这样原仓库里所有 `extract_message_content()` 的调用都不用改。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

# ---------------------------------------------------------------------------
# 供应商预设：base_url / 默认环境变量名
# ---------------------------------------------------------------------------
PROVIDERS: Dict[str, Dict[str, Any]] = {
    "dashscope": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "env": ["DASHSCOPE_API_KEY", "ALIYUN_API_KEY", "BAILIAN_API_KEY"],
        "label": "阿里云百炼",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "env": ["OPENAI_API_KEY"],
        "label": "OpenAI",
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "env": ["DEEPSEEK_API_KEY"],
        "label": "DeepSeek",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "env": ["OPENROUTER_API_KEY"],
        "label": "OpenRouter",
    },
    "siliconflow": {
        "base_url": "https://api.siliconflow.cn/v1",
        "env": ["SILICONFLOW_API_KEY"],
        "label": "硅基流动",
    },
    "custom": {
        "base_url": "",
        "env": ["MS2AGENT_API_KEY", "DASHSCOPE_API_KEY"],
        "label": "自定义 OpenAI 兼容端点",
    },
    # 阿里云百炼「专属实例」(maas.aliyuncs.com)：独立网关，URL 每个实例不同，
    # 必须通过 MS2AGENT_BASE_URL 或 --api-url 指定。鉴权仍用百炼 Key。
    "maas": {
        "base_url": "",
        "env": ["DASHSCOPE_API_KEY", "MS2AGENT_API_KEY", "ALIYUN_API_KEY"],
        "label": "阿里云百炼专属实例",
    },
}


def parse_model_spec(model: str) -> tuple[str, str]:
    """把 "provider:model" 拆成 (provider, model_name)。

    没有冒号时返回 ("legacy", model)，交给调用方按老逻辑处理。
    注意本地路径含冒号（Windows C:\\...）的情况，这里用 `local:` 前缀规避。
    """
    if ":" in model and not (len(model) > 1 and model[1] == ":"):
        provider, _, name = model.partition(":")
        if provider in PROVIDERS or provider == "local":
            return provider, name
    return "legacy", model


def win_user_env(name: str) -> str:
    """★ Windows 专用兜底：从注册表读「用户级」环境变量。

    在「系统属性 → 环境变量」里设的 User 级变量，只对新启动的进程生效。
    已经跑着的终端 / IDE / Git Bash 会话拿不到（实测进程级为空、User 级有值），
    结果每次都要手动 export，很别扭。这里直接查注册表补齐，只读不写。
    非 Windows 或读不到时返回空串，不影响原有行为。
    """
    if os.name != "nt":
        return ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v, _ = winreg.QueryValueEx(k, name)
            return str(v) if v else ""
    except Exception:
        return ""


def env_or_user(name: str) -> str:
    """进程环境变量优先，缺失时回落到 Windows 用户级注册表。"""
    return os.environ.get(name) or win_user_env(name)


def resolve_api_key(provider: str, explicit: Optional[str] = None) -> str:
    """按 显式传入 -> 进程环境变量 -> Windows 用户级环境变量 的顺序找 key。"""
    if explicit:
        return explicit
    for name in PROVIDERS.get(provider, {}).get("env", []):
        value = env_or_user(name)
        if value:
            return value
    return ""


# ---------------------------------------------------------------------------
# 本地 transformers 后端（单例，避免重复加载权重）
# ---------------------------------------------------------------------------
class LocalHFBackend:
    """用 transformers 直接在本地跑小模型。

    适用场景：0.8B 级别的模型（CPU 上 BF16/FP32 约 2-3 GB 内存，秒级~十几秒/条）。
    不依赖 vLLM —— vLLM 只发 Linux wheel，Windows 装不上。
    """

    _instances: Dict[str, "LocalHFBackend"] = {}
    _lock = threading.Lock()

    def __init__(self, model_path: str, device: Optional[str] = None):
        self.model_path = model_path
        self.device = device or ("cuda" if self._cuda_ok() else "cpu")
        self._model = None
        self._tokenizer = None
        self._loaded = threading.Lock()

    @staticmethod
    def _cuda_ok() -> bool:
        try:
            import torch

            return torch.cuda.is_available()
        except Exception:
            return False

    @classmethod
    def get(cls, model_path: str, device: Optional[str] = None) -> "LocalHFBackend":
        key = f"{model_path}@{device or 'auto'}"
        with cls._lock:
            if key not in cls._instances:
                cls._instances[key] = cls(model_path, device)
            return cls._instances[key]

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._loaded:
            if self._model is not None:
                return
            import torch
            from transformers import AutoModelForImageTextToText, AutoTokenizer

            path = str(self.model_path)
            if not Path(path).exists():
                raise FileNotFoundError(
                    f"本地模型目录不存在: {path}\n"
                    f"请先下载权重（见 DEPLOY_LOCAL.md 的下载段）。"
                )

            dtype = torch.bfloat16 if self.device == "cuda" else torch.float32

            # 说明：MS2 Rep-0.8B 是 qwen3_5 多模态架构。transformers 5.x 内置的
            # qwen3_5 模块只有 tokenizer 没有 image_processor，因此这里刻意不走
            # AutoProcessor；纯文本推理用 tokenizer 即可，结构图那条分支降级为
            # 「只喂 SMILES + 确定性结构特征」，对检索签名的质量影响很小
            # （提示词里 SMILES 与结构特征才是主体）。
            self._tokenizer = AutoTokenizer.from_pretrained(path, trust_remote_code=True)
            self._model = AutoModelForImageTextToText.from_pretrained(
                path,
                dtype=dtype,
                trust_remote_code=True,
                low_cpu_mem_usage=True,
            ).to(self.device)
            self._model.eval()

    def chat(
        self,
        messages: Sequence[Dict[str, Any]],
        temperature: float = 0.1,
        max_new_tokens: int = 2048,
    ) -> Dict[str, Any]:
        self._ensure_loaded()
        import torch

        tokenizer = self._tokenizer
        model = self._model

        # 图像 part 在本地纯文本模式下会被丢弃（见 _ensure_loaded 的说明）
        text_messages = _to_text_only_messages(messages)

        inputs = tokenizer.apply_chat_template(
            text_messages,
            add_generation_prompt=True,
            tokenize=True,
            return_dict=True,
            return_tensors="pt",
            # 关键：这个模型的 chat template 默认开启 thinking，会在 JSON 前塞
            # 一段推理过程，导致 extract_json_object 解析出错。原仓库 vLLM 部署
            # 也是显式 enable_thinking=False 的，这里保持一致。
            enable_thinking=False,
        ).to(self.device)

        gen_kwargs: Dict[str, Any] = {
            "max_new_tokens": max_new_tokens,
            "do_sample": temperature > 0,
            # 0.8B 容易把 JSON 数组/键名复读，加一点惩罚即可，不必调太狠
            "repetition_penalty": 1.05,
        }
        if temperature > 0:
            gen_kwargs["temperature"] = max(float(temperature), 1e-5)

        with torch.no_grad():
            output = model.generate(**inputs, **gen_kwargs)

        input_len = inputs["input_ids"].shape[1]
        generated = output[:, input_len:]
        content = tokenizer.batch_decode(generated, skip_special_tokens=True)[0]

        return {
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "model": self.model_path,
            "backend": "local",
        }


def _to_text_only_messages(messages: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把 OpenAI 风格 messages 压平成纯文本，丢掉 image part。"""
    out: List[Dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            out.append({"role": msg["role"], "content": content})
            continue
        if not isinstance(content, list):
            out.append({"role": msg["role"], "content": str(content)})
            continue

        texts: List[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(item.get("text", ""))
            elif isinstance(item, str):
                texts.append(item)
        out.append({"role": msg["role"], "content": "\n".join(texts)})
    return out


# ---------------------------------------------------------------------------
# 远端 OpenAI 兼容后端
# ---------------------------------------------------------------------------
def _remote_chat(
    provider: str,
    model: str,
    messages: Sequence[Dict[str, Any]],
    api_key: str,
    temperature: float,
    timeout: int,
    max_retries: int,
    extra_body: Optional[Dict[str, Any]] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    from openai import OpenAI

    if not api_key:
        env_hint = " / ".join(PROVIDERS.get(provider, {}).get("env", []))
        raise RuntimeError(
            f"缺少 {PROVIDERS.get(provider, {}).get('label', provider)} 的 API Key。\n"
            f"请设置环境变量：{env_hint}\n"
            f'（PowerShell: $env:{PROVIDERS.get(provider, {}).get("env", ["API_KEY"])[0]}="sk-..."）'
        )

    client = OpenAI(
        api_key=api_key,
        base_url=base_url or PROVIDERS[provider]["base_url"],
        timeout=timeout,
        max_retries=max_retries,
    )

    kwargs: Dict[str, Any] = {
        "model": model,
        "messages": list(messages),
        "temperature": temperature,
    }
    # ★ 默认关闭 thinking（与本地 0.8B 分支的 enable_thinking=False 保持一致）。
    #   实测 qwen3.5-plus 做「文本化」这类结构化抽取任务时，开 thinking 会把
    #   94% 的输出 token 花在不可见的推理上：质谱签名输出 590 字符 / completion
    #   4539 tok（reasoning 4269），耗时 83s；关掉后 completion 248 tok、5.9s。
    #   签名质量不降反升（scaffold 从全 aryl 变成 5 种可区分标签）。
    #   需要深度推理的环节（如重排）可显式传 extra_body={"enable_thinking": True} 覆盖。
    merged: Dict[str, Any] = {"enable_thinking": False}
    if extra_body:
        merged.update(extra_body)
    kwargs["extra_body"] = merged

    completion = client.chat.completions.create(**kwargs)
    return json.loads(completion.model_dump_json())


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------
def chat_completion(
    model: str,
    messages: Sequence[Dict[str, Any]],
    api_key: str = "",
    api_url: str = "",
    temperature: float = 0.1,
    timeout: int = 180,
    max_retries: int = 5,
    extra_body: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """统一入口。返回 OpenAI 风格 dict。

    路由规则：
        local:<path>        -> 本地 transformers
        dashscope:<name>    -> 阿里云百炼
        openai/deepseek/... -> 对应官方端点
        custom:<name>       -> api_url 指定的自定义端点
        其他裸名字          -> 按 api_url 前缀走 legacy 分支（保持原仓库兼容）
    """
    provider, name = parse_model_spec(model)

    if provider == "local":
        backend = LocalHFBackend.get(name)
        return backend.chat(messages, temperature=temperature)

    if provider in PROVIDERS and provider not in ("custom", "maas"):
        key = resolve_api_key(provider, api_key)
        return _remote_chat(
            provider=provider,
            model=name,
            messages=messages,
            api_key=key,
            temperature=temperature,
            timeout=timeout,
            max_retries=max_retries,
            extra_body=extra_body,
        )

    if provider in ("custom", "maas"):
        key = resolve_api_key(provider, api_key)
        base = api_url or env_or_user("MS2AGENT_BASE_URL") or PROVIDERS[provider]["base_url"]
        if not base:
            raise ValueError(
                f"{provider}: 需要指定端点 URL。请设置环境变量 MS2AGENT_BASE_URL，"
                f"或调用时传 api_url=。阿里云专属实例形如 "
                f"https://llm-xxxx.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
            )
        return _remote_chat(
            provider=provider,
            model=name,
            messages=messages,
            api_key=key,
            temperature=temperature,
            timeout=timeout,
            max_retries=max_retries,
            extra_body=extra_body,
            base_url=base,
        )

    # ---- legacy：完全保持原仓库行为 ----
    return _legacy_chat(
        api_url=api_url,
        model=model,
        messages=messages,
        api_key=api_key,
        temperature=temperature,
        timeout=timeout,
        max_retries=max_retries,
    )


def _legacy_chat(
    api_url: str,
    model: str,
    messages: Sequence[Dict[str, Any]],
    api_key: str,
    temperature: float,
    timeout: int,
    max_retries: int,
) -> Dict[str, Any]:
    """原 `call_chat_completion` 的行为，抽出来复用。"""
    import time

    import requests

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    backoff = 1.0
    for attempt in range(1, max_retries + 1):
        try:
            if "aliyuncs" in api_url:
                from openai import OpenAI

                client = OpenAI(api_key=api_key, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
                completion = client.chat.completions.create(
                    model=model,
                    messages=list(messages),
                    extra_body={"enable_thinking": False},
                    stream=False,
                )
                return json.loads(completion.model_dump_json())

            if "localhost" in api_url or "127.0.0.1" in api_url:
                # 本地 vLLM / Ollama 的 OpenAI 兼容端点
                from openai import OpenAI

                client = OpenAI(base_url=api_url.rstrip("/") + "/v1", api_key=api_key or "not-needed")
                completion = client.chat.completions.create(
                    model=model,
                    messages=list(messages),
                    temperature=temperature,
                )
                return json.loads(completion.model_dump_json())

            payload: Dict[str, Any] = {
                "model": model,
                "temperature": temperature,
                "messages": list(messages),
            }
            if "openrouter" in api_url:
                payload = {"model": model, "messages": list(messages), "reasoning": {"enabled": True}}
            elif "deepseek" in api_url:
                payload = {"model": model, "messages": list(messages), "thinking": {"type": "enabled"}}

            response = requests.post(api_url, headers=headers, json=payload, timeout=timeout)
            if response.status_code >= 500 or response.status_code == 429:
                raise requests.HTTPError(
                    f"Transient HTTP error {response.status_code}: {response.text[:500]}",
                    response=response,
                )
            response.raise_for_status()
            return response.json()

        except Exception as exc:  # noqa: BLE001
            if attempt == max_retries:
                raise RuntimeError(f"Chat completion failed after {max_retries} attempts: {exc}") from exc
            time.sleep(backoff)
            backoff *= 2

    raise RuntimeError("Unreachable retry logic")