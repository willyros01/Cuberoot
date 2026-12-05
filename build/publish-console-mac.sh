#!/usr/bin/env bash
# Copies the Mac Console from a successful "Console app for the Mac" run in
# willyros01/clear-page to /console-mac/ (Willy's own download page, not indexed).
set -euo pipefail
[[ "$RUN_ID" =~ ^[0-9]+$ ]] || { echo "Bad run number"; exit 1; }
API="https://api.github.com/repos/willyros01/clear-page/actions"
H=(-H "Authorization: Bearer $GITHUB_TOKEN" -H "Accept: application/vnd.github+json")
TMP=$(mktemp -d)
curl -fsSL --retry 3 "${H[@]}" "$API/runs/$RUN_ID" -o "$TMP/run.json"
node -e 'const r=require(process.argv[1]);if(r.name!=="Console app for the Mac (universal, Developer ID)"||r.conclusion!=="success")throw Error("Not a successful Console Mac run: "+r.name+" "+r.conclusion)' "$TMP/run.json"
curl -fsSL --retry 3 "${H[@]}" "$API/runs/$RUN_ID/artifacts" -o "$TMP/arts.json"
ART=$(node -p 'const a=require(process.argv[1]).artifacts.find(x=>x.name==="console-mac"&&!x.expired);a?a.id:""' "$TMP/arts.json")
[ -n "$ART" ] || { echo "No console-mac artifact on that run"; exit 1; }
curl -fsSL --retry 3 "${H[@]}" "$API/artifacts/$ART/zip" -o "$TMP/a.zip"
mkdir -p "$TMP/a" && unzip -q "$TMP/a.zip" -d "$TMP/a"
FILE=$(node -p 'const b=require(process.argv[1]);if(b.platform!=="mac-universal"||b.notarization!=="Accepted"||!b.stapled)throw Error("Unexpected build");b.file' "$TMP/a/build.json")
[ "$(shasum -a 256 "$TMP/a/$FILE" | cut -d' ' -f1)" = "$(node -p 'require(process.argv[1]).sha256' "$TMP/a/build.json")" ] || { echo "Checksum mismatch"; exit 1; }
V=$(node -p 'require(process.argv[1]).version' "$TMP/a/build.json"); B=$(node -p 'require(process.argv[1]).build' "$TMP/a/build.json")
rm -rf console-mac && mkdir -p console-mac
cp "$TMP/a/$FILE" console-mac/Console-mac.zip
cp "$TMP/a/build.json" console-mac/build.json
cat > console-mac/index.html <<H
<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Console for the Mac</title>
<style>body{font-family:-apple-system,system-ui,sans-serif;font-size:24px;line-height:1.45;margin:24px;color:#111;max-width:720px}a.b{display:inline-block;background:#1f6fb2;color:#fff;padding:14px 22px;border-radius:12px;text-decoration:none}</style></head>
<body><h1>Console for the Mac</h1><p>Version $V (build $B). Universal: Apple-chip and Intel Macs. Signed with Willy's Developer ID and checked by Apple.</p>
<p><a class="b" href="Console-mac.zip">Download Console for the Mac</a></p>
<p>Then open the download, drag Console into Applications, and open it.</p></body></html>
H
grep -qx 'Disallow: /console-mac/' robots.txt || printf 'Disallow: /console-mac/\n' >> robots.txt
git config user.name "github-actions[bot]"; git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add console-mac robots.txt
git commit -q -m "Publish Console $V build $B for the Mac (/console-mac/)"
for i in 1 2 3; do git pull -q --rebase origin main && git push -q origin HEAD:main && break; sleep 5; done
echo "PASS: Console $V build $B for the Mac published at /console-mac/" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
