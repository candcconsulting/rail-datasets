"""
Uploads the generated DALW synthetic LiDAR Cesium 3D Tiles (`3dtiles/`) to Bentley
Reality Management in DALW iTwin `d8d4d4c7-0682-4187-bbf0-b796d2bc91b0`.
"""
import concurrent.futures
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ITWIN_ID = "d8d4d4c7-0682-4187-bbf0-b796d2bc91b0"
ENV_PATH = Path(r"G:\development\candcsolutions\vite\apps\bim-checker\.env")
SCRIPT_DIR = Path(__file__).resolve().parent
TILES_DIR = SCRIPT_DIR / "3dtiles"
MANIFEST_PATH = SCRIPT_DIR / "seeded_defects_manifest.json"


def load_env(path: Path) -> dict:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def http_json(method: str, url: str, headers: dict, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode("utf-8")) if raw else {})
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} on {method} {url}: {err}") from e


def append_blob_path(container_sas_url: str, rel_path: str) -> str:
    parsed = urllib.parse.urlsplit(container_sas_url)
    base_path = parsed.path.rstrip("/")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, f"{base_path}/{rel_path.lstrip('/')}", parsed.query, parsed.fragment))


def put_blob(sas_url: str, data: bytes, content_type: str):
    req = urllib.request.Request(
        sas_url,
        data=data,
        headers={"x-ms-blob-type": "BlockBlob", "Content-Type": content_type, "Content-Length": str(len(data))},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.status


def main():
    env = load_env(ENV_PATH)
    form = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": env["VITE_BIM_CHECK_SERVICE"],
        "client_secret": env["VITE_BIM_CHECK_SERVICE_SECRET"],
        "scope": "itwin-platform",
    }).encode("utf-8")
    tok = json.loads(urllib.request.urlopen(urllib.request.Request(
        "https://ims.bentley.com/connect/token",
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    ), timeout=30).read().decode("utf-8"))["access_token"]

    headers = {
        "Authorization": f"Bearer {tok}",
        "Accept": "application/vnd.bentley.itwin-platform.v1+json",
        "Content-Type": "application/json",
    }

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    display_name = "DALW Synthetic LiDAR Point Cloud (v03)"

    _, rd_list = http_json("GET", f"https://api.bentley.com/reality-management/reality-data?iTwinId={ITWIN_ID}", headers)
    existing = next((r for r in rd_list.get("realityData", []) if r.get("displayName") == display_name), None)
    if existing:
        rd_id = existing["id"]
        print(f"Reusing existing Reality Data: {rd_id}")
    else:
        _, created = http_json("POST", "https://api.bentley.com/reality-management/reality-data", headers, {
            "iTwinId": ITWIN_ID,
            "displayName": display_name,
            "type": "Cesium3DTiles",
            "classification": "Model",
            "rootDocument": "tileset.json",
            "description": f"Synthetic LiDAR simulation ({manifest['pointCount']:,} pts) from DALW v03 IFC4X3 models with 5 seeded SF-032 test defects.",
            "extent": manifest["extent"],
        })
        rd_id = created["realityData"]["id"]
        print(f"Created Reality Data {display_name}: {rd_id}")

    _, wa = http_json("GET", f"https://api.bentley.com/reality-management/reality-data/{rd_id}/writeaccess?iTwinId={ITWIN_ID}", headers)
    sas = wa["_links"]["containerUrl"]["href"]

    files = [TILES_DIR / "tileset.json"] + sorted((TILES_DIR / "tiles").glob("*.pnts"))
    print(f"Uploading {len(files)} files to DALW Reality Data container...")

    def upload_one(fp: Path):
        rel = fp.relative_to(TILES_DIR).as_posix()
        ct = "application/json" if fp.suffix == ".json" else "application/octet-stream"
        put_blob(append_blob_path(sas, rel), fp.read_bytes(), ct)
        return rel

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        done = list(ex.map(upload_one, files))
    print(f"SUCCESS: Uploaded {len(done)} files to Reality Data {rd_id} in iTwin {ITWIN_ID}!")


if __name__ == "__main__":
    main()
