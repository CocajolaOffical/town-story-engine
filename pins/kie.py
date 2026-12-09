"""Talk to Kie.ai (one account, one wallet, many AI models) straight from Python, so nobody clicks around a website.

    from pins.kie import Kie
    k = Kie(ledger="pins/clips/my_video/cost.json", max_usd=5)
    url  = k.upload("pins/clips/my_video/chars/boy.png")             # local file -> temporary public URL (24 h)
    task = k.create("nano-banana-2-1", {"prompt": "...", "image_input": [url], "aspect_ratio": "9:16"},
                    est_usd=0.02, label="pin c1_0")
    urls = k.wait(task)                                                 # polls until done -> result URLs
    k.download(urls[0], "pins/clips/my_video/pins/c1_0.png")

    python pins/kie.py credits                                          # your remaining credits (checks the key works)

Endpoints (from docs.kie.ai, Dec 2026):
    POST https://api.kie.ai/api/v1/jobs/createTask          {"model": ..., "input": {...}}  -> data.taskId
    GET  https://api.kie.ai/api/v1/jobs/recordInfo?taskId=   -> data.state (waiting/queuing/generating/success/fail),
                                                                data.resultJson = '{"resultUrls": [...]}',
                                                                data.creditsConsumed
    GET  https://api.kie.ai/api/v1/chat/credit               -> data = remaining credits
    POST https://kieai.redpandaai.co/api/file-stream-upload  multipart file + uploadPath -> data.downloadUrl
Kie answers HTTP 200 even on errors: the real status is the JSON "code" (401 bad key, 402 no credits, 429 slow down).

The key is KIE_API_KEY in keys.env (or the environment). It is never printed or written anywhere else.
Every paid job is checked against max_usd BEFORE it is sent and logged to the ledger (cost.json) after.
"""
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import settings  # noqa: E402

API = "https://api.kie.ai"
UPLOAD = "https://kieai.redpandaai.co"
USD_PER_CREDIT = 0.005          # Kie price list: MiniMax H3 768P = 8 credits/s = $0.04/s

# Estimates used for the spend check before a job is sent (the real cost is read back from Kie afterwards).
# MiniMax H3 reference-to-video (kie.ai/minimax-h3): $0.04/s at 768P, $0.065/s at 2K, first 5 images free,
# then $0.02 per image, audio free. Nano Banana 2.1: the tutorial says "about 2 cents a picture"; check kie.ai/pricing.
PRICE = {"h3_768P": 0.04, "h3_2K": 0.065, "h3_extra_image": 0.02, "nano_banana_2_1": 0.02}


class KieError(RuntimeError):
    pass


def h3_cost(seconds, n_images, resolution="768P"):
    return PRICE["h3_" + resolution] * seconds + PRICE["h3_extra_image"] * max(0, n_images - 5)


class Kie:
    def __init__(self, ledger=None, max_usd=5.0, key=None, poll=6.0):
        self.key = key or settings.key("KIE_API_KEY")
        if not self.key:
            raise KieError("No Kie.ai key. Make one at https://kie.ai/api-key and put KIE_API_KEY=... in keys.env "
                           "(never paste it in a chat).")
        self.ledger = ledger
        self.max_usd = float(max_usd)
        self.poll = poll

    # ---- spending -------------------------------------------------------------------------------------------
    def _book(self):
        if self.ledger and os.path.exists(self.ledger):
            return json.load(open(self.ledger, encoding="utf8"))
        return {"jobs": []}

    def spent(self):
        return round(sum(j.get("usd", j.get("est_usd", 0)) for j in self._book()["jobs"]), 4)

    def _log(self, entry):
        if not self.ledger:
            return
        b = self._book()
        b["jobs"] = [j for j in b["jobs"] if j.get("task") != entry.get("task")] + [entry]
        b["total_usd"] = round(sum(j.get("usd", j.get("est_usd", 0)) for j in b["jobs"]), 4)
        os.makedirs(os.path.dirname(os.path.abspath(self.ledger)), exist_ok=True)
        json.dump(b, open(self.ledger, "w", encoding="utf8"), indent=1)

    # ---- HTTP -----------------------------------------------------------------------------------------------
    def _req(self, url, data=None, headers=None, method=None, tries=4):
        h = {"Authorization": "Bearer " + self.key, "Accept": "application/json"}
        h.update(headers or {})
        for i in range(tries):
            try:
                r = urllib.request.Request(url, data=data, headers=h, method=method)
                with urllib.request.urlopen(r, timeout=120) as resp:
                    out = json.loads(resp.read().decode("utf8"))
            except urllib.error.HTTPError as e:
                out = {"code": e.code, "msg": e.read().decode("utf8", "replace")[:300]}
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if i == tries - 1:
                    raise KieError("Could not reach Kie.ai (%s). Check the internet connection." % e)
                time.sleep(2 ** i)
                continue
            code = out.get("code")
            if code == 429 and i < tries - 1:
                time.sleep(5 * (i + 1))
                continue
            if code == 401:
                raise KieError("Kie.ai says the key is wrong or missing (401). Check KIE_API_KEY in keys.env.")
            if code == 402:
                raise KieError("Kie.ai says there are not enough credits (402). Top up at https://kie.ai/pricing.")
            if code != 200:
                raise KieError("Kie.ai error %s: %s" % (code, out.get("msg")))
            return out
        raise KieError("Kie.ai kept saying 'too many requests' (429). Wait a minute and try again.")

    def credits(self):
        return self._req(API + "/api/v1/chat/credit")["data"]

    def upload(self, path, upload_path="town-story-engine"):
        """Local file -> public URL the models can read (Kie deletes it after 24 hours). Uploads are free."""
        b = "----pins" + uuid.uuid4().hex
        name = os.path.basename(path)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        body = b"".join([
            ("--%s\r\nContent-Disposition: form-data; name=\"uploadPath\"\r\n\r\n%s\r\n" % (b, upload_path)).encode(),
            ("--%s\r\nContent-Disposition: form-data; name=\"fileName\"\r\n\r\n%s_%s\r\n"
             % (b, uuid.uuid4().hex[:8], name)).encode(),
            ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
             % (b, name, mime)).encode(),
            open(path, "rb").read(), ("\r\n--%s--\r\n" % b).encode()])
        out = self._req(UPLOAD + "/api/file-stream-upload", data=body,
                        headers={"Content-Type": "multipart/form-data; boundary=" + b}, method="POST")
        return out["data"]["downloadUrl"]

    def create(self, model, inp, est_usd, label=""):
        """Send one paid job. Refuses (before spending anything) if it would go over max_usd."""
        if self.spent() + est_usd > self.max_usd + 1e-9:
            raise KieError("Stopped before '%s': it would cost about $%.2f and $%.2f is already spent "
                           "(limit $%.2f). Raise max_usd in shots.json if you want to go on."
                           % (label or model, est_usd, self.spent(), self.max_usd))
        out = self._req(API + "/api/v1/jobs/createTask", data=json.dumps({"model": model, "input": inp}).encode(),
                        headers={"Content-Type": "application/json"}, method="POST")
        task = out["data"]["taskId"]
        self._log({"task": task, "model": model, "label": label, "est_usd": round(est_usd, 4), "state": "sent",
                   "time": time.strftime("%Y-%m-%d %H:%M:%S")})
        return task

    def info(self, task):
        return self._req(API + "/api/v1/jobs/recordInfo?taskId=" + task)["data"]

    def wait(self, task, timeout=1800, say=print):
        """Poll until the job finishes -> list of result URLs. Logs the real cost to the ledger."""
        t0, last = time.time(), None
        while True:
            d = self.info(task)
            state = d.get("state")
            if state != last and say:
                say("    %s: %s" % (task[:10], state))
                last = state
            if state in ("success", "fail"):
                b = [j for j in self._book()["jobs"] if j.get("task") == task]
                entry = b[0] if b else {"task": task}
                entry["state"] = state
                if d.get("creditsConsumed") is not None:
                    entry["usd"] = round(float(d["creditsConsumed"]) * USD_PER_CREDIT, 4)
                self._log(entry)
                if state == "fail":
                    raise KieError("Kie.ai job failed: %s %s" % (d.get("failCode"), d.get("failMsg")))
                return json.loads(d.get("resultJson") or "{}").get("resultUrls") or []
            if time.time() - t0 > timeout:
                raise KieError("Job %s still not done after %d s. It may finish later: run the step again and it "
                               "will pick the result up." % (task, timeout))
            time.sleep(self.poll)

    @staticmethod
    def download(url, dest):
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        with urllib.request.urlopen(urllib.request.Request(url), timeout=300) as r, open(dest + ".part", "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(dest + ".part", dest)
        return dest


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "credits":
        try:
            c = Kie().credits()
            print("Kie.ai key works. Credits left: %s (about $%.2f)" % (c, float(c) * USD_PER_CREDIT))
        except KieError as e:
            sys.exit(str(e))
    else:
        print(__doc__)
