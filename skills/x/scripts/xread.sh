#!/usr/bin/env bash
# Print a public X post with its full thread, Article and top replies.
# Usage: xread.sh <post-url-or-id>
set -euo pipefail

api=https://api.fxtwitter.com/2
# Check the body too: some curl versions exit 0 on a 404 when --retry is set.
get() { curl -fsS -m 30 --retry 2 "$1" | jq -e 'select(.code == 200)'; }

url=${1:?usage: xread.sh <post-url-or-id>}
[[ $url == *//t.co/* ]] && url=$(curl -sS -m 30 -o /dev/null -w '%{redirect_url}' "$url")
[[ $url =~ (^|/status/|/article/)([0-9]+)([/?#]|$) ]] || { echo "no post id in: $url" >&2; exit 1; }
id=${BASH_REMATCH[2]}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

get "$api/conversation/$id" >"$tmp/replies" 2>/dev/null &

# One call returns about 30 posts of a thread, so continue from the last one until it stops growing.
last=$id
n=0
while ((++n)); do
  get "$api/thread/$last" >"$tmp/thread$n" || {
    ((n > 1)) && { rm "$tmp/thread$n"; echo "warning: thread may be incomplete" >&2; break; }
    echo "could not read post $id: deleted, protected, or FxTwitter is down" >&2
    exit 1
  }
  next=$(jq -r '.thread[-1].id // empty' "$tmp/thread$n")
  [[ $next == "$last" || -z $next ]] && break
  last=$next
done
wait || echo "warning: replies could not be fetched" >&2

jq -rn --arg id "$id" --slurpfile replies "$tmp/replies" '
  def article:
    (.media_entities // [] | map({key: .media_id, value: .media_info.original_img_url}) | from_entries) as $img
    | (.content.entityMap // [] | map({key, value: .value}) | from_entries) as $ents
    | "# Article: \(.title)",
      (.content.blocks[]?
        | [.entityRanges[]? | $ents[.key | tostring] | .type as $type | .data
            | if $type == "MEDIA" then .mediaItems[] | "[image] \($img[.mediaId] // "unavailable")"
              elif $type == "MARKDOWN" then .markdown
              elif $type == "TWEET" then "[post] https://x.com/i/status/\(.tweetId)"
              elif $type == "LINK" then "<\(.url)>"
              else empty end] as $extra
        | ({"header-one": "# ", "header-two": "## ", "header-three": "### ", "blockquote": "> ",
            "unordered-list-item": "- ", "ordered-list-item": "1. "}[.type] // "") as $prefix
        | if .type == "atomic" then $extra[] else $prefix + ([.text] + $extra | join(" ")) end
        | select(test("\\S")));
  def post:
    if .type == "tombstone" then "[unavailable: \(.reason // .message)]" else
      "@\(.author.screen_name) (\(.author.name)) · \(.created_at) · \(.likes) likes, \(.reposts) reposts, \(.replies) replies, \(.views // "?") views",
      .url,
      (.text | select(. != "")),
      (.media.all[]? | "[\(.type)] \(.url)\(if .altText then " alt: \(.altText)" else "" end)"),
      (.poll // empty | "[poll, \(.total_votes) votes, ends \(.ends_at)]", (.choices[] | "- \(.label): \(.percentage)%")),
      (.card // empty | "[card] \(.title // "") \(.url)"),
      (.community_note // empty | "[community note] \(.text)"),
      (.article // empty | article),
      (.quote // empty | "[quoting]", (post | split("\n")[] | "  " + .))
    end;
  ([inputs.thread[]?] | unique_by(.id) | sort_by(.created_timestamp)) as $thread
  | "=== Thread (\($thread | length)) ===",
    ($thread[] | (if .id == $id then ">> requested post" else empty end), post, ""),
    ($replies[0].replies // [] | map(select(.id | IN($thread[].id) | not))
      | "=== Top replies (\(length)) ===", (.[] | post, ""))
' "$tmp"/thread*
