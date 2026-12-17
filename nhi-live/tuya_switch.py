# Bat/tat cong tac Tuya (Smart Life) cho Bon qua Tuya Cloud API.
# Khoa luu o data/.tuya.json: {"id": "...", "secret": "...", "base": "https://..."}
# Chay thu tren server:  python3 tuya_switch.py            -> tim trung tam du lieu, liet ke thiet bi
#                        python3 tuya_switch.py on "phong khach"
import hashlib, hmac, json, os, sys, time, unicodedata, urllib.request, urllib.error

BASES = [
    "https://openapi-sg.iotbing.com",   # Singapore
    "https://openapi.tuyaus.com",       # Western America
    "https://openapi-ueaz.tuyaus.com",  # Eastern America
    "https://openapi.tuyaeu.com",       # Central Europe
    "https://openapi-weaz.tuyaeu.com",  # Western Europe
    "https://openapi.tuyain.com",       # India
    "https://openapi.tuyacn.com",       # China
]
CFG_PATHS = [
    "/opt/xiaozhi-esp32-server/data/.tuya.json",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", ".tuya.json"),
]
_token = {"value": None, "exp": 0}
_devices = {"list": None, "time": 0}


def _cfg_path():
    for p in CFG_PATHS:
        if os.path.exists(p):
            return p
    raise RuntimeError("chua co file data/.tuya.json")


def _load():
    with open(_cfg_path()) as f:
        return json.load(f)


def _call(cfg, base, method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else b""
    t = str(int(time.time() * 1000))
    s2s = "\n".join([method, hashlib.sha256(data).hexdigest(), "", path])
    msg = cfg["id"] + (token or "") + t + s2s
    sign = hmac.new(cfg["secret"].encode(), msg.encode(), hashlib.sha256).hexdigest().upper()
    headers = {"client_id": cfg["id"], "sign": sign, "t": t, "sign_method": "HMAC-SHA256",
               "nonce": "", "Content-Type": "application/json"}
    if token:
        headers["access_token"] = token
    req = urllib.request.Request(base + path, data=data if body is not None else None,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"success": False, "msg": "HTTP %d" % e.code}
    except Exception as e:
        return {"success": False, "msg": str(e)}


def _get_token(cfg, base):
    if _token["value"] and time.time() < _token["exp"]:
        return _token["value"]
    r = _call(cfg, base, "GET", "/v1.0/token?grant_type=1")
    if not r.get("success"):
        raise RuntimeError("Tuya tu choi dang nhap: %s (code %s)" % (r.get("msg"), r.get("code")))
    _token["value"] = r["result"]["access_token"]
    _token["exp"] = time.time() + int(r["result"].get("expire_time", 3600)) - 120
    return _token["value"]


def _api(cfg, method, path, body=None):
    base = cfg["base"]
    r = _call(cfg, base, method, path, body, _get_token(cfg, base))
    if not r.get("success") and r.get("code") in (1010, 1011):  # token het han
        _token["value"] = None
        r = _call(cfg, base, method, path, body, _get_token(cfg, base))
    return r


def _list_devices(cfg, force=False):
    if not force and _devices["list"] is not None and time.time() - _devices["time"] < 300:
        return _devices["list"]
    devs, row = [], ""
    for _ in range(10):
        q = ("last_row_key=%s&" % row if row else "") + "size=50"
        r = _api(cfg, "GET", "/v1.0/iot-01/associated-users/devices?" + q)
        if not r.get("success"):
            raise RuntimeError("khong lay duoc danh sach thiet bi: %s (code %s)" % (r.get("msg"), r.get("code")))
        res = r.get("result") or {}
        devs += res.get("devices") or []
        row = res.get("last_row_key") or ""
        if not res.get("has_more") or not row:
            break
    _devices["list"], _devices["time"] = devs, time.time()
    return devs


def _switch_codes(dev):
    codes = []
    for s in dev.get("status") or []:
        c = s.get("code", "")
        if c.startswith("switch") and "backlight" not in c and isinstance(s.get("value"), bool):
            codes.append(c)
    return codes


def _norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


GENERIC = {"den", "cong", "tac", "bong", "cai", "cua", "o", "trong", "nha", "bat", "tat", "smart", "switch", "light"}


def _pick(devs, query):
    switches = [d for d in devs if _switch_codes(d)]
    if not switches:
        return None, "Không thấy công tắc nào trong tài khoản Smart Life."
    words = [w for w in _norm(query).split() if w not in GENERIC]
    if not words:
        if len(switches) == 1:
            return switches[0], None
        return None, "Có nhiều công tắc: " + ", ".join(d.get("name", "?") for d in switches) + ". Hỏi người dùng muốn bật cái nào."
    scored = sorted(((sum(w in _norm(d.get("name")).split() for w in words), d) for d in switches),
                    key=lambda x: -x[0])
    if scored[0][0] == 0:
        if len(switches) == 1:
            return switches[0], None
        return None, "Không có thiết bị tên '%s'. Các công tắc đang có: %s." % (
            query, ", ".join(d.get("name", "?") for d in switches))
    return scored[0][1], None


def control(action, device="", gang=0):
    cfg = _load()
    dev, err = _pick(_list_devices(cfg), device)
    if err:
        return err
    name = dev.get("name", "thiết bị")
    if not dev.get("online", True):
        return "Công tắc %s đang mất mạng (offline), không điều khiển được." % name
    codes = _switch_codes(dev)
    if gang and 1 <= gang <= len(codes):
        codes = [codes[gang - 1]]
    value = action == "on"
    r = _api(cfg, "POST", "/v1.0/iot-03/devices/%s/commands" % dev["id"],
             {"commands": [{"code": c, "value": value} for c in codes]})
    if not r.get("success"):
        return "Tuya báo lỗi khi điều khiển %s: %s (code %s)" % (name, r.get("msg"), r.get("code"))
    for s in dev.get("status") or []:
        if s.get("code") in codes:
            s["value"] = value
    return "Đã %s %s." % ("bật" if value else "tắt", name)


# ---------- Phan dang ky cho xiaozhi-server ----------
try:
    import asyncio
    from plugins_func.register import register_function, ToolType, ActionResponse, Action

    TUYA_SWITCH_DESC = {
        "type": "function",
        "function": {
            "name": "tuya_switch",
            "description": "Bật hoặc tắt đèn, công tắc thông minh trong nhà (Smart Life/Tuya). "
                           "Dùng khi người dùng nói 'bật đèn phòng khách', 'tắt đèn', 'tắt công tắc phòng ngủ'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["on", "off"], "description": "on = bật, off = tắt"},
                    "device": {"type": "string", "description": "Tên đèn/phòng người dùng nói, ví dụ 'phòng khách'. Để trống nếu không nói."},
                    "gang": {"type": "integer", "description": "Số thứ tự nút trên công tắc nhiều nút (1, 2, 3). 0 = tất cả."},
                },
                "required": ["action"],
            },
        },
    }

    @register_function("tuya_switch", TUYA_SWITCH_DESC, ToolType.SYSTEM_CTL)
    async def tuya_switch(conn, action: str = "on", device: str = "", gang: int = 0):
        try:
            text = await asyncio.to_thread(control, action, device or "", int(gang or 0))
        except Exception as e:
            text = "Không điều khiển được đèn: %s" % e
        return ActionResponse(Action.REQLLM, text, None)
except ImportError:
    pass


if __name__ == "__main__":
    if len(sys.argv) >= 2:
        print(control(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""))
        sys.exit()
    path = _cfg_path()
    cfg = _load()
    found = None
    for base in BASES:
        r = _call(cfg, base, "GET", "/v1.0/token?grant_type=1")
        if not r.get("success"):
            print("  %-34s dang nhap loi: %s (code %s)" % (base, r.get("msg"), r.get("code")))
            continue
        cfg["base"] = base
        _token["value"] = None
        try:
            devs = _list_devices(cfg, force=True)
        except Exception as e:
            print("  %-34s dang nhap OK, nhung %s" % (base, e))
            continue
        print("  %-34s OK, %d thiet bi" % (base, len(devs)))
        if devs:
            found = (base, devs)
            break
    if not found:
        print("KHONG TIM THAY THIET BI. Gui dong loi o tren cho Claude.")
        sys.exit(1)
    cfg["base"] = found[0]
    with open(path, "w") as f:
        json.dump(cfg, f)
    print("\nThiet bi trong tai khoan Smart Life:")
    for d in found[1]:
        print("  - %s | %s | %s | nut: %s" % (d.get("name"), d.get("category"),
              "online" if d.get("online") else "OFFLINE", ", ".join(_switch_codes(d)) or "-"))
