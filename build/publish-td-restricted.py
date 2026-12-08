"""Publish only encrypted, verified TD archives as GitHub release assets."""
import base64, hashlib, json, os, pathlib, subprocess, tempfile, zipfile
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE="https://api.github.com/repos/willyros01/transport-desk"
NAMES={f"{p}-{r}" for p in ("td-notarized-mac","td-installer-windows-latest","td-installer-ubuntu-24.04","td-installer-ubuntu-24.04-arm") for r in ("server","client","simulator","owner")}
def require(ok, message):
    if not ok: raise RuntimeError(message)
def encrypt(public, content, name):
    key=AESGCM.generate_key(bit_length=256)
    iv=os.urandom(12)
    wrapped=public.encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    return wrapped+iv+AESGCM(key).encrypt(iv,content,name.encode())
def main():
    keyfile=pathlib.Path("vault/td-download-public.json")
    if not keyfile.exists():
        print("Pending: activate Restricted Downloads in Cuberoot admin once.")
        return
    keyinfo=json.loads(keyfile.read_text())
    public=serialization.load_der_public_key(base64.b64decode(keyinfo["spki"],validate=True))
    require(public.key_size==3072,"Invalid public key")
    run_id=int(os.environ["TD_RUN_ID"])
    session=requests.Session()
    session.headers.update({"Authorization":"Bearer "+os.environ["GH_TOKEN"],"Accept":"application/vnd.github+json"})
    def get(path):
        r=session.get(BASE+path,timeout=45);r.raise_for_status();return r.json()
    run=get(f"/actions/runs/{run_id}")
    require(run["conclusion"]=="success" and run["head_branch"]=="td-native-0.5" and run["path"].split("@")[0]==".github/workflows/td-desktop.yml","Unverified source run")
    jobs=get(f"/actions/runs/{run_id}/jobs?per_page=100")
    require(0<jobs["total_count"]<=100 and all(j["conclusion"] in ("success","skipped") for j in jobs["jobs"]),"Incomplete jobs")
    listing=get(f"/actions/runs/{run_id}/artifacts?per_page=100")
    selected=[a for a in listing["artifacts"] if a["name"] in NAMES]
    require(len(selected)==16 and {a["name"] for a in selected}==NAMES,"Missing or duplicate archives")
    tag=f"td-restricted-{run_id}-{hashlib.sha256(base64.b64decode(keyinfo['spki'])).hexdigest()[:16]}"
    repo=os.environ["GITHUB_REPOSITORY"]
    def gh(*args):
        return subprocess.run(["gh",*args,"--repo",repo],check=True)
    exists=subprocess.run(["gh","release","view",tag,"--repo",repo],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    require(exists.returncode!=0,"Release already exists; refusing overwrite")
    with tempfile.TemporaryDirectory() as tmp:
        path=pathlib.Path(tmp)
        manifest={"run":run_id,"head":run["head_sha"],"files":[]}
        for a in sorted(selected,key=lambda a:a["name"]):
            require(not a["expired"] and a["workflow_run"]["id"]==run_id and a["workflow_run"]["head_sha"]==run["head_sha"],"Artifact provenance mismatch")
            name=a["name"]+".zip"
            r=session.get(f"{BASE}/actions/artifacts/{a['id']}/zip",timeout=180);r.raise_for_status()
            content=r.content
            sha=hashlib.sha256(content).hexdigest()
            require(a["digest"]=="sha256:"+sha and len(content)==a["size_in_bytes"],"Artifact checksum mismatch")
            import io
            with zipfile.ZipFile(io.BytesIO(content)) as z: require(z.namelist() and z.testzip() is None,"Corrupt ZIP")
            enc=encrypt(public,content,name)
            (path/(name+".enc")).write_bytes(enc)
            manifest["files"].append({"name":name,"sha256":sha,"bytes":len(content),"encryptedSha256":hashlib.sha256(enc).hexdigest()})
            print("Verified and encrypted "+name,flush=True)
        (path/"manifest.json").write_text(json.dumps(manifest))
        gh("release","create",tag,"--draft","--title",f"Transport Desk restricted {run_id}","--notes","Encrypted installers only. Unlock Cuberoot Admin to decrypt.")
        gh("release","upload",tag,*[str(p) for p in path.iterdir()])
        gh("release","edit",tag,"--draft=false","--latest=false")
        print("Published all sixteen encrypted installers.")
if __name__=="__main__":main()
