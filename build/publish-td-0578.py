"""Publish verified TD 0.5.7.8 packages and manuals to Restricted Downloads.
Each Linux architecture has a distinct hash-bound installer script; its canonical
local filename is restored by the restricted download UI. Publication uses
only encrypted assets on the existing catalog branch."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
import time
import urllib.request
import zipfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

API = "https://api.github.com/repos/willyros01/transport-desk"
DESKTOP_RUN = int(os.environ["TD_0578_DESKTOP_RUN"])
MAC_RUN = int(os.environ["TD_0578_MAC_RUN"])
MAC_HEAD = os.environ["TD_0578_MAC_HEAD"]
LINUX_RUN = int(os.environ["TD_0578_LINUX_RUN"])
HEAD = os.environ["TD_0578_ACCEPTED_HEAD"]
LINUX_HEAD = HEAD
ACCEPTANCE_RUN = int(os.environ["TD_0578_ACCEPTANCE_RUN"])
ACCEPTANCE_HEAD = os.environ["TD_0578_ACCEPTANCE_HEAD"]
MANUAL_NAME = "TD-Complete-Installation-and-Operations-0.5.7.8.pdf"
VERSION = "0.5.7.8"
PACKAGE_VERSION = "0.5.7+8"
CATALOG_RUN = 48081960917
ROLES = ("server", "client", "simulator", "owner")
MAC = "td-notarized-mac"
WIN = "td-installer-windows-latest"
LINUX = {"ubuntu-24.04": "amd64", "ubuntu-24.04-arm": "arm64"}
PART_SIZE = 32 * 1024 * 1024
INSTALLER = ("Install-Transport-Desk.desktop", "install-transport-desk.sh")


def sha(content):
    return hashlib.sha256(content).hexdigest()


def command(*args):
    subprocess.run(args, check=True)


def fetch(path):
    request = urllib.request.Request(
        API + path,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    with urllib.request.urlopen(request, timeout=240) as response:
        return response.read()


def fetch_json(path):
    return json.loads(fetch(path))


def passed(run_id, branch):
    run = fetch_json(f"/actions/runs/{run_id}")
    assert run["head_branch"] == branch, f"Unexpected branch for {run_id}"
    assert run["status"] == "completed" and run["conclusion"] == "success", f"Run {run_id} did not pass"
    return run


def artifact_catalog(run_id, expected_head):
    run = {LINUX_RUN: verified_linux_run, DESKTOP_RUN: verified_desktop_run, MAC_RUN: verified_mac_run}[run_id]()
    assert run["head_sha"] == expected_head, f"Run {run_id} does not match accepted source"
    artifacts = fetch_json(f"/actions/runs/{run_id}/artifacts?per_page=100")["artifacts"]
    result = {}
    # A re-run of a failed job keeps the artifacts of the earlier attempt, so a name can appear
    # twice. The newest artifact of each name comes from the attempt that passed; the re-run
    # validates its own set together, so the newest of each name is the set to publish.
    for artifact in sorted(artifacts, key=lambda item: item["created_at"]):
        assert artifact["workflow_run"]["id"] == run_id and artifact["workflow_run"]["head_sha"] == expected_head
        if not artifact["expired"]:
            result[artifact["name"]] = artifact
    return result


def archive(artifact):
    data = fetch(f'/actions/artifacts/{artifact["id"]}/zip')
    assert len(data) == artifact["size_in_bytes"] and "sha256:" + sha(data) == artifact["digest"]
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        assert source.namelist() and source.testzip() is None, f'Invalid ZIP {artifact["name"]}'
    return data


def wrap(source, member):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as wrapper:
        wrapper.writestr(PurePosixPath(member).name, source.read(member))
    return out.getvalue()


def verify_deb(source, member, arch):
    with tempfile.NamedTemporaryFile(suffix=".deb") as candidate:
        candidate.write(source.read(member))
        candidate.flush()
        for field, value in {"Version": PACKAGE_VERSION, "Architecture": arch}.items():
            actual = subprocess.check_output(["dpkg-deb", "-f", candidate.name, field], text=True).strip()
            assert actual == value, f"Unexpected {field} in {member}: {actual}"


def encrypt(public, content, name):
    key = AESGCM.generate_key(bit_length=256)
    iv = os.urandom(12)
    wrapped = public.encrypt(key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    return wrapped + iv + AESGCM(key).encrypt(iv, content, name.encode())


def replace_file(entries, public, name, content, source_run):
    data = encrypt(public, content, name)
    assert len(data) == len(content) + 412
    parts = []
    for number, offset in enumerate(range(0, len(data), PART_SIZE)):
        part = f"{name}.{source_run}.enc.part{number:03d}"
        chunk = data[offset:offset + PART_SIZE]
        Path(part).write_bytes(chunk)
        command("git", "add", "--", part)
        parts.append({"path": part, "bytes": len(chunk), "sha256": sha(chunk)})
    old = entries.get(name, {"parts": []})
    for part in old["parts"]:
        if part["path"] not in {new["path"] for new in parts}:
            command("git", "rm", "--cached", "--", part["path"])
    entries[name] = {
        "name": name, "version": VERSION, "sourceRun": source_run, "bytes": len(content),
        "sha256": sha(content), "encryptedSha256": sha(data), "parts": parts,
    }
    print(f"Verified and encrypted {name}", flush=True)


def add_manuals(entries, public, desktop):
    data = archive(desktop[f"td-manuals-{VERSION}"])
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        members = [member for member in source.namelist() if member.endswith(".pdf")]
        names = [PurePosixPath(member).name for member in members]
        assert len(names) == len(set(names)) == 5 and MANUAL_NAME in names
        assert all(VERSION in name for name in names)
        for name in list(entries):
            if name.endswith(".pdf") and name not in names:
                old = entries.pop(name)
                for part in old["parts"]:
                    command("git", "rm", "--cached", "--", part["path"])
        for member, name in zip(members, names):
            content = source.read(member)
            assert content.startswith(b"%PDF-") and b"%%EOF" in content[-2048:]
            replace_file(entries, public, name, content, DESKTOP_RUN)


def verified_linux_run():
    run = fetch_json(f"/actions/runs/{LINUX_RUN}")
    assert run["head_branch"] == "td-0578-release-candidate" and run["head_sha"] == HEAD
    assert run["status"] == "completed" and run["conclusion"] in ("success", "failure")
    jobs = fetch_json(f"/actions/runs/{LINUX_RUN}/jobs?per_page=100")["jobs"]
    expected = {
        "linux (ubuntu-24.04)": "success",
        "linux (ubuntu-24.04-arm)": "success",
        "Full lab run on macOS exported as a complete backup and an Owner backup (migration source)": "success",
        "Ubuntu 24.04 AMD64 GNOME Files - fresh install by Run as a Program, Mac backup restored and used from another machine": "success",
        "Ubuntu 24.04 ARM64 KDE Dolphin - fresh install by the Install launcher, Mac backup restored and used from another machine": "success",
        "Ubuntu 24.04 AMD64 XFCE like the Oracle VM - upgrade from 0.5.7.6 by the Install launcher with data kept, Mac backup restored and used from another machine": run["conclusion"],
    }
    assert len(jobs) == len(expected)
    assert {j["name"]: j["conclusion"] for j in jobs} == expected
    assert all(j["status"] == "completed" for j in jobs)
    # The only allowable failure is the superseded XFCE test. A separate
    # successful installed acceptance over the original immutable packages is mandatory.
    acceptance = passed(ACCEPTANCE_RUN, "td-0578-linux-acceptance")
    assert acceptance["head_sha"] == ACCEPTANCE_HEAD
    assert acceptance["path"].split("@")[0] == ".github/workflows/td-linux-reacceptance.yml"
    jobs = fetch_json(f"/actions/runs/{ACCEPTANCE_RUN}/jobs?per_page=100")["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["name"] == "Ubuntu 24.04 AMD64 XFCE - upgrade, managed lifecycle, restored Mac backup"
    assert jobs[0]["status"] == "completed" and jobs[0]["conclusion"] == "success"
    comparison = fetch_json(f"/compare/{HEAD}...{ACCEPTANCE_HEAD}")
    assert comparison["status"] == "ahead" and comparison["behind_by"] == 0
    assert comparison["merge_base_commit"]["sha"] == HEAD
    permitted = {
        ".github/workflows/td-linux.yml",
        ".github/workflows/td-linux-reacceptance.yml",
        "td-native/test-0576-linux-installed.cjs",
        "td-native/RELEASE-0578-STATUS.md",
    }
    assert {f["filename"] for f in comparison["files"]} == permitted
    assert all(f["status"] in ("modified", "added") for f in comparison["files"])
    return run


def verified_desktop_run():
    run = fetch_json(f"/actions/runs/{DESKTOP_RUN}")
    assert run["head_branch"] == "td-0578-release-candidate" and run["head_sha"] == HEAD
    assert run["status"] == "completed" and run["conclusion"] == "cancelled"
    jobs = fetch_json(f"/actions/runs/{DESKTOP_RUN}/jobs?per_page=100")["jobs"]
    expected = {
        "F-004 network recovery (ubuntu-24.04)": "success",
        "F-004 network recovery (windows-latest)": "success",
        "linux_amd64": "success",
        "windows": "success",
        "mac_universal": "cancelled",
    }
    assert len(jobs) == len(expected)
    assert {j["name"]: j["conclusion"] for j in jobs} == expected
    assert all(j["status"] == "completed" for j in jobs)
    return run


def verified_mac_run():
    run = passed(MAC_RUN, "td-0578-mac-recovery")
    assert run["head_sha"] == MAC_HEAD
    assert run["path"].split("@")[0] == ".github/workflows/td-mac-recovery.yml"
    jobs = fetch_json(f"/actions/runs/{MAC_RUN}/jobs?per_page=100")["jobs"]
    assert len(jobs) == 1 and jobs[0]["name"] == "mac_universal"
    assert jobs[0]["status"] == "completed" and jobs[0]["conclusion"] == "success"
    steps = {step["name"]: step["conclusion"] for step in jobs[0]["steps"]}
    assert steps["Verify exact previously accepted package source and architecture"] == "success"
    assert steps["Install notarized universal candidates and validate together"] == "success"
    comparison = fetch_json(f"/compare/{ACCEPTANCE_HEAD}...{MAC_HEAD}")
    assert comparison["status"] == "ahead" and comparison["behind_by"] == 0
    assert comparison["merge_base_commit"]["sha"] == ACCEPTANCE_HEAD
    permitted = {".github/workflows/td-desktop.yml", ".github/workflows/td-mac-recovery.yml", "td-native/RELEASE-0578-STATUS.md"}
    assert {f["filename"] for f in comparison["files"]} == permitted
    assert all(f["status"] in ("modified", "added") for f in comparison["files"])
    workflow = fetch_json(f"/contents/.github/workflows/td-mac-recovery.yml?ref={MAC_HEAD}")
    source = base64.b64decode(workflow["content"]).decode()
    assert "runs-on: xcode-27" in source and f"ref: {HEAD}" in source
    return run


def verify_sources():
    verified_desktop_run()
    verified_linux_run()
    verified_mac_run()
    print("Windows, Linux and recovered Mac native packages verified on identical accepted source; corrected XFCE installed acceptance passed.", flush=True)


def checkpoint(stage, description):
    command("git", "commit", "-m", description)
    command("git", "push", "origin", f"HEAD:refs/heads/{stage}")


def verify_published_catalog(repo, target, manifest):
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    remote = subprocess.check_output(["git", "ls-remote", "origin", "refs/heads/" + target], text=True).split()[0]
    assert commit == remote, "Published catalog ref differs"
    base = f"https://raw.githubusercontent.com/{repo}/{commit}/"
    def read(name):
        from urllib.parse import quote
        for attempt in range(4):
            try:
                with urllib.request.urlopen(base + quote(name), timeout=240) as response:
                    return response.read()
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(5 * (attempt+1))
    assert json.loads(read("manifest.json")) == manifest
    for entry in manifest["files"]:
        if entry.get("version") != VERSION:
            continue
        total = hashlib.sha256()
        for part in entry["parts"]:
            data = read(part["path"])
            assert len(data) == part["bytes"] and sha(data) == part["sha256"], part["path"]
            total.update(data)
        assert total.hexdigest() == entry["encryptedSha256"], entry["name"]
        print("Verified published encrypted bytes and SHA-256:", entry["name"], flush=True)


def main():
    encoded = json.loads(Path("vault/td-download-public.json").read_text())["spki"]
    der = base64.b64decode(encoded, validate=True)
    public = serialization.load_der_public_key(der)
    assert public.key_size == 3072
    target = f"td-downloads-{CATALOG_RUN}-{sha(der)[:16]}"
    stage = f'td-0578-publish-stage-{os.environ["GITHUB_RUN_ID"]}-{os.environ["GITHUB_RUN_ATTEMPT"]}'
    verify_sources()
    desktop = artifact_catalog(DESKTOP_RUN, HEAD)
    linux = artifact_catalog(LINUX_RUN, LINUX_HEAD)
    mac = artifact_catalog(MAC_RUN, MAC_HEAD)
    repo = os.environ["GITHUB_REPOSITORY"]
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory:
        os.chdir(directory)
        command("git", "init", "-b", stage)
        command("git", "config", "user.name", "github-actions[bot]")
        command("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        command("git", "remote", "add", "origin", f"https://github.com/{repo}.git")
        command("gh", "auth", "setup-git")
        command("git", "fetch", "--depth=1", "--filter=blob:none", "origin", target)
        command("git", "reset", "--mixed", "FETCH_HEAD")
        original = subprocess.check_output(["git", "show", "HEAD:manifest.json"])
        manifest = json.loads(original)
        assert manifest["run"] == CATALOG_RUN
        entries = {entry["name"]: entry for entry in manifest["files"]}
        assert len(entries) == len(manifest["files"])
        desktop_wanted = {f"{prefix}-{role}.zip" for prefix in [MAC, WIN] for role in ROLES}
        linux_wanted = {f"TD-{role.capitalize()}_{PACKAGE_VERSION}_{arch}.deb" for arch in LINUX.values() for role in ROLES} | {"Install-Transport-Desk.desktop"} | {f"install-transport-desk-{arch}.sh" for arch in LINUX.values()}
        old_linux = {f"td-installer-{name}-{role}.zip" for name in LINUX for role in ROLES}
        old_linux |= {name for name in entries if name.startswith("TD-") and name.endswith(".deb") and name not in linux_wanted}
        old_linux.add("install-transport-desk.sh")
        wanted = desktop_wanted | linux_wanted
        assert desktop_wanted <= entries.keys()
        if wanted <= entries.keys() and all(entries[name].get("version") == VERSION and entries[name].get("sourceRun") == (MAC_RUN if name.startswith(MAC) else DESKTOP_RUN if name.startswith(WIN) else LINUX_RUN) for name in wanted) and not (old_linux & entries.keys()) and len([name for name in entries if name.endswith(".pdf") and entries[name].get("version") == VERSION and entries[name].get("sourceRun") == DESKTOP_RUN]) == 5:
            print("All sixteen installers, architecture-specific Linux installers and five manuals already show version 0.5.7.8.")
            verify_published_catalog(repo, target, manifest)
            return
        unchanged = {name: entry for name, entry in entries.items() if name not in wanted and name not in old_linux}

        for prefix in (MAC, WIN):
            for role in ROLES:
                key = f"{prefix}-{role}"
                data = archive((mac if prefix == MAC else desktop)[key])
                with zipfile.ZipFile(io.BytesIO(data)) as source:
                    if prefix == MAC:
                        reports = [name for name in source.namelist() if PurePosixPath(name).name == "notary.json"]
                        disks = [name for name in source.namelist() if name.endswith(".dmg")]
                        assert len(reports) == len(disks) == 1 and json.loads(source.read(reports[0]))["status"] == "Accepted"
                    else:
                        expected = f"TD-{role.capitalize()}_{PACKAGE_VERSION}_x64-setup.exe"
                        assert [PurePosixPath(name).name for name in source.namelist() if name.endswith(".exe")] == [expected]
                replace_file(entries, public, key + ".zip", data, MAC_RUN if prefix == MAC else DESKTOP_RUN)
                checkpoint(stage, f"Stage encrypted {key} {VERSION}")

        package_hashes = {}
        for runner, architecture in LINUX.items():
            prefix = f"td-linux-{VERSION}-{runner}"
            for variant, roles in (("customer", ROLES[:3]), ("owner", ROLES[3:])):
                data = archive(linux[f"{prefix}-{variant}"])
                with zipfile.ZipFile(io.BytesIO(data)) as source:
                    packages = [name for name in source.namelist() if name.endswith(".deb")]
                    assert len(packages) == len(roles)
                    for role in roles:
                        candidates = [name for name in packages if variant == "owner" or role in PurePosixPath(name).parts[:-1]]
                        assert len(candidates) == 1, f"Missing {runner} {role} installer"
                        member = candidates[0]
                        verify_deb(source, member, architecture)
                        name = f"TD-{role.capitalize()}_{PACKAGE_VERSION}_{architecture}.deb"
                        assert PurePosixPath(member).name == name, f"Unexpected package name {member}"
                        content = source.read(member)
                        package_hashes[(architecture, role)] = sha(content)
                        replace_file(entries, public, name, content, LINUX_RUN)
                        checkpoint(stage, f"Stage encrypted {name}")

        launcher = None
        for runner, architecture in LINUX.items():
            data = archive(linux[f"td-linux-{VERSION}-installer-{runner}"])
            with zipfile.ZipFile(io.BytesIO(data)) as source:
                assert sorted(PurePosixPath(n).name for n in source.namelist()) == sorted(INSTALLER), source.namelist()
                for member in source.namelist():
                    name, content = PurePosixPath(member).name, source.read(member)
                    script = content.decode("utf-8")
                    assert "@VERSION@" not in script and "@PACKAGE_VERSION@" not in script and VERSION in script
                    if name.endswith(".sh"):
                        assert script.startswith("#!/bin/bash") and f"PACKAGE_VERSION='{PACKAGE_VERSION}'" in script
                        assert all(package_hashes[(architecture, role)] in script for role in ROLES), "Installer does not match native package hashes"
                        replace_file(entries, public, f"install-transport-desk-{architecture}.sh", content, LINUX_RUN)
                    elif launcher is None:
                        launcher = content
                        replace_file(entries, public, name, content, LINUX_RUN)
                    else:
                        assert launcher == content, "Architecture launchers differ"
                checkpoint(stage, f"Stage encrypted Linux installer {architecture} {VERSION}")

        # The 0.5.7.6 Linux zips are replaced by the packages and the installer above.
        for name in sorted(old_linux & entries.keys()):
            for part in entries.pop(name)["parts"]:
                command("git", "rm", "--cached", "--", part["path"])

        add_manuals(entries, public, desktop)
        assert {name: entry for name, entry in entries.items() if name not in wanted and not name.endswith(".pdf")} == {name: entry for name, entry in unchanged.items() if not name.endswith(".pdf")}
        assert all(entries[name]["version"] == VERSION for name in wanted)
        manifest["files"] = list(entries.values())
        manifest["head"] = HEAD
        manifest["linuxHead"] = LINUX_HEAD
        manifest["macWorkflowHead"] = MAC_HEAD
        manifest["macRun"] = MAC_RUN
        Path("manifest.json").write_text(json.dumps(manifest) + "\n")
        command("git", "add", "--", "manifest.json")
        checkpoint(stage, f"Publish all sixteen Transport Desk {VERSION} installers and the Linux installer")
        command("git", "push", "origin", f"HEAD:refs/heads/{target}")
        verify_published_catalog(repo, target, manifest)
        print(f"Published {VERSION} for Mac, Windows, Linux AMD64 and Linux ARM64.")
        command("git", "push", "origin", "--delete", stage)


if __name__ == "__main__":
    main()

