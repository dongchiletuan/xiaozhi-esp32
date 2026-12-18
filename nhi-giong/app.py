# -*- coding: utf-8 -*-
"""
Nhi-Giong: dich vu nhan ra AI DANG NOI cho robot Nhi.

- Nhe: dung sherpa-onnx + mo hinh CAM++ (3D-Speaker) ~28 MB, chay CPU, ~100-200 MB RAM.
- Tuong thich voi xiaozhi-esp32-server (cung API voi voiceprint-api):
    GET  /voiceprint/health?key=...
    POST /voiceprint/register   (Bearer key, form: speaker_id, file=wav)
    POST /voiceprint/identify   (Bearer key, form: speaker_ids, file=wav)
    DELETE /voiceprint/{speaker_id}
- Khong can MySQL: giong mau luu trong data/voiceprints.json.
- Trang web de dang ky giong: /voiceprint/ui?key=...  (mo qua SSH tunnel: http://localhost:8005/...)
  Trang nay cho nghe lai nhung cau Nhi vua nghe duoc (qua mic cua robot) va bam
  "Day la giong cua ..." de Nhi ghi nho -> dung dung mic robot nen nhan ra chinh xac hon.
"""
import io
import json
import os
import secrets
import threading
import time
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

DATA = Path(os.environ.get("NHI_GIONG_DATA", "/app/data"))
MODEL = os.environ.get(
    "NHI_GIONG_MODEL",
    "/app/models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
)
RECENT_MAX = int(os.environ.get("NHI_GIONG_RECENT_MAX", "80"))  # so cau gan nhat giu lai
MIN_SECONDS = float(os.environ.get("NHI_GIONG_MIN_SECONDS", "0.8"))  # cau qua ngan -> khong doan

DATA.mkdir(parents=True, exist_ok=True)
(DATA / "recent").mkdir(exist_ok=True)
(DATA / "enrolled").mkdir(exist_ok=True)
DB_FILE = DATA / "voiceprints.json"
KEY_FILE = DATA / ".key"

# ---------- Khoa truy cap (tu tao lan dau) ----------
if os.environ.get("NHI_GIONG_KEY"):
    API_KEY = os.environ["NHI_GIONG_KEY"].strip()
elif KEY_FILE.exists():
    API_KEY = KEY_FILE.read_text().strip()
else:
    API_KEY = secrets.token_hex(12)
    KEY_FILE.write_text(API_KEY)

# ---------- Mo hinh ----------
_cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=MODEL, num_threads=1, provider="cpu")
EXTRACTOR = sherpa_onnx.SpeakerEmbeddingExtractor(_cfg)
LOCK = threading.Lock()

# ---------- "Co so du lieu" ----------
# { speaker_id: {"name": "Bo Tuan", "samples": [{"file": "...wav", "emb": [..]}]} }
def load_db():
    if DB_FILE.exists():
        return json.loads(DB_FILE.read_text(encoding="utf-8"))
    return {}


def save_db(db):
    tmp = DB_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")
    tmp.replace(DB_FILE)


DB = load_db()


def read_wav(data: bytes):
    """Doc WAV PCM 16-bit (mono/stereo, moi tan so) -> (float32 mono, sample_rate)."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
    except Exception as e:
        raise HTTPException(400, f"Khong doc duoc file WAV: {e}")
    if sw != 2:
        raise HTTPException(400, "Chi nhan WAV 16-bit")
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def trim_silence(a: np.ndarray, sr: int) -> np.ndarray:
    """Bo cac doan im lang (khung 30ms co nang luong thap) de giong mau sach hon."""
    f = int(sr * 0.03)
    if len(a) < f * 3:
        return a
    n = len(a) // f
    frames = a[: n * f].reshape(n, f)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    thr = max(0.004, np.percentile(rms, 90) * 0.12)
    keep = rms > thr
    # noi rong moi doan co tieng them 2 khung de khong cat mat dau/cuoi tu
    k = keep.copy()
    for s in (1, 2):
        k[:-s] |= keep[s:]
        k[s:] |= keep[:-s]
    out = frames[k].reshape(-1)
    return out if len(out) > sr * 0.3 else a


def embed(a: np.ndarray, sr: int):
    a = trim_silence(a, sr)
    secs = len(a) / sr
    if secs < MIN_SECONDS:
        return None, secs
    with LOCK:
        st = EXTRACTOR.create_stream()
        st.accept_waveform(sr, a)
        st.input_finished()
        e = np.array(EXTRACTOR.compute(st), dtype=np.float32)
    e /= np.linalg.norm(e) + 1e-9
    return e, secs


def centroid(spk):
    m = np.mean([s["emb"] for s in spk["samples"]], axis=0)
    return m / (np.linalg.norm(m) + 1e-9)


def score_all(e: np.ndarray, ids=None):
    """Tra ve [(speaker_id, diem)] giam dan. Diem = cosine voi giong trung binh."""
    res = []
    for sid, spk in DB.items():
        if ids and sid not in ids:
            continue
        if not spk.get("samples"):
            continue
        res.append((sid, float(np.dot(e, centroid(spk)))))
    res.sort(key=lambda x: -x[1])
    return res


def check_bearer(authorization):
    if not authorization or authorization.replace("Bearer", "").strip() != API_KEY:
        raise HTTPException(401, "Sai khoa")


def check_key(key):
    if key != API_KEY:
        raise HTTPException(401, "Sai khoa")


def keep_recent(wav_bytes: bytes, guess: str, score: float, secs: float):
    name = f"{time.strftime('%Y%m%d-%H%M%S')}_{int(time.time()*1000)%1000:03d}.wav"
    (DATA / "recent" / name).write_bytes(wav_bytes)
    meta = DATA / "recent" / (name + ".json")
    meta.write_text(json.dumps({"guess": guess, "score": round(score, 3), "secs": round(secs, 1)}))
    files = sorted((DATA / "recent").glob("*.wav"))
    for old in files[:-RECENT_MAX]:
        old.unlink(missing_ok=True)
        Path(str(old) + ".json").unlink(missing_ok=True)


def add_sample(speaker_id: str, wav_bytes: bytes, name: str = None):
    a, sr = read_wav(wav_bytes)
    e, secs = embed(a, sr)
    if e is None:
        raise HTTPException(400, f"Cau noi qua ngan ({secs:.1f}s tieng noi), can it nhat {MIN_SECONDS}s")
    spk = DB.setdefault(speaker_id, {"name": name or speaker_id, "samples": []})
    if name:
        spk["name"] = name
    d = DATA / "enrolled" / speaker_id
    d.mkdir(parents=True, exist_ok=True)
    fn = f"{int(time.time()*1000)}.wav"
    (d / fn).write_bytes(wav_bytes)
    spk["samples"].append({"file": fn, "secs": round(secs, 1), "emb": [round(float(x), 6) for x in e]})
    save_db(DB)
    return secs, len(spk["samples"])


app = FastAPI(title="Nhi-Giong", docs_url="/voiceprint/docs", openapi_url="/voiceprint/openapi.json")


# ================= API tuong thich xiaozhi-server =================
@app.get("/voiceprint/health")
def health(key: str = ""):
    check_key(key)
    return {"total_voiceprints": len(DB), "status": "healthy"}


@app.post("/voiceprint/register")
async def register(speaker_id: str = Form(...), file: UploadFile = File(...), authorization: str = Header(None)):
    check_bearer(authorization)
    secs, n = add_sample(speaker_id.strip(), await file.read())
    return {"success": True, "msg": f"Da ghi nho {speaker_id} ({secs:.1f}s, mau thu {n})"}


@app.post("/voiceprint/identify")
async def identify(
    speaker_ids: str = Form(""),
    file: UploadFile = File(...),
    keep: str = Form("1"),  # "0" = khong luu vao danh sach cau gan day (Nhi-Live hoi som giua cau)
    authorization: str = Header(None),
):
    check_bearer(authorization)
    t0 = time.time()
    data = await file.read()
    a, sr = read_wav(data)
    e, secs = embed(a, sr)
    ids = [x.strip() for x in speaker_ids.split(",") if x.strip()] or None
    save = keep != "0"
    if e is None:
        if save:
            keep_recent(data, "", 0.0, secs)
        return {"speaker_id": "", "score": 0.0, "name": "", "secs": secs}
    res = score_all(e, ids)
    best, sc = (res[0] if res else ("", 0.0))
    if save:
        keep_recent(data, best, sc, secs)
    print(f"[identify] {secs:.1f}s -> {[(i, round(x, 2)) for i, x in res[:3]]} ({(time.time()-t0)*1000:.0f} ms)", flush=True)
    name = DB[best].get("name", best) if best in DB else ""
    return {"speaker_id": best, "score": sc, "name": name, "secs": secs}


@app.delete("/voiceprint/{speaker_id}")
def delete(speaker_id: str, authorization: str = Header(None)):
    check_bearer(authorization)
    DB.pop(speaker_id, None)
    save_db(DB)
    return {"success": True}


# ================= Trang dang ky giong (UI) =================
@app.get("/voiceprint/ui", response_class=HTMLResponse)
def ui(key: str = ""):
    check_key(key)
    return (Path(__file__).parent / "ui.html").read_text(encoding="utf-8")


@app.get("/voiceprint/api/state")
def state(key: str = ""):
    check_key(key)
    spk = [
        {"id": sid, "name": s.get("name", sid), "samples": [{"i": i, "file": x["file"], "secs": x.get("secs")} for i, x in enumerate(s["samples"])]}
        for sid, s in DB.items()
    ]
    recent = []
    for f in sorted((DATA / "recent").glob("*.wav"), reverse=True):
        m = Path(str(f) + ".json")
        meta = json.loads(m.read_text()) if m.exists() else {}
        recent.append({"file": f.name, **meta})
    return {"speakers": spk, "recent": recent}


@app.get("/voiceprint/api/audio/{kind}/{name}")
def audio(kind: str, name: str, key: str = "", spk: str = ""):
    check_key(key)
    if "/" in name or ".." in name or "/" in spk or ".." in spk:
        raise HTTPException(400)
    p = DATA / "recent" / name if kind == "recent" else DATA / "enrolled" / spk / name
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="audio/wav")


@app.post("/voiceprint/api/enroll")
async def enroll(
    key: str = "",
    speaker_id: str = Form(...),
    name: str = Form(""),
    recent: str = Form(""),
    file: UploadFile = File(None),
):
    """Dang ky tu 1 cau robot vua nghe (recent=ten file) hoac tu file WAV tai len/ghi am."""
    check_key(key)
    if recent:
        if "/" in recent or ".." in recent:
            raise HTTPException(400)
        data = (DATA / "recent" / recent).read_bytes()
    elif file is not None:
        data = await file.read()
    else:
        raise HTTPException(400, "Thieu am thanh")
    secs, n = add_sample(speaker_id.strip(), data, name.strip() or None)
    return {"ok": True, "msg": f"Da ghi nho giong {name or speaker_id}: {secs:.1f}s, tong {n} mau"}


@app.post("/voiceprint/api/test")
async def test(key: str = "", file: UploadFile = File(...)):
    check_key(key)
    a, sr = read_wav(await file.read())
    e, secs = embed(a, sr)
    if e is None:
        return {"secs": secs, "scores": []}
    return {"secs": secs, "scores": [{"id": i, "name": DB[i].get("name", i), "score": round(s, 3)} for i, s in score_all(e)]}


@app.post("/voiceprint/api/delete_sample")
def delete_sample(key: str = "", speaker_id: str = Form(...), i: int = Form(...)):
    check_key(key)
    s = DB.get(speaker_id)
    if not s or i >= len(s["samples"]):
        raise HTTPException(404)
    s["samples"].pop(i)
    if not s["samples"]:
        DB.pop(speaker_id)
    save_db(DB)
    return {"ok": True}


@app.post("/voiceprint/api/rescore")
def rescore(key: str = ""):
    """Cham lai tat ca cau gan day voi giong mau hien tai (sau khi vua them mau)."""
    check_key(key)
    out = []
    for f in sorted((DATA / "recent").glob("*.wav")):
        a, sr = read_wav(f.read_bytes())
        e, secs = embed(a, sr)
        res = score_all(e) if e is not None else []
        best, sc = res[0] if res else ("", 0.0)
        Path(str(f) + ".json").write_text(json.dumps({"guess": best, "score": round(sc, 3), "secs": round(secs, 1)}))
        out.append(f.name)
    return {"ok": True, "n": len(out)}


if __name__ == "__main__":
    import uvicorn

    print("=" * 60, flush=True)
    print(f"Nhi-Giong dang chay. Khoa: {API_KEY}", flush=True)
    print(f"Trang dang ky giong: http://localhost:8005/voiceprint/ui?key={API_KEY}", flush=True)
    print("=" * 60, flush=True)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8005")), log_level="warning")
