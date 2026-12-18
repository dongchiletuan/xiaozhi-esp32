# -*- coding: utf-8 -*-
"""
Nhi-Live: cau noi giua robot Nhi (firmware xiaozhi) va Gemini Live.

Robot noi chuyen voi file nay bang giao thuc WebSocket cua xiaozhi (giong het
xiaozhi-esp32-server), con file nay noi chuyen voi Gemini Live (nghe + nghi +
noi trong mot model). Cong cu MCP cua robot (self.bon.*, self.tv.*) va den
Tuya duoc dua cho Gemini goi.

Bien moi truong (dat trong docker-compose.yml / gemini.env):
  GEMINI_API_KEY      khoa Gemini (bat buoc, tru khi NHI_LIVE_MOCK=1)
  GEMINI_MODEL        mac dinh gemini-live-1
  GEMINI_FALLBACK     model du phong, mac dinh gemini-4-live
  GEMINI_VOICE        giong, mac dinh Achernar
  GEMINI_LANGUAGE_CODE  ma ngon ngu cho giong (de trong nhu AI Studio)
  GEMINI_THINKING     muc suy nghi: de trong (mac dinh), MINIMAL, LOW, MEDIUM, HIGH
  NHI_VOICE_STYLE     loi dan them ve cach doc (de trong = giong goc)
  NHI_PORT            cong WebSocket, mac dinh 8001
  NHI_DATA            thu muc chua nhi-persona.txt, bon-prompt.txt, .tuya.json
  NHI_IDLE_SECONDS    im lang bao lau thi Nhi chao tam biet (mac dinh 40)
  NHI_ALLOWED_DEVICES chi cho cac Device-Id (MAC) nay ket noi, cach nhau dau phay (de trong = ai cung duoc)
  NHI_LIVE_MOCK=1     khong goi Gemini, dung "Gemini gia" de thu duong ong
  NHI_GIONG_URL       dich vu nhan ra nguoi noi Nhi-Giong (mac dinh http://host.docker.internal:8005)
  NHI_GIONG_KEY_FILE  file khoa cua Nhi-Giong (mac dinh /app/giong/.key; khong co file = tat nhan giong)
  NHI_GIONG_THRESHOLD diem giong toi thieu de tin la nguoi do (mac dinh 0.5)
"""
import asyncio
import datetime
import json
import logging
import os
import re
import time
import unicodedata
import urllib.request
import uuid

import numpy as np
import opuslib
import websockets

log = logging.getLogger("nhi-live")

MODEL = os.environ.get("GEMINI_MODEL", "gemini-live-1")
FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK", "gemini-4-live")
VOICE = os.environ.get("GEMINI_VOICE", "Achernar")
LANGUAGE_CODE = os.environ.get("GEMINI_LANGUAGE_CODE", "")   # de trong giong AI Studio; "vi-VN" doi sang giong khac
THINKING = os.environ.get("GEMINI_THINKING", "").upper()     # de trong = mac dinh cua model; MINIMAL/LOW/MEDIUM/HIGH
VOICE_STYLE = os.environ.get("NHI_VOICE_STYLE", "")          # loi dan cach doc, de trong = giong goc cua Gemini
PORT = int(os.environ.get("NHI_PORT", "8001"))
DATA = os.environ.get("NHI_DATA", "/app/data")
IDLE_SECONDS = float(os.environ.get("NHI_IDLE_SECONDS", "40"))
MOCK = os.environ.get("NHI_LIVE_MOCK") == "1"
GIONG_URL = os.environ.get("NHI_GIONG_URL", "http://host.docker.internal:8005").rstrip("/")
GIONG_KEY_FILE = os.environ.get("NHI_GIONG_KEY_FILE", "/app/giong/.key")
GIONG_THRESHOLD = float(os.environ.get("NHI_GIONG_THRESHOLD", "0.5"))
ALLOWED = {d.strip().lower() for d in os.environ.get("NHI_ALLOWED_DEVICES", "").split(",") if d.strip()}

IN_RATE, OUT_RATE, FRAME_MS = 16000, 24000, 60
IN_FRAME = IN_RATE * FRAME_MS // 1000      # 960 mau / khung vao
OUT_FRAME = OUT_RATE * FRAME_MS // 1000    # 1440 mau / khung ra
AHEAD_S = 0.45                              # gui truoc toi da ~0.45 s am thanh (hang doi robot 1.2 s)

WAKE_WORDS = ("alo nhi", "alonhi", "a lou ni", "a luo ni", "hi esp", "hiesp", "hi,esp")
VOCAB = ["Nhi", "Alo Nhi", "bố Tuấn", "mẹ Quỳnh", "anh Kê", "anh Ngô", "tivi",
         "đèn phòng khách", "nhảy", "quay", "âm lượng", "chế độ ồn ào"]

EXIT_TOOL = "handle_exit_intent"
TUYA_TOOL = "tuya_switch"


# ---------------------------------------------------------------- loi nhac
def _norm(s):
    s = unicodedata.normalize("NFD", s or "").lower()
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d")
    return re.sub(r"[^a-z0-9, ]+", " ", s).strip()


def _read(name, default=""):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def build_prompt():
    persona = _read("nhi-persona.txt", "Bạn là Nhi, cô bé robot 5 tuổi, nói giọng miền Bắc.")
    tpl = _read("bon-prompt.txt", "{{base_prompt}}")
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    text = (tpl.replace("{{language}}", "tiếng Việt")
               .replace("{{base_prompt}}", persona)
               .replace("{{current_time}}", now.strftime("%H:%M"))
               .replace("{{today_date}}", now.strftime("%d/%m/%Y")))
    text = re.sub(r"\{\{[^}]+\}\}", "", text)
    # quy tac 8 cua server cu (dang {"speaker":...}) khong dung cho Nhi-Live
    text = "\n".join(l for l in text.splitlines() if '{\"speaker\"' not in l and '{"speaker"' not in l)
    if VOICE_STYLE:
        text += "\n\nGiọng nói: " + VOICE_STYLE
    text += ("\n\nChỉ nói tiếng Việt, kể cả khi nghe thấy tiếng nước ngoài."
             "\nKhi có dòng chữ trong ngoặc vuông [ ] thì đó là thông báo của hệ thống, "
             "không phải lời người nói.")
    if giong_key():
        text += ("\nDòng [Người đang nói với Nhi lúc này là ...] là Nhi đã nhận ra giọng người đó: "
                 "xưng hô đúng với người đó (bố, mẹ: xưng con; anh Kê, anh Ngô: xưng em) cho đến khi có "
                 "thông báo người khác. Dòng [Nhi chưa nhận ra giọng người đang nói] thì xưng \"Nhi\", "
                 "không đoán tên. Không đọc lại các thông báo này, không cần gọi tên người nói ở mọi câu. "
                 "Khi được hỏi Nhi có biết ai đang nói không thì trả lời theo tên đã nhận ra.")
    return text


# ---------------------------------------------------------------- nhan ra nguoi noi (Nhi-Giong)
_giong_key_cache = [None, 0.0]


def giong_key():
    """Doc khoa Nhi-Giong (doc lai moi 60 s). Khong co khoa = tat nhan giong."""
    if time.monotonic() - _giong_key_cache[1] > 60:
        try:
            with open(GIONG_KEY_FILE) as f:
                _giong_key_cache[0] = f.read().strip() or None
        except OSError:
            _giong_key_cache[0] = None
        _giong_key_cache[1] = time.monotonic()
    return _giong_key_cache[0]


def _wav16k(pcm):
    import struct
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 1, 1, IN_RATE, IN_RATE * 2, 2, 16) +
            b"data" + struct.pack("<I", len(pcm)) + pcm)


def giong_identify(pcm, keep):
    """Hoi Nhi-Giong: doan PCM 16 kHz nay la giong ai. Tra ve dict hoac None neu loi."""
    key = giong_key()
    if not key:
        return None
    b = uuid.uuid4().hex
    body = b"".join([
        f'--{b}\r\nContent-Disposition: form-data; name="keep"\r\n\r\n{"1" if keep else "0"}\r\n'.encode(),
        f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
        f'Content-Type: audio/wav\r\n\r\n'.encode(), _wav16k(pcm), f"\r\n--{b}--\r\n".encode()])
    req = urllib.request.Request(GIONG_URL + "/voiceprint/identify", data=body, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + b})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read())
    except Exception as e:
        log.warning("Nhi-Giong loi: %r", e)
        return None


# ---------------------------------------------------------------- Gemini
def tool_name(mcp_name):
    """Gemini chi nhan ten co chu, so, dau gach duoi."""
    return re.sub(r"[^A-Za-z0-9_]", "_", mcp_name)[:63]


def tuya_available():
    return os.path.exists(os.path.join(DATA, ".tuya.json"))


def build_config(device_tools, manual_vad, resume_handle, minimal):
    from google.genai import types
    decls = []
    for t in device_tools:
        schema = t.get("inputSchema") or {"type": "object", "properties": {}}
        decls.append(types.FunctionDeclaration(
            name=tool_name(t["name"]), description=(t.get("description") or "")[:1000],
            parameters_json_schema=schema))
    if tuya_available():
        decls.append(types.FunctionDeclaration(
            name=TUYA_TOOL,
            description="Bật hoặc tắt đèn, công tắc thông minh trong nhà (Smart Life/Tuya). "
                        "Dùng khi người dùng nói 'bật đèn phòng khách', 'tắt đèn'.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["on", "off"], "description": "on = bật, off = tắt"},
                    "device": {"type": "string", "description": "Tên đèn/phòng người dùng nói, để trống nếu không nói"},
                    "gang": {"type": "integer", "description": "Nút số mấy trên công tắc nhiều nút, 0 = tất cả"},
                },
                "required": ["action"],
            }))
    decls.append(types.FunctionDeclaration(
        name=EXIT_TOOL,
        description="Kết thúc cuộc trò chuyện khi người dùng chào tạm biệt rõ ràng. Gọi sau khi đã chào lại.",
        parameters_json_schema={"type": "object", "properties": {}}))

    vad = types.AutomaticActivityDetection(disabled=True) if manual_vad else \
        types.AutomaticActivityDetection(silence_duration_ms=700, prefix_padding_ms=200)
    cfg = dict(
        response_modalities=["AUDIO"],
        system_instruction=build_prompt(),
        tools=[types.Tool(function_declarations=decls)],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)),
            language_code=LANGUAGE_CODE or None),
        realtime_input_config=types.RealtimeInputConfig(automatic_activity_detection=vad),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        session_resumption=types.SessionResumptionConfig(handle=resume_handle),
        context_window_compression=types.ContextWindowCompressionConfig(
            trigger_tokens=20000, sliding_window=types.SlidingWindow(target_tokens=8000)),
    )
    if THINKING:
        cfg["thinking_config"] = types.ThinkingConfig(thinking_level=THINKING)
    if not minimal:
        # Goi y tieng Viet + tu hay dung cho phan nghe. Neu model khong nhan, ta tu thu lai ban gon.
        cfg["input_audio_transcription"] = types.AudioTranscriptionConfig(
            language_codes=["vi-VN"], custom_vocabulary=VOCAB)
    return types.LiveConnectConfig(**cfg)


# ---------------------------------------------------------------- phien voi robot
class NhiSession:
    def __init__(self, ws):
        self.ws = ws
        self.sid = str(uuid.uuid4())
        self.closed = False
        self.dec = opuslib.Decoder(IN_RATE, 1)
        self.enc = opuslib.Encoder(OUT_RATE, 1, opuslib.APPLICATION_VOIP)
        self.mcp_id = 10
        self.mcp_wait = {}
        self.device_tools = []
        self.tools_ready = asyncio.Event()
        self.mode_known = asyncio.Event()
        self.mode = "auto"
        self.listening = False
        self.gs = None                      # phien Gemini dang mo
        self.gemini_ready = asyncio.Event()
        self.pending_audio = []             # am thanh den truoc khi Gemini san sang
        self.pending_text = []
        self.reconnect = asyncio.Event()
        self.resume_handle = None
        self.session_vad_manual = None
        # phat am thanh ra robot
        self.out_q = asyncio.Queue()
        self.out_pcm = b""
        self.speaking = False
        self.in_turn = False
        self.drop_turn = False
        self.closing = False
        self.user_text = ""
        self.nhi_text = ""
        self.last_heard = time.monotonic()
        self.last_activity = time.monotonic()
        self.tokens = 0
        # nhan ra nguoi noi
        self.utt = bytearray()              # cau nguoi dang noi (PCM 16 kHz)
        self.utt_voiced = 0
        self.utt_silent = 0
        self.utt_checked = False
        self.speaker = None                 # ten da bao cho Gemini ("?" = chua nhan ra)
        self.speaker_note = None            # thong bao doi nguoi noi dang cho gui

    # ----- gui cho robot
    async def send_json(self, obj):
        obj.setdefault("session_id", self.sid)
        try:
            await self.ws.send(json.dumps(obj, ensure_ascii=False))
        except websockets.ConnectionClosed:
            self.closed = True

    async def mcp_call(self, method, params, timeout=15):
        self.mcp_id += 1
        mid = self.mcp_id
        fut = asyncio.get_running_loop().create_future()
        self.mcp_wait[mid] = fut
        await self.send_json({"type": "mcp", "payload": {"jsonrpc": "2.0", "method": method, "params": params, "id": mid}})
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.mcp_wait.pop(mid, None)

    async def load_tools(self):
        try:
            await self.mcp_call("initialize", {"capabilities": {}}, 5)
            cursor = ""
            while True:
                res = await self.mcp_call("tools/list", {"cursor": cursor}, 5)
                r = res.get("result") or {}
                self.device_tools += r.get("tools") or []
                cursor = r.get("nextCursor") or ""
                if not cursor:
                    break
            log.info("Robot co %d cong cu: %s", len(self.device_tools),
                     ", ".join(t["name"] for t in self.device_tools))
        except Exception as e:
            log.warning("Khong lay duoc danh sach cong cu MCP: %r", e)
        self.tools_ready.set()

    # ----- vong chinh: nhan tu robot
    async def run(self):
        hello = json.loads(await asyncio.wait_for(self.ws.recv(), 10))
        if hello.get("type") != "hello":
            log.warning("Tin dau tien khong phai hello: %s", hello)
            return
        await self.send_json({"type": "hello", "transport": "websocket",
                              "audio_params": {"format": "opus", "sample_rate": OUT_RATE,
                                               "channels": 1, "frame_duration": FRAME_MS}})
        log.info("Robot da ket noi (session %s)", self.sid[:8])
        tasks = [asyncio.create_task(self.player()), asyncio.create_task(self.gemini_loop()),
                 asyncio.create_task(self.idle_watch())]
        if (hello.get("features") or {}).get("mcp"):
            tasks.append(asyncio.create_task(self.load_tools()))
        else:
            self.tools_ready.set()
        try:
            async for msg in self.ws:
                if isinstance(msg, bytes):
                    await self.on_audio(msg)
                else:
                    await self.on_json(json.loads(msg))
        except websockets.ConnectionClosed:
            pass
        finally:
            self.closed = True
            self.reconnect.set()
            for t in tasks:
                t.cancel()
            log.info("Robot ngat ket noi (session %s), tong token ~%d", self.sid[:8], self.tokens)

    async def on_audio(self, packet):
        if not self.listening or self.speaking:
            return                                   # bo qua am thanh tu danh thuc / luc Nhi dang noi
        try:
            pcm = self.dec.decode(packet, IN_FRAME)
        except opuslib.OpusError:
            return
        if self.gs and self.gemini_ready.is_set():
            await self.gemini_send(audio=pcm)
        else:
            self.pending_audio.append(pcm)
            del self.pending_audio[:-170]           # giu toi da ~10 giay
        if giong_key():
            await self.track_voice(pcm)

    # ----- nhan ra nguoi noi: tu cat cau bang do lon, hoi Nhi-Giong
    async def track_voice(self, pcm):
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        loud = float(np.sqrt(np.mean(x * x))) > 500
        if loud:
            self.utt += pcm
            self.utt_voiced += 1
            self.utt_silent = 0
        elif self.utt:
            self.utt += pcm
            self.utt_silent += 1
            if self.utt_silent >= 12:                # im ~0.7 s = het cau
                self.finish_utt()
                return
        if not self.utt:
            return
        if len(self.utt) > IN_RATE * 2 * 15:         # cau qua dai: chi giu 15 s cuoi
            del self.utt[: len(self.utt) - IN_RATE * 2 * 15]
        if self.speaker_note and self.utt_voiced >= 4:
            await self.send_speaker_note()
        if not self.utt_checked and self.utt_voiced >= 20:   # ~1.2 s tieng noi: doan som
            self.utt_checked = True
            asyncio.create_task(self.check_speaker(bytes(self.utt), final=False))

    async def send_speaker_note(self):
        """Chi bao Gemini luc nguoi do DANG noi, de thong bao nhap vao cau hoi chu khong lam Nhi tra loi rieng."""
        if self.speaker_note and self.gemini_ready.is_set():
            note, self.speaker_note = self.speaker_note, None
            log.info("Bao Gemini: %s", note)
            await self.gemini_send(text=note)

    def finish_utt(self):
        if self.utt and self.utt_voiced >= 14:       # >= ~0.8 s tieng noi
            asyncio.create_task(self.check_speaker(bytes(self.utt), final=True))
        self.utt = bytearray()
        self.utt_voiced = self.utt_silent = 0
        self.utt_checked = False

    async def check_speaker(self, pcm, final):
        res = await asyncio.to_thread(giong_identify, pcm, final)
        if not res or self.closed:
            return
        name, score = res.get("name") or "", float(res.get("score") or 0)
        secs = len(pcm) / (IN_RATE * 2)
        log.info("Giong %s(%.1f s): %s %.2f", "" if final else "som ", secs, name or "?", score)
        if name and score >= GIONG_THRESHOLD:
            if name != self.speaker:
                self.speaker = name
                self.speaker_note = f"[Người đang nói với Nhi lúc này là {name}.]"
                if not final and self.utt and self.utt_voiced >= 4:
                    await self.send_speaker_note()   # nguoi do van dang noi -> bao ngay
        elif final and secs >= 2 and score < GIONG_THRESHOLD - 0.1 and self.speaker not in (None, "?"):
            self.speaker = "?"
            self.speaker_note = "[Nhi chưa nhận ra giọng người đang nói.]"

    async def on_json(self, m):
        t = m.get("type")
        if t == "listen":
            st = m.get("state")
            if st == "start":
                mode = m.get("mode") or "auto"
                if self.mode_known.is_set() and (mode == "manual") != (self.mode == "manual"):
                    log.info("Doi che do nghe %s -> %s, mo lai phien Gemini", self.mode, mode)
                    self.reconnect.set()
                self.mode = mode
                self.mode_known.set()
                self.listening = True
                self.last_activity = time.monotonic()
                if mode == "manual":
                    await self.gemini_send(activity_start=True)
            elif st == "stop":
                self.finish_utt()
                if self.mode == "manual" and self.listening:
                    await self.gemini_send(activity_end=True)
                self.listening = False
            elif st == "detect":
                text = (m.get("text") or "").strip()
                self.mode_known.set()
                self.last_activity = time.monotonic()
                if text and not any(w in _norm(text) for w in WAKE_WORDS):
                    log.info("Su kien tu robot: %s", text)
                    await self.gemini_send(text="[" + text + "]")
        elif t == "abort":
            log.info("Robot yeu cau dung noi (%s)", m.get("reason"))
            await self.stop_speaking(drop_rest=True)
        elif t == "mcp":
            p = m.get("payload") or {}
            fut = self.mcp_wait.get(p.get("id"))
            if fut and not fut.done():
                fut.set_result(p)

    # ----- Gemini
    async def gemini_send(self, audio=None, text=None, activity_start=False, activity_end=False):
        if not (self.gs and self.gemini_ready.is_set()):
            if text:
                self.pending_text.append(text)
            return
        from google.genai import types
        try:
            if audio is not None:
                await self.gs.send_realtime_input(audio=types.Blob(data=audio, mime_type="audio/pcm;rate=16000"))
            elif text is not None:
                await self.gs.send_realtime_input(text=text)
            elif activity_start:
                await self.gs.send_realtime_input(activity_start=types.ActivityStart())
            elif activity_end:
                await self.gs.send_realtime_input(activity_end=types.ActivityEnd())
        except Exception as e:
            log.warning("Gui sang Gemini loi: %r", e)
            self.reconnect.set()

    async def gemini_loop(self):
        try:
            await asyncio.wait_for(self.tools_ready.wait(), 6)
        except asyncio.TimeoutError:
            pass
        try:
            await asyncio.wait_for(self.mode_known.wait(), 4)
        except asyncio.TimeoutError:
            pass
        client = make_client()
        attempts = [(MODEL, False), (MODEL, True), (FALLBACK_MODEL, True)]
        stage, failures, ever_connected = 0, 0, False
        while not self.closed:
            model, minimal = attempts[stage]
            manual = self.mode == "manual"
            cfg = build_config(self.device_tools, manual, self.resume_handle, minimal)
            self.reconnect.clear()
            try:
                t0 = time.monotonic()
                async with client.aio.live.connect(model=model, config=cfg) as s:
                    log.info("Da noi Gemini %s (%s, nghe %s) sau %.2f s", model,
                             "gon" if minimal else "day du", "bang tay" if manual else "tu dong",
                             time.monotonic() - t0)
                    self.gs, self.session_vad_manual = s, manual
                    self.gemini_ready.set()
                    ever_connected, failures = True, 0
                    had_audio = bool(self.pending_audio)
                    if manual and (self.listening or had_audio):
                        await self.gemini_send(activity_start=True)
                    for pcm in self.pending_audio:
                        await self.gemini_send(audio=pcm)
                    self.pending_audio.clear()
                    if manual and had_audio and not self.listening:
                        await self.gemini_send(activity_end=True)
                    for txt in self.pending_text:
                        await self.gemini_send(text=txt)
                    self.pending_text.clear()
                    rx = asyncio.create_task(self.gemini_receive(s))
                    rc = asyncio.create_task(self.reconnect.wait())
                    try:
                        await asyncio.wait({rx, rc}, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        for t in (rx, rc):
                            t.cancel()
                        await asyncio.gather(rx, rc, return_exceptions=True)
                    if not rx.cancelled() and rx.exception() and not self.closed:
                        raise rx.exception()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                failures += 1
                log.warning("Phien Gemini %s loi: %r", model, e)
                if not ever_connected and stage < len(attempts) - 1:
                    stage += 1          # chua noi duoc lan nao: thu cau hinh gon, roi model du phong
                    continue
                if failures >= 3:
                    await self.send_json({"type": "alert", "status": "Lỗi",
                                          "message": "Nhi không nối được Gemini", "emotion": "sad"})
                    await asyncio.sleep(2)
                    await self.ws.close()
                    return
                await asyncio.sleep(1)
            finally:
                self.gemini_ready.clear()
                self.gs = None
            if not self.closed:
                log.info("Mo lai phien Gemini (nho ngu canh cu: %s)", bool(self.resume_handle))

    async def gemini_receive(self, s):
        empty = 0
        while True:
            got = False
            async for msg in s.receive():
                got = True
                await self.on_gemini(msg)
            empty = 0 if got else empty + 1
            if empty > 20:
                raise ConnectionError("Gemini dong ket noi")
            if not got:
                await asyncio.sleep(0.05)

    async def on_gemini(self, msg):
        if msg.session_resumption_update and msg.session_resumption_update.resumable:
            self.resume_handle = msg.session_resumption_update.new_handle or self.resume_handle
        if msg.go_away:
            log.info("Google bao sap ngat ket noi (con %s), se noi lai", msg.go_away.time_left)
            asyncio.create_task(self.reconnect_after_turn())
        if msg.usage_metadata and msg.usage_metadata.total_token_count:
            self.tokens += msg.usage_metadata.total_token_count
        if msg.tool_call:
            await self.on_tool_call(msg.tool_call)
        sc = msg.server_content
        if not sc:
            return
        if sc.input_transcription and sc.input_transcription.text:
            self.user_text += sc.input_transcription.text
            self.last_heard = self.last_activity = time.monotonic()
        if sc.interrupted:
            await self.stop_speaking(drop_rest=False)
        if sc.model_turn and sc.model_turn.parts:
            for part in sc.model_turn.parts:
                if part.inline_data and part.inline_data.data and not self.drop_turn:
                    await self.play_pcm(part.inline_data.data)
        if sc.output_transcription and sc.output_transcription.text and not self.drop_turn:
            self.nhi_text += sc.output_transcription.text
            if re.search(r"[.!?…]\s*$", self.nhi_text):
                await self.out_q.put(("text", self.nhi_text.strip()))
                self.nhi_text = ""
        if sc.turn_complete:
            await self.end_turn()

    async def reconnect_after_turn(self):
        for _ in range(100):
            if not self.in_turn:
                break
            await asyncio.sleep(0.1)
        self.reconnect.set()

    async def on_tool_call(self, tc):
        from google.genai import types
        await self.flush_user_text()
        responses = []
        for fc in tc.function_calls or []:
            args = dict(fc.args or {})
            log.info("Gemini goi cong cu %s %s", fc.name, args)
            try:
                if fc.name == EXIT_TOOL:
                    self.closing = True
                    asyncio.create_task(self.close_later(12))
                    out = {"output": "ok, chào xong là tắt"}
                elif fc.name == TUYA_TOOL:
                    import tuya_switch
                    text = await asyncio.to_thread(tuya_switch.control, args.get("action", "on"),
                                                   args.get("device") or "", int(args.get("gang") or 0))
                    out = {"output": text}
                else:
                    real = next((t["name"] for t in self.device_tools if tool_name(t["name"]) == fc.name), None)
                    if not real:
                        out = {"error": "không có công cụ " + fc.name}
                    else:
                        res = await self.mcp_call("tools/call", {"name": real, "arguments": args}, 30)
                        if "error" in res:
                            out = {"error": json.dumps(res["error"], ensure_ascii=False)}
                        else:
                            r = res.get("result") or {}
                            text = " ".join(c.get("text", "") for c in r.get("content") or [] if isinstance(c, dict))
                            out = {"error": text} if r.get("isError") else {"output": text or "ok"}
            except Exception as e:
                out = {"error": repr(e)}
            log.info("  -> %s", out)
            responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=out))
        if responses and self.gs:
            try:
                await self.gs.send_tool_response(function_responses=responses)
            except Exception as e:
                log.warning("Gui ket qua cong cu loi: %r", e)

    async def close_later(self, max_wait):
        t0 = time.monotonic()
        await asyncio.sleep(1.0)
        while (self.in_turn or self.speaking) and time.monotonic() - t0 < max_wait:
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.8)
        log.info("Ket thuc tro chuyen")
        await self.ws.close()

    # ----- phat am thanh ra robot
    async def flush_user_text(self):
        if self.user_text.strip():
            log.info("Nguoi noi: %s", self.user_text.strip())
            await self.send_json({"type": "stt", "text": self.user_text.strip()})
        self.user_text = ""

    async def play_pcm(self, data):
        if not self.in_turn:
            self.in_turn = True
            await self.flush_user_text()
            log.info("Nhi bat dau noi sau %.2f s ke tu chu cuoi nghe duoc", time.monotonic() - self.last_heard)
            await self.out_q.put(("start", None))
        self.last_activity = time.monotonic()
        self.out_pcm += data
        step = OUT_FRAME * 2
        while len(self.out_pcm) >= step:
            frame, self.out_pcm = self.out_pcm[:step], self.out_pcm[step:]
            await self.out_q.put(("audio", self.enc.encode(frame, OUT_FRAME)))

    async def end_turn(self):
        if self.in_turn:
            if self.out_pcm:
                frame = self.out_pcm + b"\0" * (OUT_FRAME * 2 - len(self.out_pcm))
                await self.out_q.put(("audio", self.enc.encode(frame, OUT_FRAME)))
            if self.nhi_text.strip():
                await self.out_q.put(("text", self.nhi_text.strip()))
            await self.out_q.put(("stop", None))
        self.out_pcm, self.nhi_text = b"", ""
        self.in_turn = False
        self.drop_turn = False

    async def stop_speaking(self, drop_rest):
        while not self.out_q.empty():
            self.out_q.get_nowait()
        self.out_pcm, self.nhi_text = b"", ""
        if self.in_turn:
            self.drop_turn = drop_rest
            self.in_turn = False
        if self.speaking:
            await self.out_q.put(("stop", None))

    async def player(self):
        clock = 0.0
        while True:
            kind, val = await self.out_q.get()
            if kind == "start":
                self.finish_utt()
                self.speaking = True
                self.listening = False
                await self.send_json({"type": "tts", "state": "start"})
                await self.send_json({"type": "llm", "emotion": "happy", "text": "😊"})
                clock = time.monotonic()
            elif kind == "text":
                log.info("Nhi: %s", val)
                await self.send_json({"type": "tts", "state": "sentence_start", "text": val})
            elif kind == "audio":
                now = time.monotonic()
                clock = max(clock, now)
                wait = clock - AHEAD_S - now
                if wait > 0:
                    await asyncio.sleep(wait)
                try:
                    await self.ws.send(val)
                except websockets.ConnectionClosed:
                    return
                clock += FRAME_MS / 1000
            elif kind == "stop":
                if self.speaking:
                    await self.send_json({"type": "tts", "state": "stop"})
                self.speaking = False
                self.last_activity = time.monotonic()

    # ----- im lang lau thi chao tam biet
    async def idle_watch(self):
        warned_at = None
        while not self.closed:
            await asyncio.sleep(2)
            now = time.monotonic()
            if warned_at and self.last_heard > warned_at:
                warned_at = None                       # co nguoi noi lai -> tro chuyen tiep
            if warned_at and now - warned_at > 15 and not self.speaking:
                log.info("Khong ai noi tiep sau loi chao, dong ket noi")
                await self.ws.close()
                return
            if warned_at or self.speaking or self.in_turn or self.closing:
                continue
            if now - self.last_activity > IDLE_SECONDS and self.gemini_ready.is_set():
                warned_at = now
                log.info("Im lang %.0f s, nho Nhi chao tam biet", now - self.last_activity)
                await self.gemini_send(text="[Đã lâu không ai nói gì. Hãy chào tạm biệt thật ngắn "
                                            "rồi gọi handle_exit_intent.]")


# ---------------------------------------------------------------- Gemini that hoac gia
def make_client():
    if MOCK:
        return MockClient()
    from google import genai
    from google.genai import types
    # Live API chi co o v1beta (v1 tra ve 404), thu vien mac dinh lai la v1.
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                        http_options=types.HttpOptions(api_version=os.environ.get("GEMINI_API_VERSION", "v1beta")))


class MockClient:
    """Gemini gia: nghe xong 1 cau thi (lan dau) goi 1 cong cu, roi 'noi' 1.2 s tieng bip."""

    def __init__(self):
        self.aio = self
        self.live = self

    def connect(self, model, config):
        return MockSession(config)


class MockSession:
    def __init__(self, config):
        self.config = config
        self.q = asyncio.Queue()
        self.voiced = 0
        self.silent = 0
        self.turns = 0
        self.tool_wait = None
        self.manual = config.realtime_input_config.automatic_activity_detection.disabled

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send_realtime_input(self, audio=None, text=None, activity_start=None, activity_end=None):
        if audio is not None:
            x = np.frombuffer(audio.data, dtype=np.int16).astype(np.float32)
            loud = np.sqrt(np.mean(x * x)) > 500
            self.voiced += 1 if loud else 0
            self.silent = 0 if loud else self.silent + 1
            if not self.manual and self.voiced >= 8 and self.silent >= 12:
                self.voiced = 0
                asyncio.create_task(self.answer("xin chào Nhi (giả lập)"))
        elif text is not None:
            if text.startswith(("[Người đang nói", "[Nhi chưa nhận ra")):
                self.notes = getattr(self, "notes", []) + [text]   # Gemini that: chi ghi nho, khong tra loi
                return
            asyncio.create_task(self.answer(text))
        elif activity_end is not None and self.voiced:
            self.voiced = 0
            asyncio.create_task(self.answer("câu nói bằng tay (giả lập)"))

    async def send_tool_response(self, function_responses):
        if self.tool_wait:
            self.tool_wait.set_result(function_responses)

    async def answer(self, heard):
        from google.genai import types
        T = types
        if not heard.startswith("["):        # Gemini khong chep lai chu minh gui vao
            await self.q.put(T.LiveServerMessage(server_content=T.LiveServerContent(
                input_transcription=T.Transcription(text=heard))))
        self.turns += 1
        decls = self.config.tools[0].function_declarations
        if self.turns == 1 and len(decls) > 1:
            self.tool_wait = asyncio.get_running_loop().create_future()
            await self.q.put(T.LiveServerMessage(tool_call=T.LiveServerToolCall(function_calls=[
                T.FunctionCall(id="t1", name=decls[0].name, args={})])))
            await asyncio.wait_for(self.tool_wait, 40)
        n = int(OUT_RATE * 1.2)
        tone = (np.sin(2 * np.pi * 660 * np.arange(n) / OUT_RATE) * 6000).astype(np.int16).tobytes()
        for i in range(0, len(tone), 4800):
            await self.q.put(T.LiveServerMessage(server_content=T.LiveServerContent(
                model_turn=T.Content(parts=[T.Part(inline_data=T.Blob(data=tone[i:i + 4800], mime_type="audio/pcm;rate=24000"))]))))
        await self.q.put(T.LiveServerMessage(server_content=T.LiveServerContent(
            output_transcription=T.Transcription(text="Dạ, Nhi nghe rồi ạ."))))
        await self.q.put(T.LiveServerMessage(server_content=T.LiveServerContent(turn_complete=True)))

    async def receive(self):
        while True:
            m = await self.q.get()
            yield m
            if m.server_content and m.server_content.turn_complete:
                return


# ---------------------------------------------------------------- chay
async def handler(ws):
    peer = ws.remote_address
    dev = ws.request.headers.get("Device-Id", "?") if getattr(ws, "request", None) else "?"
    log.info("Ket noi moi tu %s (Device-Id %s)", peer, dev)
    if ALLOWED and dev.lower() not in ALLOWED and peer[0] != "127.0.0.1":
        log.warning("Tu choi thiet bi la %s", dev)
        await ws.close(4003, "not allowed")
        return
    try:
        await NhiSession(ws).run()
    except Exception:
        log.exception("Phien bi loi")


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")
    if not MOCK and not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("Chua co GEMINI_API_KEY (xem file gemini.env)")
    log.info("Nhi-Live nghe o cong %d, model %s (du phong %s), giong %s%s", PORT, MODEL,
             FALLBACK_MODEL, VOICE, " [GEMINI GIA]" if MOCK else "")
    async with websockets.serve(handler, "0.0.0.0", PORT, max_size=2 ** 20, ping_interval=20):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
