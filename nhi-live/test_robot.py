# -*- coding: utf-8 -*-
"""
Robot gia de thu Nhi-Live ma khong can robot that.

  python3 test_robot.py cau-hoi.wav                 # noi cau trong file wav, luu tra loi ra tra-loi.wav
  python3 test_robot.py cau-hoi.wav --mode manual   # thu che do on ao (giu tay tren dau)
  python3 test_robot.py --text "Nhi oi, co nguoi dang xoa dau Nhi day"   # thu su kien xoa dau

Robot gia co 2 cong cu: self.bon.dance va self.tv.turn_on (chi in ra man hinh).
"""
import argparse
import asyncio
import json
import time
import wave

import numpy as np
import opuslib
import websockets

FAKE_TOOLS = [
    {"name": "self.bon.dance", "description": "Nhi nhảy một điệu ngắn.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "self.tv.turn_on", "description": "Bật tivi LG trong phòng khách.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def load_wav(path):
    with wave.open(path) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        data = w.readframes(w.getnframes())
    if width != 2:
        raise SystemExit("Can file wav 16-bit")
    x = np.frombuffer(data, dtype=np.int16).astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != 16000:
        n = int(len(x) * 16000 / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x.astype(np.int16)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", nargs="?")
    ap.add_argument("--url", default="ws://127.0.0.1:8001/xiaozhi/v1/")
    ap.add_argument("--mode", default="auto", choices=["auto", "manual"])
    ap.add_argument("--text", help="gui su kien chu (nhu xoa dau) thay vi giong noi")
    ap.add_argument("--out", default="tra-loi.wav")
    a = ap.parse_args()
    if not a.wav and not a.text:
        ap.error("can file wav hoac --text")

    enc = opuslib.Encoder(16000, 1, opuslib.APPLICATION_VOIP)
    dec = opuslib.Decoder(24000, 1)
    reply = bytearray()
    state = {"speaking": False, "done": asyncio.Event(), "t_end": None, "t_first": None}
    headers = {"Device-Id": "aa:bb:cc:dd:ee:ff", "Client-Id": "test-robot", "Protocol-Version": "1"}

    async with websockets.connect(a.url, additional_headers=headers, max_size=2 ** 20) as ws:
        await ws.send(json.dumps({"type": "hello", "version": 1, "features": {"mcp": True},
                                  "transport": "websocket",
                                  "audio_params": {"format": "opus", "sample_rate": 16000,
                                                   "channels": 1, "frame_duration": 60}}))

        async def rx():
            async for m in ws:
                if isinstance(m, bytes):
                    if state["t_first"] is None:
                        state["t_first"] = time.monotonic()
                    reply.extend(dec.decode(m, 1440))
                    continue
                j = json.loads(m)
                t = j.get("type")
                if t == "hello":
                    print("[server] hello, am thanh ra", j.get("audio_params"))
                elif t == "mcp":
                    p = j["payload"]
                    meth, mid = p.get("method"), p.get("id")
                    if meth == "initialize":
                        res = {"protocolVersion": "2024-11-05", "serverInfo": {"name": "robot-gia"}}
                    elif meth == "tools/list":
                        res = {"tools": FAKE_TOOLS, "nextCursor": ""}
                    elif meth == "tools/call":
                        print("[cong cu] robot duoc goi:", p["params"])
                        res = {"content": [{"type": "text", "text": "true"}], "isError": False}
                    else:
                        continue
                    await ws.send(json.dumps({"type": "mcp", "payload": {"jsonrpc": "2.0", "id": mid, "result": res}}))
                elif t == "tts":
                    if j["state"] == "start":
                        state["speaking"] = True
                        print("[nhi] bat dau noi")
                    elif j["state"] == "stop":
                        state["speaking"] = False
                        print("[nhi] noi xong")
                        state["done"].set()
                    else:
                        print("[nhi] chu:", j.get("text"))
                elif t == "stt":
                    print("[nghe duoc]", j.get("text"))
                elif t == "alert":
                    print("[canh bao]", j)
                    state["done"].set()

        task = asyncio.create_task(rx())
        await asyncio.sleep(1.0)
        if a.text:
            await ws.send(json.dumps({"type": "listen", "state": "detect", "text": a.text}))
            await ws.send(json.dumps({"type": "listen", "state": "start", "mode": a.mode}))
        else:
            pcm = load_wav(a.wav)
            await ws.send(json.dumps({"type": "listen", "state": "start", "mode": a.mode}))
            t0 = time.monotonic()
            frames = [pcm[i:i + 960] for i in range(0, len(pcm), 960)]
            frames += [np.zeros(960, np.int16)] * 50          # 3 giay im lang sau cau noi
            for i, f in enumerate(frames):
                if state["speaking"]:
                    break
                if len(f) < 960:
                    f = np.pad(f, (0, 960 - len(f)))
                await ws.send(enc.encode(f.tobytes(), 960))
                if i == len(pcm) // 960:
                    state["t_end"] = time.monotonic()
                    if a.mode == "manual":
                        await ws.send(json.dumps({"type": "listen", "state": "stop"}))
                        break
                await asyncio.sleep(max(0, t0 + (i + 1) * 0.06 - time.monotonic()))
        try:
            await asyncio.wait_for(state["done"].wait(), 40)
        except asyncio.TimeoutError:
            print("Het 40 giay ma Nhi chua tra loi xong")
        if state["t_end"] and state["t_first"]:
            print("Tu luc noi xong den luc co tieng Nhi: %.2f s" % (state["t_first"] - state["t_end"]))
        await asyncio.sleep(0.5)
        task.cancel()

    if reply:
        with wave.open(a.out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(bytes(reply))
        print("Da luu tieng Nhi vao", a.out, "(%.1f giay)" % (len(reply) / 48000))


if __name__ == "__main__":
    asyncio.run(main())
