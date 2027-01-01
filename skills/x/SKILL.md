---
name: x
description: Read and summarize X (formerly Twitter) posts, threads, replies, profiles and long-form X Articles, including x.com and twitter.com links. Use whenever the user shares an X or Twitter link, asks what someone posted or said on X, wants a thread unrolled, or asks to check an account, timeline or search on X.
---

# X reader

Read-only. For a post or thread, use the script first: it returns full text, long-form Articles, media, polls, quote posts, the thread chain and top replies without a browser or login. Use the browser for profiles, search, or anything the script cannot reach.

## 1. Post or thread: script

Run from this skill's folder, or use its path (`~/.claude/skills/x/scripts/xread.py` here):

```sh
uv run --quiet --script scripts/xread.py thread '<url-or-id>'                        # post + thread chain + top 25 replies
uv run --quiet --script scripts/xread.py thread '<url-or-id>' --pages 2 --replies 60  # more replies (pages 1-5)
uv run --quiet --script scripts/xread.py post '<url-or-id>'                         # one post only; prints a full X Article
```

- Accepts x.com, twitter.com, mobile/mirror URLs, `/status/`, `/i/status/`, `/i/web/status/`, `<user>/article/<id>`, t.co links or a bare numeric post id.
- `thread` ranks replies by likes by default; use `--ranking recency` to change that, or `--replies 0` to hide them.
- The output names its source: FxTwitter API v2 (third-party mirror of public X data), v1 fallback, or X oEmbed (cached embed; may be truncated; no metrics). Counts are a snapshot, not live.
- A non-zero exit prints the reason on stderr: bad URL, or a deleted, protected or suspended post. Then try the browser.

Script limits:

- No search: FxTwitter's search endpoint currently answers 503. Profile timeline endpoints are currently unreliable.
- Thread output is the focal post, its ancestor chain to the root, and a ranked page of replies. It can miss deeper branches, older replies or whole sub-conversations. `--pages` follows FxTwitter's cursor.
- `post` prints an X Article's full body as Markdown: headings, lists, links, images, quotes and code blocks. Bold and italic are not preserved.

## 2. Browser: profiles, search, deeper replies

In T3 Code call `preview_status`, then `preview_open` with `open: false` and `reuseExistingTab: false` on the user's default profile (not incognito: it may carry their X session). Then call `preview_evaluate` with this snippet. It waits for content and returns each `article` on the page as `{id, handle, time, text, stats, media}`.

```js
(async () => {
  for (let i = 0; i < 20 && !document.querySelector('article'); i++) await new Promise(r => setTimeout(r, 500));
  const clean = s => (s || '').replace(/\u00a0/g, ' ').trim();
  return [...document.querySelectorAll('article')].map(a => {
    const links = [...a.querySelectorAll('a[href*="/status/"]')];
    const avatar = (a.querySelector('img[alt^="@"]')?.alt || '').slice(1);
    const pure = links.filter(x => /^\/[^/]+\/status\/\d+\/?$/.test(x.getAttribute('href')));
    const own = links.find(x => x.querySelector('time') || /(\d{4}|\d{1,2}:\d{2}|·)/.test(x.innerText))
      || pure.find(x => x.getAttribute('href').split('/')[1] === avatar) || pure[0];
    const m = (own?.getAttribute('href') || '').match(/^\/([^/]+)\/status\/(\d+)/);
    const tt = [...a.querySelectorAll('[data-testid="tweetText"]')];
    const text = (tt.length ? tt : [...a.querySelectorAll('[lang]')]).map(e => clean(e.innerText)).filter(Boolean);
    const stats = [...a.querySelectorAll('button[aria-label]')].map(b => b.getAttribute('aria-label')).filter(l => /repl|repost|like|bookmark/i.test(l));
    return {id: m?.[2] || null, handle: m?.[1] || null, time: a.querySelector('time')?.getAttribute('datetime') || null, text: text.join('\n[quoted]\n'), stats, media: [...new Set([...a.querySelectorAll('a[href*="/photo/"], a[href*="/video/"]')].map(x => x.href))]};
  }).filter(t => t.id || t.text);
})()
```

- **Profile**: open `https://x.com/<handle>`. Logged out, X usually shows bio, counts and about five recent posts (a pinned post can be first). The snippet returns the posts; read bio and counts from the page header, e.g. `document.body.innerText.split('Posts')[0]`. Signed in, scroll for more posts.
- **Search**: open `https://x.com/search?q=<url-encoded>&f=live` for Latest, or omit `f=live` for Top. Logged out, X redirects to login/onboarding. If that happens, say search needs a signed-in X session. Fallback: use `websearch` with `site:x.com <topic>` to find candidate posts, then read them with the script. Label this as a web search, not a full X search.
- **More replies**: open the post URL in a signed-in tab. The snippet returns every `article` on the page in DOM order, focal post first. Scroll or click "Show more" to load more; logged out, only a few replies or none may appear.
- **X Articles**: prefer `post`. An `x.com/i/article/<id>` link needs a signed-in browser; open it and use `preview_snapshot` if the snippet finds no articles.

Close the tab afterwards unless the user wants it open.

## Reporting

Lead with the author and handle and what the post says, then summarize the thread and notable replies separately. For an X Article, lead with its title and author and summarize the body. Say what could not be retrieved (login wall, protected or deleted post, truncated oEmbed, unfetched reply pages) and never fill gaps from the URL slug, search snippet or oEmbed preview. Counts are snapshots at read time; do not call them live. Skip spam and abuse when summarizing replies.
