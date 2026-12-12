import base64
import hashlib
import json
import mimetypes
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import os
import requests
from casmi_pipeline.llm_backend import chat_completion
from casmi_pipeline.io_utils import write_json_atomic


def strip_code_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def parse_first_json_object(text: str) -> Dict[str, Any]:
    decoder = json.JSONDecoder()
    for idx, char in enumerate(text):
        if char != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[idx:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise json.JSONDecodeError("No JSON object found", text, 0)


def extract_json_object(text: str) -> Dict[str, Any]:
    cleaned = strip_code_fences(text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return parse_first_json_object(cleaned)


def extract_message_content(response_json: Dict[str, Any]) -> str:
    choices = response_json.get("choices", [])
    if not choices:
        raise ValueError(f"No choices found in response: {response_json}")
    message = choices[0].get("message", {})
    content = message.get("content", "")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts).strip()
    return str(content).strip()


def image_file_to_data_uri(image_path: Path) -> str:
    mime_type, _ = mimetypes.guess_type(str(image_path))
    mime_type = mime_type or "image/png"
    data = image_path.read_bytes()
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def build_llm_messages(
    system_prompt: str,
    user_prompt: str,
    image_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    if image_path is None:
        messages.append({"role": "user", "content": user_prompt})
    else:
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": image_file_to_data_uri(image_path)}},
                ],
            }
        )
    return messages


def make_cache_key(model: str, messages: Sequence[Dict[str, Any]]) -> str:
    serializable = json.dumps(messages, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256((model + "\n" + serializable).encode("utf-8")).hexdigest()


def call_chat_completion(
    session: requests.Session,
    api_url: str,
    api_key: str,
    model: str,
    messages: Sequence[Dict[str, Any]],
    temperature: float,
    timeout: int,
    max_retries: int,
) -> Dict[str, Any]:
    """统一交给 llm_backend 路由（本地小模型 / 阿里云 / OpenAI / legacy）。

    模型串用 "provider:model" 指定后端：
        local:./models/ms2rep_0.8b_grpo   -> 本地 transformers
        dashscope:qwen3.5-flash           -> 阿里云百炼
        裸名字                            -> 按 api_url 走原逻辑
    """
    return chat_completion(
        model=model,
        messages=messages,
        api_key=api_key,
        api_url=api_url,
        temperature=temperature,
        timeout=timeout,
        max_retries=max_retries,
    )


def cached_llm_json(
    session: requests.Session,
    cache_dir: Path,
    api_url: str,
    api_key: str,
    model: str,
    messages: Sequence[Dict[str, Any]],
    temperature: float,
    timeout: int,
    max_retries: int,
    force: bool,
) -> Tuple[Dict[str, Any], str]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_key = make_cache_key(model, messages)
    cache_path = cache_dir / f"{cache_key}.json"

    if cache_path.exists() and not force:
        with cache_path.open("r", encoding="utf-8") as f:
            cached = json.load(f)
        return cached["parsed_json"], cached["raw_content"]

    response_json = call_chat_completion(
        session=session,
        api_url=api_url,
        api_key=api_key,
        model=model,
        messages=messages,
        temperature=temperature,
        timeout=timeout,
        max_retries=max_retries,
    )
    raw_content = extract_message_content(response_json)
    parsed_json = extract_json_object(raw_content)

    write_json_atomic(
        cache_path,
        {
            "response_json": response_json,
            "raw_content": raw_content,
            "parsed_json": parsed_json,
        },
    )

    return parsed_json, raw_content
