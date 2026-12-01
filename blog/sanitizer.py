from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit


_ALLOWED_TAGS = {
    "a", "b", "blockquote", "br", "code", "em", "figcaption", "figure",
    "h2", "h3", "h4", "hr", "i", "img", "li", "ol", "p", "pre", "strong",
    "table", "tbody", "td", "th", "thead", "tr", "u", "ul",
}
_VOID_TAGS = {"br", "hr", "img"}
_BLOCKED_CONTENT = {"script", "style", "iframe", "object", "embed", "svg", "math", "form"}


def _safe_url(value, *, image=False):
    value = (value or "").strip()
    if not value or value.startswith(("#", "/")):
        return value
    parsed = urlsplit(value)
    allowed = {"https"} if image else {"http", "https", "mailto"}
    return value if parsed.scheme.lower() in allowed else ""


class _RichTextSanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.stack = []
        self.blocked_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _BLOCKED_CONTENT:
            self.blocked_depth += 1
            return
        if self.blocked_depth or tag not in _ALLOWED_TAGS:
            return
        safe_attrs = []
        attrs = dict(attrs)
        if tag == "a":
            href = _safe_url(attrs.get("href"))
            if href:
                safe_attrs.append(("href", href))
            title = attrs.get("title", "")[:180]
            if title:
                safe_attrs.append(("title", title))
            if attrs.get("target") == "_blank":
                safe_attrs.extend((("target", "_blank"), ("rel", "noopener noreferrer")))
        elif tag == "img":
            src = _safe_url(attrs.get("src"), image=True)
            if not src:
                return
            safe_attrs.extend((("src", src), ("loading", "lazy"), ("decoding", "async")))
            for key in ("alt", "title"):
                value = attrs.get(key, "")[:240]
                if value:
                    safe_attrs.append((key, value))
        elif tag in {"td", "th"}:
            for key in ("colspan", "rowspan"):
                try:
                    value = int(attrs.get(key, ""))
                except (TypeError, ValueError):
                    continue
                if 1 <= value <= 12:
                    safe_attrs.append((key, str(value)))
        rendered = "".join(f' {key}="{escape(str(value), quote=True)}"' for key, value in safe_attrs)
        self.parts.append(f"<{tag}{rendered}>")
        if tag not in _VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _BLOCKED_CONTENT and self.blocked_depth:
            self.blocked_depth -= 1
            return
        if self.blocked_depth or tag not in self.stack:
            return
        while self.stack:
            current = self.stack.pop()
            self.parts.append(f"</{current}>")
            if current == tag:
                break

    def handle_data(self, data):
        if not self.blocked_depth:
            self.parts.append(escape(data))

    def handle_entityref(self, name):
        if not self.blocked_depth:
            self.parts.append(f"&amp;{escape(name)};")

    def handle_charref(self, name):
        if not self.blocked_depth:
            self.parts.append(f"&amp;#{escape(name)};")

    def finish(self):
        while self.stack:
            self.parts.append(f"</{self.stack.pop()}>")
        return "".join(self.parts)


def sanitize_rich_text(value):
    parser = _RichTextSanitizer()
    parser.feed(value or "")
    parser.close()
    return parser.finish()
