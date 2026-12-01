from __future__ import annotations

import json
import re
from urllib.request import Request, urlopen


def _response_text(payload):
    if payload.get("output_text"):
        return str(payload["output_text"]).strip()
    chunks = []
    for item in payload.get("output", []) or []:
        for content in item.get("content", []) or []:
            text = content.get("text")
            if text:
                chunks.append(text)
    return "\n".join(chunks).strip()


def _json_rows(text):
    cleaned = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("پاسخ هوش مصنوعی شامل فهرست معتبر خبر نبود.")
    data = json.loads(cleaned[start:end + 1])
    if not isinstance(data, list):
        raise ValueError("ساختار پاسخ هوش مصنوعی معتبر نیست.")
    rows = []
    for item in data[:5]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:180]
        summary = str(item.get("summary") or "").strip()[:900]
        source_name = str(item.get("source_name") or "").strip()[:120]
        source_url = str(item.get("source_url") or "").strip()
        if source_url and not source_url.startswith(("https://", "http://")):
            source_url = ""
        if title and summary:
            rows.append({
                "title": title,
                "summary": summary,
                "source_name": source_name,
                "source_url": source_url,
            })
    if not rows:
        raise ValueError("خبر قابل استفاده‌ای از پاسخ هوش مصنوعی استخراج نشد.")
    return rows


def discover_news_with_ai(setting, topic, count=3):
    """Search the web through OpenAI Responses and return reviewable news drafts."""
    if not setting or not setting.is_enabled or not setting.api_key:
        raise ValueError("ابتدا سرویس هوش مصنوعی و API Key را در تنظیمات سوپرادمین فعال کنید.")
    if (setting.provider or "openai").strip().lower() != "openai":
        raise ValueError("جست‌وجوی منبع‌دار اخبار فعلاً با ارائه‌دهنده OpenAI قابل استفاده است.")
    count = max(1, min(int(count or 3), 5))
    prompt = (
        "برای داشبورد تعمیرگاه‌های موبایل ایران، تازه‌ترین خبرهای معتبر مرتبط با موضوع زیر را در وب جست‌وجو کن. "
        "فقط خبرهایی را برگردان که لینک مستقیم و منبع قابل بررسی دارند. متن فارسی، خنثی، کوتاه و بدون تبلیغ باشد. "
        f"تعداد: {count}. موضوع: {topic.strip()}\n"
        "خروجی فقط یک آرایه JSON با کلیدهای title، summary، source_name و source_url باشد."
    )
    payload = {
        "model": setting.model or "gpt-4.1-mini",
        "input": prompt,
        "tools": [{"type": "web_search_preview"}],
        "max_output_tokens": max(500, int(setting.max_output_tokens or 900)),
    }
    request = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {setting.api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urlopen(request, timeout=max(15, int(setting.timeout_seconds or 30))) as response:
        result = json.loads(response.read().decode("utf-8"))
    return _json_rows(_response_text(result))[:count]
