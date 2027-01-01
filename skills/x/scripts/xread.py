#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read public X posts, threads and long-form Articles via FxTwitter."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

API = "https://api.fxtwitter.com"
UA = "x-reader-skill/1.0 (+https://github.com/abayomi185/skills)"
TIMEOUT = 20
STATUS_RE = re.compile(r"/status/(\d{1,25})(?:/|$)")
ARTICLE_RE = re.compile(r"^/([^/]+)/article/(\d{1,25})/?$")
X_HOSTS = {
    "x.com",
    "twitter.com",
    "mobile.twitter.com",
    "m.twitter.com",
    "mobile.x.com",
    "fxtwitter.com",
    "vxtwitter.com",
    "fixupx.com",
    "fixvx.com",
    "twittpr.com",
}


# --------------------------------------------------------------------------- #
# Fetching


def fetch_json(url: str, retries: int = 2):
    """Return (json_or_None, error_string_or_None). Retries transient errors."""
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"}
    )
    last = "request failed"
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                body = resp.read()
            try:
                return json.loads(body), None
            except ValueError:
                return None, f"non-JSON response from {url}"
        except urllib.error.HTTPError as exc:
            body = exc.read()
            try:
                data = json.loads(body)
            except ValueError:
                data = None
            msg = (data or {}).get("message") or str(exc.reason)
            last = f"HTTP {exc.code}: {msg}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return data, last
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = f"network error: {exc}"
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return None, last
    return None, last


def check(data, err):
    """Return (data, None) on success, else (None, message)."""
    if isinstance(data, dict) and data.get("code", 200) == 200 and err is None:
        return data, None
    if err:
        return None, err
    if isinstance(data, dict):
        code = data.get("code")
        msg = data.get("message") or "request failed"
        return None, f"HTTP {code}: {msg}" if code else str(msg)
    return None, "request failed"


def get_json(url: str):
    return check(*fetch_json(url))


def parse_status_id(raw: str) -> str:
    """Extract a post id from a numeric id, X URL, or supported mirror URL."""
    raw = raw.strip()
    if raw.isdigit():
        return raw
    if not raw:
        raise ValueError("empty URL or post id")
    candidate = raw if "://" in raw else "https://" + raw
    parsed = urllib.parse.urlparse(candidate)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host == "t.co":
        try:
            req = urllib.request.Request(candidate, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return parse_status_id(resp.geturl())
        except Exception as exc:
            raise ValueError(f"could not resolve t.co link: {exc}") from exc
    if host not in X_HOSTS:
        raise ValueError(
            f"unsupported host {host!r}; pass an x.com/twitter.com post URL or numeric post id"
        )
    if parsed.path.startswith("/i/article/"):
        raise ValueError(
            "x.com/i/article/<id> uses an internal Article id that needs a signed-in "
            "session; pass the post link (x.com/<user>/status/<id>) or "
            "x.com/<user>/article/<id>"
        )
    match = STATUS_RE.search(parsed.path) or ARTICLE_RE.match(parsed.path)
    if not match:
        raise ValueError(
            "no post id in URL; pass a post link like https://x.com/<user>/status/<id> "
            "(for profiles use the browser steps in SKILL.md)"
        )
    return match.group(match.lastindex or 1)


def normalize_v1(tweet: dict) -> dict:
    tweet = dict(tweet)
    tweet.setdefault("type", "status")
    if "reposts" not in tweet and "retweets" in tweet:
        tweet["reposts"] = tweet["retweets"]
    return tweet


def _oembed(id_: str):
    embed_url = "https://publish.twitter.com/oembed?" + urllib.parse.urlencode(
        {"url": f"https://x.com/i/status/{id_}", "omit_script": "true"}
    )
    data, err = fetch_json(embed_url)
    if err or not isinstance(data, dict) or not data.get("html"):
        return None, err or "oEmbed returned no HTML"
    text, date_text = parse_oembed_html(data["html"])
    if not text:
        return None, "oEmbed returned no text"
    handle = "i"
    for candidate in (data.get("author_url"), data.get("url")):
        match = re.match(
            r"^https?://(?:www\.)?(?:x|twitter)\.com/([^/]+)/", candidate or ""
        )
        if match and match.group(1) != "i":
            handle = match.group(1)
            break
    return {
        "type": "status",
        "id": id_,
        "url": f"https://x.com/{handle}/status/{id_}",
        "text": text,
        "author": {"name": data.get("author_name") or handle, "screen_name": handle},
        "created_at": None,
        "created_date_text": date_text,
        "media": {},
    }, None


class _OEmbedParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_p = False
        self.in_date = False
        self.seen_p = False
        self.text: list[str] = []
        self.date: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "p" and not self.seen_p:
            self.in_p = True
        elif tag == "br" and self.in_p:
            self.text.append("\n")
        elif tag == "a" and not self.in_p and self.seen_p:
            self.in_date = True

    def handle_endtag(self, tag):
        if tag == "p" and self.in_p:
            self.in_p = False
            self.seen_p = True
        elif tag == "a" and self.in_date:
            self.in_date = False

    def handle_data(self, data):
        if self.in_p:
            self.text.append(data)
        elif self.in_date:
            self.date.append(data)


def parse_oembed_html(html: str) -> tuple[str, str]:
    parser = _OEmbedParser()
    parser.feed(html)
    return "".join(parser.text).strip(), "".join(parser.date).strip()


def fetch_single(id_: str):
    """Fetch one post. Returns (status, source_label, error)."""
    errors = []

    data, err = get_json(f"{API}/2/status/{id_}")
    if data and isinstance(data.get("status"), dict):
        return data["status"], "FxTwitter API v2", None
    errors.append(f"v2: {err}")

    # Legacy v1 endpoint uses a different envelope but carries the same fields.
    data, err = get_json(f"{API}/i/status/{id_}")
    if data and isinstance(data.get("tweet"), dict):
        return normalize_v1(data["tweet"]), "FxTwitter API v1 fallback", None
    errors.append(f"v1: {err}")

    status, err = _oembed(id_)
    if status:
        return (
            status,
            "X oEmbed (cached embed; may be truncated, metrics unavailable)",
            None,
        )
    errors.append(f"oEmbed: {err}")
    return None, None, "; ".join(errors)


def fetch_conversation(id_: str, ranking: str, pages: int):
    """Fetch a conversation with up to `pages` pages of replies."""
    replies: list[dict] = []
    seen: set[str] = set()
    cursor = None
    base = None
    note = None
    for page in range(pages):
        query = {"ranking_mode": ranking}
        if cursor:
            query["cursor"] = cursor
        url = f"{API}/2/conversation/{id_}?" + urllib.parse.urlencode(query)
        data, err = get_json(url)
        if not data:
            if page == 0:
                return None, err
            note = f"Stopped after reply page {page}: {err}"
            break
        if base is None:
            base = data
        page_replies = data.get("replies") or []
        for reply in page_replies:
            rid = str(reply.get("id") or "")
            if rid and rid in seen:
                continue
            if rid:
                seen.add(rid)
            replies.append(reply)
        cursor = (data.get("cursor") or {}).get("bottom")
        if not cursor or not page_replies:
            break
    base = dict(base or {})
    base["replies"] = replies
    base["_cursor"] = cursor
    base["_note"] = note
    return base, None


# --------------------------------------------------------------------------- #
# Formatting


def fmt_int(value) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def fmt_date(status: dict) -> str:
    raw = status.get("created_at")
    if raw:
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        except (TypeError, ValueError):
            pass
        return str(raw)
    if status.get("created_date_text"):
        return str(status["created_date_text"])
    return "date unknown"


def author_of(status: dict) -> tuple[str, str, str]:
    author = status.get("author") or {}
    name = (author.get("name") or "").strip()
    handle = (author.get("screen_name") or "").strip().lstrip("@")
    return name or handle or "unknown", handle or "unknown", str(author.get("id") or "")


def metrics_line(status: dict, indent: str = "") -> str:
    parts = []
    for label, keys in (
        ("likes", ("likes",)),
        ("replies", ("replies",)),
        ("reposts", ("reposts", "retweets")),
        ("quotes", ("quotes",)),
        ("bookmarks", ("bookmarks",)),
        ("views", ("views",)),
    ):
        value = next((status[k] for k in keys if status.get(k) is not None), None)
        if value is not None:
            parts.append(f"{label} {fmt_int(value)}")
    return f"{indent}Stats: {' · '.join(parts)}" if parts else ""


def poll_lines(status: dict, indent: str = "") -> list[str]:
    poll = status.get("poll") or {}
    choices = poll.get("choices") or []
    if not choices:
        return []
    total = fmt_int(poll.get("total_votes", 0))
    suffix = f", ends {poll['ends_at']}" if poll.get("ends_at") else ""
    lines = [f"{indent}Poll ({total} votes{suffix}):"]
    for choice in choices:
        pct = choice.get("percentage")
        pct_text = f"{pct:g}%" if isinstance(pct, (int, float)) else f"{pct}%"
        lines.append(
            f"{indent}- {choice.get('label')}: {pct_text} ({fmt_int(choice.get('count', 0))} votes)"
        )
    return lines


def media_lines(status: dict, indent: str = "") -> list[str]:
    lines = []
    media = status.get("media") or {}
    for photo in media.get("photos") or []:
        label = "gif" if photo.get("type") == "gif" else "photo"
        line = f"{indent}- {label}: {photo.get('url')}"
        alt = (photo.get("altText") or "").strip()
        if alt:
            line += f" — alt: {alt}"
        lines.append(line)
    for video in media.get("videos") or []:
        duration = video.get("duration")
        dur_text = ""
        if isinstance(duration, (int, float)):
            dur_text = f" ({int(duration) // 60}:{int(duration) % 60:02d})"
        line = f"{indent}- video{dur_text}: {video.get('url')}"
        if video.get("thumbnail_url"):
            line += f" — thumbnail: {video['thumbnail_url']}"
        lines.append(line)
    external = media.get("external")
    if isinstance(external, dict) and external.get("url"):
        lines.append(f"{indent}- external video: {external['url']}")
    card = status.get("card") or {}
    if card.get("url"):
        title = (card.get("title") or "").strip()
        desc = (card.get("description") or "").strip()
        line = f"{indent}- link card: {title + ' — ' if title else ''}{card['url']}"
        if desc:
            line += f" — {desc}"
        lines.append(line)
    return lines


def _inline(block: dict, entities: dict) -> str:
    text = block.get("text") or ""
    links = []
    for rng in block.get("entityRanges") or []:
        entity = entities.get(str(rng.get("key")))
        if not isinstance(entity, dict) or entity.get("type") != "LINK":
            continue
        url = (entity.get("data") or {}).get("url")
        start = rng.get("offset", 0)
        end = start + rng.get("length", 0)
        if url and 0 <= start < end <= len(text) and text[start:end].strip():
            links.append((start, end, url))
    for start, end, url in sorted(links, reverse=True):
        text = text[:start] + f"[{text[start:end]}]({url})" + text[end:]
    return text.rstrip()


def render_article(article: dict, indent: str = "") -> list[str]:
    """Render FxTwitter's Draft.js-style Article payload as Markdown."""
    title = (article.get("title") or "Untitled").strip()
    out = [f"{indent}## Article: {title}"]
    meta = []
    if article.get("created_at"):
        meta.append(f"published {str(article['created_at'])[:10]}")
    if article.get("modified_at") and article.get("modified_at") != article.get(
        "created_at"
    ):
        meta.append(f"updated {str(article['modified_at'])[:10]}")
    if meta:
        out.append(f"{indent}_{', '.join(meta)}_")
    cover = ((article.get("cover_media") or {}).get("media_info") or {}).get(
        "original_img_url"
    )
    if cover:
        out.append(f"{indent}Cover: {cover}")
    out.append("")

    content = article.get("content") or {}
    blocks = content.get("blocks") or []
    entities = {
        str(e.get("key")): (e.get("value") or {})
        for e in content.get("entityMap") or []
        if isinstance(e, dict)
    }
    media_by_id = {
        str(m.get("media_id")): m
        for m in article.get("media_entities") or []
        if isinstance(m, dict)
    }

    body: list[str] = []
    for block in blocks:
        kind = block.get("type") or "unstyled"
        text = _inline(block, entities)
        if kind == "atomic":
            for rng in block.get("entityRanges") or []:
                entity = entities.get(str(rng.get("key"))) or {}
                etype = entity.get("type")
                data = entity.get("data") or {}
                if etype == "MEDIA":
                    for item in data.get("mediaItems") or []:
                        media = media_by_id.get(str(item.get("mediaId")))
                        if not media:
                            continue
                        info = media.get("media_info") or {}
                        url = (
                            info.get("original_img_url")
                            or info.get("media_url_https")
                            or info.get("media_url")
                            or info.get("url")
                        )
                        if url:
                            alt = (info.get("ext_alt_text") or "image").strip()
                            body.append(f"![{alt}]({url})")
                elif etype == "LINK" and data.get("url"):
                    body.append(f"<{data['url']}>")
                elif etype == "DIVIDER":
                    body.append("---")
            continue
        if not text.strip():
            continue
        if kind.startswith("header-"):
            level = {
                "header-one": "#",
                "header-two": "##",
                "header-three": "###",
                "header-four": "####",
                "header-five": "#####",
                "header-six": "######",
            }.get(kind, "##")
            body.append(f"{level} {text.strip()}")
        elif kind == "unordered-list-item":
            body.append(f"- {text.lstrip()}")
        elif kind == "ordered-list-item":
            body.append(f"1. {text.lstrip()}")
        elif kind == "blockquote":
            body.append(f"> {text}")
        elif kind == "code-block":
            body.append(f"```\n{block.get('text') or ''}\n```")
        else:
            body.append(text)

    if body:
        rendered = "\n\n".join(body)
        out.append(
            "\n".join(indent + line if line else "" for line in rendered.splitlines())
        )
    elif article.get("preview_text"):
        out.append(f"{indent}{article['preview_text']}")
    return out


def render_status_body(
    status: dict, indent: str = "", *, show_reply_to: bool = False, depth: int = 0
) -> list[str]:
    """Render text, media, poll, quote and Article for a post."""
    if not isinstance(status, dict):
        return [f"{indent}[Post unavailable]"]
    if status.get("type") == "tombstone":
        reason = status.get("reason") or status.get("message") or "unavailable"
        return [f"{indent}[Post unavailable: {reason}]"]

    parts: list[str] = []
    if show_reply_to and status.get("replying_to"):
        target = status["replying_to"].get("screen_name")
        if target:
            parts.append(f"{indent}Replying to @{target}")

    text = (status.get("text") or "").strip()
    if text:
        parts.append(
            "\n".join(indent + line if line else "" for line in text.splitlines())
        )

    note = status.get("community_note") or {}
    if isinstance(note, dict) and note.get("text"):
        parts.append(f"{indent}Community note: {note['text'].strip()}")

    media = media_lines(status, indent)
    if media:
        parts.append("\n".join(media))
    poll = poll_lines(status, indent)
    if poll:
        parts.append("\n".join(poll))

    quote = status.get("quote")
    if isinstance(quote, dict) and depth < 2:
        if quote.get("type") == "tombstone":
            reason = quote.get("reason") or "unavailable"
            parts.append(f"{indent}Quoted post unavailable: {reason}")
        else:
            qname, qhandle, _ = author_of(quote)
            quote_parts = [f"{indent}Quoted post — {qname} (@{qhandle}):"]
            quote_parts.extend(
                render_status_body(quote, indent + "  ", depth=depth + 1)
            )
            quote_parts.append(f"{indent}  Quote URL: {quote.get('url')}")
            qstats = metrics_line(quote, indent + "  ")
            if qstats:
                quote_parts.append(qstats)
            parts.append("\n".join(quote_parts))

    article = status.get("article")
    if isinstance(article, dict):
        parts.append("\n".join(render_article(article, indent)))

    if not parts:
        return [f"{indent}(no text)"]
    # Keep one blank line between logical blocks, never double blank lines.
    return "\n\n".join(parts).split("\n")


def header_lines(status: dict, *, kind: str, source: str, fetched: str) -> list[str]:
    name, handle, author_id = author_of(status)
    lines = [f"# {name} (@{handle}) — {kind} · {fmt_date(status)}"]
    if author_id:
        lines.append(f"Author ID: {author_id}")
    if status.get("url"):
        lines.append(f"URL: {status['url']}")
    lines.append(f"Source: {source} · fetched {fetched} UTC")
    return lines


def add_stats(out: list[str], status: dict, indent: str = ""):
    stats = metrics_line(status, indent)
    if stats:
        out.append(stats)


# --------------------------------------------------------------------------- #
# Commands


def cmd_post(id_: str) -> int:
    fetched = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
    status, source, err = fetch_single(id_)
    if not status:
        print(f"error: could not read post {id_}: {err}", file=sys.stderr)
        return 1
    if status.get("type") == "tombstone":
        print(render_status_body(status)[0])
        return 1
    out = header_lines(status, kind="post", source=source, fetched=fetched)
    out.append("")
    out.extend(render_status_body(status, show_reply_to=True))
    add_stats(out, status)
    print("\n".join(out).rstrip() + "\n")
    return 0


def cmd_thread(id_: str, pages: int, max_replies: int, ranking: str) -> int:
    fetched = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
    pages = max(1, min(pages, 5))
    max_replies = max(0, max_replies)
    conv, conv_err = fetch_conversation(id_, ranking, pages)
    notes: list[str] = []
    source = "FxTwitter API v2"
    replies_retrieved = conv is not None

    if conv:
        focal = conv.get("status") or {}
        chain = [p for p in (conv.get("thread") or []) if isinstance(p, dict)]
        replies = [r for r in (conv.get("replies") or []) if isinstance(r, dict)]
        if conv.get("_note"):
            notes.append(conv["_note"])
        if not chain and isinstance(focal, dict):
            chain = [focal]
        elif (
            focal
            and focal.get("id")
            and all(p.get("id") != focal.get("id") for p in chain)
        ):
            chain.append(focal)
        if not isinstance(focal, dict) or not focal:
            focal = chain[-1] if chain else {}
        if focal.get("type") == "tombstone" and not chain:
            print(render_status_body(focal)[0])
            return 1
    else:
        notes.append(
            f"Conversation endpoint failed ({conv_err}); tried thread endpoint."
        )
        data, err = get_json(f"{API}/2/thread/{id_}")
        if data and isinstance(data.get("status"), dict):
            focal = data["status"]
            chain = [p for p in (data.get("thread") or []) if isinstance(p, dict)] or [
                focal
            ]
            replies = []
            source = "FxTwitter API v2 (thread endpoint only)"
            notes.append(
                "Replies were not returned; open the post in a signed-in browser to read them."
            )
        else:
            focal, source, single_err = fetch_single(id_)
            if not focal:
                print(
                    f"error: could not read post {id_}: {conv_err}; thread: {err}; post: {single_err}",
                    file=sys.stderr,
                )
                return 1
            chain = [focal]
            replies = []
            notes.append(
                "Thread and replies were not returned; showing the single post only."
            )
            notes.append(
                "Open the post in a signed-in browser to read the thread and replies."
            )

    if isinstance(focal, dict) and focal.get("type") == "tombstone":
        print(render_status_body(focal)[0])
        return 1
    if not isinstance(focal, dict) or not focal.get("id"):
        print(
            f"error: post {id_} is unavailable (deleted, protected or not returned).",
            file=sys.stderr,
        )
        return 1

    out = header_lines(focal, kind="thread", source=source, fetched=fetched)
    if notes:
        out.append("")
        out.extend(f"Note: {note}" for note in notes)
    out.append("")

    chain_ids = {str(p.get("id")) for p in chain}
    thread_replies = [
        r
        for r in replies
        if str(r.get("id")) not in chain_ids and r.get("type") != "tombstone"
    ]

    out.append(f"## Thread ({len(chain)} post{'s' if len(chain) != 1 else ''})")
    for index, post in enumerate(chain, 1):
        name, handle, _ = author_of(post)
        focal_mark = (
            " · focal post" if str(post.get("id")) == str(focal.get("id")) else ""
        )
        out.append("")
        out.append(f"### {index}. {name} (@{handle}) · {fmt_date(post)}{focal_mark}")
        body = render_status_body(post)
        out.append("\n".join(body))
        add_stats(out, post)
        if post.get("url"):
            out.append(f"URL: {post['url']}")

    if max_replies == 0:
        if thread_replies:
            out.append("")
            out.append(
                f"## Replies\nSkipped ({len(thread_replies)} returned; --replies 0)."
            )
    elif not thread_replies:
        out.append("")
        out.append(
            "## Replies\n"
            + (
                "No replies returned by the API."
                if replies_retrieved
                else "Not retrieved; open the post in a signed-in browser to read them."
            )
        )
    else:
        shown = thread_replies[:max_replies]
        hidden = len(thread_replies) - len(shown)
        cursor_note = (
            "more available"
            if (hidden or conv and conv.get("_cursor"))
            else "no more pages"
        )
        out.append("")
        out.append(
            f"## Replies (ranked by {ranking}; showing {len(shown)} of {len(thread_replies)} fetched, {cursor_note})"
        )
        if hidden and pages == 1:
            out.append(
                "_Increase with `--replies N` or fetch more pages with `--pages N`._"
            )
        for index, reply in enumerate(shown, 1):
            name, handle, _ = author_of(reply)
            out.append("")
            out.append(f"### {index}. {name} (@{handle}) · {fmt_date(reply)}")
            body = render_status_body(reply, show_reply_to=True)
            out.append("\n".join(body))
            add_stats(out, reply)
            if reply.get("url"):
                out.append(f"URL: {reply['url']}")
        if hidden:
            out.append("")
            out.append(
                f"_{hidden} more fetched repl{'y' if hidden == 1 else 'ies'} not shown (--replies)._"
            )

    print("\n".join(out).rstrip() + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read public X posts, threads and Articles. Uses FxTwitter's public JSON API; "
            "no X login or API key."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    post = sub.add_parser(
        "post", help="read one post (and its Article, media, poll, quote)"
    )
    post.add_argument("target", help="x.com/twitter.com post URL or numeric post id")

    thread = sub.add_parser(
        "thread", help="read a post with its thread chain and top replies"
    )
    thread.add_argument("target", help="x.com/twitter.com post URL or numeric post id")
    thread.add_argument(
        "--pages", type=int, default=1, help="reply pages to fetch, 1-5 (default 1)"
    )
    thread.add_argument(
        "--replies",
        type=int,
        default=25,
        help="max replies to print; 0 hides them (default 25)",
    )
    thread.add_argument(
        "--ranking",
        choices=("likes", "recency"),
        default="likes",
        help="how replies are ranked (default likes)",
    )

    args = parser.parse_args(argv)
    try:
        id_ = parse_status_id(args.target)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.command == "post":
        return cmd_post(id_)
    return cmd_thread(id_, args.pages, args.replies, args.ranking)


if __name__ == "__main__":
    sys.exit(main())
