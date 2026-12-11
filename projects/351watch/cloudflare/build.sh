#!/bin/sh
# Cloudflare build: assembles cloudflare/dist (the static site for Workers Static Assets) from the
# committed pages in site/ plus the published data files and the Pagefind search index.
# Run from projects/351watch:  sh cloudflare/build.sh
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/cloudflare/dist"
rm -rf "$OUT"
mkdir -p "$OUT/data"

# ---- static files (same set as site/vercel-build.sh)
(cd "$ROOT/site" && tar -cf - \
  --exclude=./api --exclude=./node_modules --exclude=./public --exclude=./.vercel \
  --exclude=./package.json --exclude=./package-lock.json --exclude=./vercel.json \
  --exclude=./fetch-static.sh --exclude=./vercel-build.sh --exclude=./manifest.txt \
  --exclude=./dev-server.mjs --exclude='./*.md' --exclude=./data/hits_current.json \
  .) | (cd "$OUT" && tar -xf -)
cp "$ROOT/data/hits_current.json" "$OUT/data/hits_current.json"
cp "$ROOT/data/neighbors.json" "$OUT/data/neighbors.json"
for required in index.html watch.html w.html 404.html data/towns.json data/hits_current.json data/neighbors.json; do
  [ -s "$OUT/$required" ] || { echo "cloudflare-build: missing $required" >&2; exit 1; }
done

# ---- full-text search index (Pagefind, version pinned by search/package-lock.json)
(cd "$ROOT/search" && npm ci --no-audit --no-fund --loglevel=error >/dev/null)
node "$ROOT/search/build-index.mjs" "$ROOT/data/search" "$OUT/pagefind"
[ -s "$OUT/pagefind/pagefind.js" ] || { echo "cloudflare-build: search index missing" >&2; exit 1; }

# ---- headers for static files (the worker adds the same security headers to API responses)
cat > "$OUT/_headers" <<'HDR'
/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: DENY
  Content-Security-Policy: default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
/data/*
  Cache-Control: public, max-age=300
/fonts/*
  Cache-Control: public, max-age=31536000, immutable
/pagefind/index/*
  Cache-Control: public, max-age=31536000, immutable
/pagefind/fragment/*
  Cache-Control: public, max-age=31536000, immutable
/pagefind/filter/*
  Cache-Control: public, max-age=31536000, immutable
HDR
printf '/index.html / 301\n' > "$OUT/_redirects"

count="$(find "$OUT" -type f | wc -l | tr -d ' ')"
[ "$count" -lt 20000 ] || { echo "cloudflare-build: $count files, over the 20,000 file limit" >&2; exit 1; }
echo "cloudflare-build: $count files in cloudflare/dist"
