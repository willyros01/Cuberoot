import hashlib, json, os, pathlib, tempfile, zipfile
import requests

BASE = "https://api.github.com/repos/willyros01/transport-desk"
DRIVE = "https://www.googleapis.com/drive/v3"
FOLDER = "1cCbwBicGX2r06NJDF86mw5eSMZHWyko1"
ROLES = ("server", "client", "simulator", "owner")
PREFIXES = ("td-notarized-mac", "td-installer-windows-latest",
            "td-installer-ubuntu-24.04", "td-installer-ubuntu-24.04-arm")
NAMES = {f"{prefix}-{role}" for prefix in PREFIXES for role in ROLES}

def checked(r):
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code} from {r.url.split('?')[0].split('/upload/')[0]}") 
    return r

def select(run, artifacts, run_id):
    assert run["id"] == run_id and run["conclusion"] == "success"
    assert run["head_branch"] == "td-native-0.5"
    assert run["path"].split("@")[0] == ".github/workflows/td-desktop.yml"
    selected = [a for a in artifacts if a["name"] in NAMES]
    assert len(selected) == len(NAMES) and {a["name"] for a in selected} == NAMES
    for a in selected:
        assert not a["expired"] and a["digest"].startswith("sha256:")
        assert a["workflow_run"]["id"] == run_id
        assert a["workflow_run"]["head_sha"] == run["head_sha"]
    return sorted(selected, key=lambda a:a["name"])

def main():
    raw = os.environ.get("TD_DRIVE_OAUTH", "")
    if not raw:
        raise SystemExit("Missing TD_DRIVE_OAUTH repository secret. No files changed.")
    cfg = json.loads(raw)
    auth = checked(requests.post("https://oauth2.googleapis.com/token", data={
        "client_id":cfg["client_id"], "client_secret":cfg["client_secret"],
        "refresh_token":cfg["refresh_token"], "grant_type":"refresh_token"}, timeout=30)).json()
    drive = requests.Session()
    drive.headers["Authorization"] = "Bearer " + auth["access_token"]
    gh = requests.Session()
    gh.headers.update({"Authorization":"Bearer "+os.environ["GITHUB_TOKEN"],
                       "Accept":"application/vnd.github+json"})
    def get(url, **params):
        return checked(drive.get(url, params=params, timeout=30)).json()
    def private(file_id):
        perms = get(f"{DRIVE}/files/{file_id}/permissions", fields="permissions(type,role),nextPageToken")
        assert not perms.get("nextPageToken")
        assert perms["permissions"] and all(p["type"]=="user" and p["role"]=="owner" for p in perms["permissions"]), "Destination not owner-only"
    private(FOLDER)
    folder = get(f"{DRIVE}/files/{FOLDER}", fields="id,mimeType,trashed")
    assert folder["mimeType"] == "application/vnd.google-apps.folder" and not folder.get("trashed")
    run_id = int(os.environ["TD_RUN_ID"])
    run = checked(gh.get(f"{BASE}/actions/runs/{run_id}", timeout=30)).json()
    artifacts = checked(gh.get(f"{BASE}/actions/runs/{run_id}/artifacts", params={"per_page":100}, timeout=30)).json()
    assert artifacts["total_count"] <= 100
    selected = select(run, artifacts["artifacts"], run_id)
    jobs = checked(gh.get(f"{BASE}/actions/runs/{run_id}/jobs", params={"per_page":100}, timeout=30)).json()
    assert 0 < jobs["total_count"] <= 100 and all(j["conclusion"] in ("success","skipped") for j in jobs["jobs"])
    def upload(path, name, sha, md5):
        result = get(f"{DRIVE}/files", q=f"'{FOLDER}' in parents and trashed = false and name = '{name}'", fields="files(id,name,size,sha256Checksum,md5Checksum),nextPageToken")
        assert not result.get("nextPageToken")
        files = result["files"]
        if files:
            assert len(files)==1 and files[0].get("md5Checksum")==md5 and int(files[0]["size"])==path.stat().st_size, "Existing file conflicts; refusing overwrite"
            private(files[0]["id"])
            print(f"Already verified: {name}", flush=True)
            return
        response = checked(drive.post("https://www.googleapis.com/upload/drive/v3/files", params={"uploadType":"resumable","fields":"id,size,md5Checksum,sha256Checksum"}, json={"name":name,"parents":[FOLDER]}, headers={"X-Upload-Content-Type":"application/zip","X-Upload-Content-Length":str(path.stat().st_size)}, timeout=30))
        location = response.headers["Location"]
        with path.open("rb") as src:
            for offset in range(0, path.stat().st_size, 8*1024*1024):
                chunk = src.read(8*1024*1024)
                response = drive.put(location, data=chunk, headers={"Content-Length":str(len(chunk)),"Content-Range":f"bytes {offset}-{offset+len(chunk)-1}/{path.stat().st_size}"}, timeout=120, allow_redirects=False)
                if offset+len(chunk)<path.stat().st_size:
                    assert response.status_code==308 and response.headers.get("Range")==f"bytes=0-{offset+len(chunk)-1}"
                else:
                    info=checked(response).json()
                    assert int(info["size"])==path.stat().st_size and info["md5Checksum"]==md5
                    if info.get("sha256Checksum"): assert info["sha256Checksum"]==sha
                    private(info["id"])
        print(f"Uploaded and verified: {name}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        for a in selected:
            name = a["name"]+".zip"
            path = pathlib.Path(tmp)/name
            sha, md5 = hashlib.sha256(), hashlib.md5()
            with checked(gh.get(f"{BASE}/actions/artifacts/{a['id']}/zip", stream=True, timeout=120)) as r, path.open("wb") as f:
                for chunk in r.iter_content(1024*1024):
                    f.write(chunk); sha.update(chunk); md5.update(chunk)
            assert "sha256:"+sha.hexdigest()==a["digest"] and path.stat().st_size==a["size_in_bytes"]
            with zipfile.ZipFile(path) as z:
                assert z.namelist() and z.testzip() is None
            upload(path, name, sha.hexdigest(), md5.hexdigest())
            path.unlink()
    print("All 16 exact installer archives verified in restricted Drive.", flush=True)

if __name__ == "__main__":
    main()
