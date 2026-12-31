---
name: reddit
description: Read and summarize Reddit posts and comments, including share links and threads that return 403/429. Use whenever the user shares a reddit.com URL, asks to check or read a Reddit thread, or asks what a Reddit post says.
---

# Reddit reader

Go straight to a browser. Reddit blocks JSON, RSS, old.reddit.com and plain fetches, and mirrors and archives are unreliable.

## 1. Browser: post and comments

Open the URL as given (share links redirect on their own). In T3 Code call `preview_status` first, then `preview_open` with `open: false`, then `preview_evaluate`. Elsewhere use any browser tool that can run JavaScript:

```js
(() => {
  const p = document.querySelector('shreddit-post');
  const post = p ? p.getAttribute('post-title') + '\n' + (p.querySelector('[slot="text-body"]')?.innerText || '') : '';
  const comments = [...document.querySelectorAll('shreddit-comment')].map(c =>
    c.getAttribute('author') + ' (' + c.getAttribute('score') + '): ' + (c.querySelector('[slot="comment"]')?.innerText || '').trim());
  return post + '\n---\n' + comments.join('\n\n');
})()
```

If it comes back empty, take a snapshot to see what loaded. Long threads may load only some of the comments. Close the tab afterward unless the user wants it open.

## 2. No browser: post only

```bash
UA='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36'
# Share links (/s/<id>) only: print the full post URL
curl -s -o /dev/null -A "$UA" -w '%{redirect_url}\n' '<share-url>'
# Needs the full path, without the query string
curl -sL -A "$UA" 'https://embed.reddit.com/r/<sub>/comments/<id>/<slug>/' |
  perl -0777 -pe 's/<(script|style|svg)\b.*?<\/\1>//gs; s/<img\b[^>]*\bsrc="([^"]+)"[^>]*>/ [$1] /gs; s/<[^>]+>/ /g; s/\s+/ /g'
```

This gives title, author, body, images and comment count, but no comments. It can omit the body on image posts, so a missing body does not mean the post has none.

## Reporting

Lead with the linked title and subreddit, then summarize the post and the notable comments separately. Say what could not be retrieved, and never fill gaps from the title or URL slug.
