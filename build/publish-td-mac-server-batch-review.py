"""Replace only the Mac Server in the existing Restricted Downloads catalog."""
import base64
import io
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import subprocess
import tempfile
import zipfile

from cryptography.hazmat.primitives import serialization

publisher = runpy.run_path(str(Path(__file__).with_name("publish-td-0565.py")))
command = publisher["command"]
sha = publisher["sha"]
run_id = publisher["DESKTOP_RUN"]
head = publisher["HEAD"]
run = publisher["passed"](run_id, "td-0565-batch-review")
assert run["head_sha"] == head
artifacts = publisher["fetch_json"](f"/actions/runs/{run_id}/artifacts")["artifacts"]
artifact, = [item for item in artifacts if item["name"] == "td-0.5.6.5-mac-universal-server-button-batch-review" and not item["expired"]]
assert artifact["workflow_run"]["id"] == run_id and artifact["workflow_run"]["head_sha"] == head
data = publisher["archive"](artifact)
with zipfile.ZipFile(io.BytesIO(data)) as source:
    report, = [p for p in source.namelist() if PurePosixPath(p).name == "notary.json"]
    disk, = [p for p in source.namelist() if p.endswith(".dmg")]
    checksums, = [p for p in source.namelist() if PurePosixPath(p).name == "SHA256SUMS.txt"]
    assert json.loads(source.read(report))["status"] == "Accepted"
    checksum, filename = source.read(checksums).decode().strip().split(maxsplit=1)
    assert filename == PurePosixPath(disk).name and sha(source.read(disk)) == checksum

der = base64.b64decode(json.loads(Path("vault/td-download-public.json").read_text())["spki"], validate=True)
public = serialization.load_der_public_key(der)
assert public.key_size == 3072
catalog = publisher["CATALOG_RUN"]
target = f"td-downloads-{catalog}-{sha(der)[:16]}"
with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory:
    os.chdir(directory)
    command("git", "init")
    command("git", "config", "user.name", "github-actions[bot]")
    command("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    command("git", "remote", "add", "origin", f"https://github.com/{os.environ['GITHUB_REPOSITORY']}.git")
    command("gh", "auth", "setup-git")
    command("git", "fetch", "--depth=1", "--filter=blob:none", "origin", target)
    command("git", "reset", "--mixed", "FETCH_HEAD")
    manifest = json.loads(subprocess.check_output(["git", "show", "HEAD:manifest.json"]))
    assert manifest["run"] == catalog
    entries = {item["name"]: item for item in manifest["files"]}
    assert len(entries) == len(manifest["files"])
    name = "td-notarized-mac-server.zip"
    assert entries[name]["version"] == publisher["VERSION"]
    publisher["replace_file"](entries, public, name, data, run_id)
    manifest["files"] = list(entries.values())
    Path("manifest.json").write_text(json.dumps(manifest) + "\n")
    command("git", "add", "--", "manifest.json")
    command("git", "commit", "-m", "Replace only the 0.5.6.5 Mac Universal Server with the batch approval Review page build")
    command("git", "push", "origin", f"HEAD:refs/heads/{target}")
