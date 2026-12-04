#!/usr/bin/env bash
# Publish Willy's console app (Ad Hoc) at www.cuberoot-systems.com/console/.
# Copies ONLY the exact app signed by willyros01/marker's "Console app (Ad Hoc)"
# run; never re-signs or rebuilds. It installs only on Willy's registered
# iPhone and iPad. Anything unexpected leaves the current copy in place.
set -euo pipefail
: "${RUN_ID:?}" "${ARTIFACT_ID:?}" "${GITHUB_TOKEN:?}"
[[ "$RUN_ID" =~ ^[0-9]+$ && "$ARTIFACT_ID" =~ ^[0-9]+$ ]] || { echo "RESULT: bad run or artifact number"; exit 1; }
API=https://api.github.com/repos/willyros01/marker/actions
H=(-H "Authorization: Bearer $GITHUB_TOKEN" -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28")
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

echo "--- 1. Check where the app comes from"
curl -fsSL --retry 3 "${H[@]}" "$API/runs/$RUN_ID" -o "$TMP/run.json"
curl -fsSL --retry 3 "${H[@]}" "$API/artifacts/$ARTIFACT_ID" -o "$TMP/art.json"
node - "$TMP/run.json" "$TMP/art.json" "$RUN_ID" <<'JS'
const [run, art] = [2, 3].map((i) => JSON.parse(require("fs").readFileSync(process.argv[i], "utf8")));
const id = Number(process.argv[4]);
if (run.path !== ".github/workflows/console-adhoc.yml" || !["main", "console-build"].includes(run.head_branch) || run.repository.full_name !== "willyros01/marker")
  throw Error("RESULT: not a Console Ad Hoc run of willyros01/marker");
if (art.name !== "console-ipa" || art.expired || !art.workflow_run || art.workflow_run.id !== id) throw Error("RESULT: the artifact is not this run's app");
console.log("PASS: run", id, "commit", run.head_sha.slice(0, 7));
JS

# Which Mac built it (Willy, 4 Dec 2026): the Xcode 27 build goes to /console/,
# a build from GitHub's ordinary Mac to its own place, /console-regular/.
curl -fsSL --retry 3 "${H[@]}" "$API/runs/$RUN_ID/jobs" -o "$TMP/jobs.json"
D="$(node -e 'const j=JSON.parse(require("fs").readFileSync(process.argv[1],"utf8")).jobs.find((x)=>x.name==="build");
  process.stdout.write(j && (j.labels||[]).includes("xcode-27") ? "console" : "console-regular")' "$TMP/jobs.json")"
echo "PASS: goes to /$D/"

echo "--- 2. Download and check the signed app"
curl -fsSL --retry 3 "${H[@]}" "$API/artifacts/$ARTIFACT_ID/zip" -o "$TMP/a.zip"
unzip -q "$TMP/a.zip" -d "$TMP/a"
node - "$TMP/a" "$RUN_ID" <<'JS'
const fs = require("fs"), crypto = require("crypto"), dir = process.argv[2];
const r = JSON.parse(fs.readFileSync(dir + "/console-build.json", "utf8"));
const sha = crypto.createHash("sha256").update(fs.readFileSync(dir + "/Console.ipa")).digest("hex");
if (r.sha256 !== sha) throw Error("RESULT: the app does not match its build report");
if (r.bundle_id !== "io.github.willyros01.console" || !/^\d+\.\d+\.\d+$/.test(r.version) || !/^\d+$/.test(String(r.build))) throw Error("RESULT: build report incomplete");
if (Number(r.run_id) !== Number(process.argv[3])) throw Error("RESULT: build report is from another run");
console.log(`PASS: Console ${r.version} build ${r.build}, signed for ${r.devices} devices until ${r.expires.slice(0, 10)}`);
JS

echo "--- 3. Put it on the site"
mkdir -p "$D"
export D
TITLE="Console"; [ "$D" = console ] || TITLE="Console (ordinary Mac build)"
cp "$TMP/a/Console.ipa" "$D/Console.ipa"
cp "$TMP/a/console-build.json" "$D/build.json"
V="$(node -p 'require("./"+process.env.D+"/build.json").version')"; B="$(node -p 'require("./"+process.env.D+"/build.json").build')"
EXP="$(node -p 'require("./"+process.env.D+"/build.json").expires.slice(0,10)')"
cat > "$D/manifest.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>items</key>
  <array>
    <dict>
      <key>assets</key>
      <array>
        <dict>
          <key>kind</key><string>software-package</string>
          <key>url</key><string>https://www.cuberoot-systems.com/$D/Console.ipa?b=$B</string>
        </dict>
      </array>
      <key>metadata</key>
      <dict>
        <key>bundle-identifier</key><string>io.github.willyros01.console</string>
        <key>bundle-version</key><string>$V</string>
        <key>kind</key><string>software</string>
        <key>title</key><string>Console</string>
      </dict>
    </dict>
  </array>
</dict>
</plist>
PLIST
cat > "$D/index.html" <<HTML
<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Console</title>
<style>
body{font-family:-apple-system,system-ui,sans-serif;font-size:26px;line-height:1.4;margin:24px;color:#111;max-width:640px}
h1{font-size:36px;margin:0 0 18px}
a.btn{display:block;text-align:center;font-size:30px;font-weight:700;padding:24px;border-radius:14px;background:#1f6fb2;color:#fff;text-decoration:none;margin:24px 0}
p{margin:0 0 18px}
</style></head><body>
<h1>$TITLE</h1>
<p>Willy's own app. It installs only on his registered iPhone and iPad.</p>
<a class="btn" href="itms-services://?action=download-manifest&amp;url=https://www.cuberoot-systems.com/$D/manifest.plist">Install Console</a>
<p>Version $V, build $B. Works until $EXP.</p>
<p>Open this page in Safari on the iPhone or iPad.</p>
</body></html>
HTML
grep -qx "Disallow: /$D/" robots.txt || printf 'Disallow: /%s/\n' "$D" >> robots.txt
git add "$D" robots.txt
if git diff --cached --quiet; then echo "RESULT: this build is already published"; exit 0; fi
git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
  commit -q -m "Publish Console $V build $B to /$D/ (Ad Hoc, Willy's devices only)"
pushed=0
for i in 1 2 3; do if git pull -q --rebase origin main && git push -q origin HEAD:main; then pushed=1; break; fi; sleep 5; done
[ "$pushed" = 1 ] || { echo "RESULT: could not save to the site — nothing published"; exit 1; }
echo "RESULT: success — Console $V build $B published at https://www.cuberoot-systems.com/$D/"
