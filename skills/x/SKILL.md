---
name: x
description: Read and summarize X (formerly Twitter) posts, threads, replies, profiles and long-form X Articles, including x.com and twitter.com links. Use whenever the user shares an X or Twitter link, asks what someone posted or said on X, wants a thread unrolled, or asks to check an account, timeline or search on X.
---

# X reader

Read-only. Use the script for a post link and a browser for profiles and search. Plain fetches of x.com return an empty shell.

## 1. Post, thread, Article and replies: script

Needs `curl` and `jq`. Run from this skill's folder:

```bash
scripts/xread.sh '<url-or-post-id>'
```

It prints the full thread from its first post, wherever in it the link points, then the top replies. Media, polls, quoted posts and X Articles are included. The data comes from FxTwitter, a public mirror that needs no login.

- **More replies**: it prints one page, ranked by likes. For others, call `https://api.fxtwitter.com/2/conversation/<id>?ranking_mode=likes|recency`, then add `&cursor=` with the URL-encoded `.cursor.bottom` from each response.
- **`x.com/i/article/<id>` links**: that is not a post id. Ask for the post link, or open it in a signed-in browser.
- **FxTwitter down**: `curl -sSL 'https://publish.x.com/oembed?omit_script=1&url=https://x.com/i/status/<id>'` gives the text of that one post, possibly cut short.

## 2. Profiles and search: browser

Open `https://x.com/<handle>` or `https://x.com/search?q=<query>&f=live` (drop `f=live` for top posts). In T3 Code call `preview_status` first, then `preview_open` with `open: false`, then `preview_evaluate`. Elsewhere use any browser tool that can run JavaScript:

```js
(async () => {
  for (let i = 0; i < 20 && !document.querySelector('article'); i++) await new Promise(r => setTimeout(r, 500));
  const posts = [...document.querySelectorAll('article')].map(a => {
    const link = a.querySelector('time')?.closest('a') || a.querySelector('a[href*="/status/"]');
    return (link?.href || '') + '\n' + a.innerText;
  });
  return location.href + '\n' + document.body.innerText.slice(0, 300) + '\n---\n' + posts.join('\n---\n');
})()
```

- Signed out, a profile shows its bio and about five recent posts, and the first may be pinned. Signed in, scroll for more.
- Signed out, search redirects to a login page. Say so, then web search `site:x.com <topic>` and read the hits with the script. Call that a web search, not an X search.

Close the tab afterward unless the user wants it open.

## Reporting

Lead with the author and what the post says, then summarize the thread and the notable replies separately. For an Article, lead with its title. Link the post. Say what could not be retrieved, and never fill gaps from the URL, a search snippet or a cut-short embed.
