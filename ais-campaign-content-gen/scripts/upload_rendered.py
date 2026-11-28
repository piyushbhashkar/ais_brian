import base64, glob, json, os, sys, urllib.request, concurrent.futures as cf

U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
import subprocess
TOKEN = json.loads(subprocess.check_output(["databricks","auth","token","--profile","fevm-nbo","-o","json"]))["access_token"]
SUFFIX = {"TH": "th", "EN": "en", "BI": "bilingual"}


def req(method, path, body=None):
    r = urllib.request.Request(U + path, method=method, data=None if body is None else json.dumps(body).encode(),
                               headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(r, timeout=300) as f:
        return json.loads(f.read())


for brief_id, d in zip(sys.argv[1::2], sys.argv[2::2]):
    by_stem = {c["file_stem"]: c["creative_id"] for c in req("GET", f"/api/plans/{brief_id}")["creatives"]}
    files = sorted(glob.glob(os.path.join(d, "*.png")))

    def one(f):
        stem, lang = os.path.basename(f)[:-4].rsplit("_", 1)
        body = {"language": SUFFIX[lang], "png_base64": base64.b64encode(open(f, "rb").read()).decode()}
        return req("POST", f"/api/creatives/{by_stem[stem]}/render", body)["path"]

    with cf.ThreadPoolExecutor(1) as ex:
        paths = list(ex.map(one, files))
    print(brief_id, "uploaded", len(paths), "distinct", len(set(paths)), "e.g.", paths[0])
