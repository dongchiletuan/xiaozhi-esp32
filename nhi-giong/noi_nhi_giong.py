# -*- coding: utf-8 -*-
"""
Noi dich vu Nhi-Giong (nhan ra ai dang noi) vao xiaozhi-server.
Chay tren server AWS:   cd ~/xiaozhi-server && python3 ~/nhi-giong/noi_nhi_giong.py
Lam 3 viec (deu co ban sao luu truoc khi sua):
  1) Them muc "voiceprint" vao data/.config.yaml (dia chi + danh sach ca nha)
  2) Them quy tac xung ho theo nguoi noi vao data/bon-prompt.txt
  3) Sua 1 cho trong receiveAudioHandle.py de Nhi duoc bao ten MOI KHI DOI NGUOI NOI
     (ban goc chi bao ten lan dau moi nguoi xuat hien -> bo va anh Ke noi xen ke thi Nhi khong biet)
Muon go bo: python3 ~/nhi-giong/noi_nhi_giong.py --go
"""
import os, re, shutil, subprocess, sys, time
from pathlib import Path

SERVER = Path.home() / "xiaozhi-server"
GIONG = Path.home() / "nhi-giong"
CFG = SERVER / "data" / ".config.yaml"
PROMPT = SERVER / "data" / "bon-prompt.txt"
COMPOSE = SERVER / "docker-compose.yml"
PATCH_DIR = SERVER / "patches"
RAH = PATCH_DIR / "receiveAudioHandle.py"
CONTAINER = "xiaozhi-esp32-server"
STAMP = time.strftime("%Y%m%d-%H%M%S")

CA_NHA = [
    # speaker_id, ten Nhi goi, mo ta (Nhi doc duoc, giup xung ho dung)
    "bo,Bố Tuấn,bố của Nhi; Nhi xưng con, gọi bố",
    "me,Mẹ Quỳnh,mẹ của Nhi; Nhi xưng con, gọi mẹ",
    "anh_ke,Anh Kê,anh cả của Nhi; Nhi xưng em, gọi anh Kê",
    "anh_ngo,Anh Ngô,anh hai của Nhi; Nhi xưng em, gọi anh Ngô",
]
NGUONG = 0.5  # diem giong toi thieu de tin la nguoi do (0.0-1.0)

QUY_TAC = (
    "8. Lời người dùng có thể ở dạng {\"speaker\":\"Tên\",\"content\":\"lời nói\"}: Nhi đã nhận ra giọng người đang nói. "
    "Hãy xưng hô theo đúng người đó (bố, mẹ: xưng con; anh Kê, anh Ngô: xưng em) và chỉ trả lời phần content. "
    "Lượt nào không có tên thì vẫn là người vừa nói lượt trước. Nếu speaker là \"未知说话人\" thì Nhi chưa nhận ra giọng: xưng \"Nhi\", "
    "không đoán tên, không bao giờ đọc chữ đó ra. Không cần gọi tên người nói ở mọi câu. "
    "Khi được hỏi \"Nhi có biết ai đang nói không\" thì trả lời theo tên đã nhận ra."
)
DANH_DAU = "# --- nhi-giong ---"


def run(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def backup(p: Path):
    if p.exists():
        shutil.copy2(p, p.with_name(p.name + f".bak-giong-{STAMP}"))


def host_ip():
    ip = run("hostname -I").stdout.split()
    return ip[0] if ip else "172.17.0.1"


def key():
    k = GIONG / "data" / ".key"
    if not k.exists():
        sys.exit("Chua thay ~/nhi-giong/data/.key. Hay chay buoc 'docker compose up -d --build' trong ~/nhi-giong truoc.")
    return k.read_text().strip()


def sua_config():
    s = CFG.read_text(encoding="utf-8")
    s = re.sub(rf"\n?{DANH_DAU}.*?{DANH_DAU} end\n?", "\n", s, flags=re.S)
    if re.search(r"^voiceprint:", s, flags=re.M):
        sys.exit("data/.config.yaml da co muc 'voiceprint:' (khong phai do script nay them). Hay xoa muc do roi chay lai.")
    url = f"http://{host_ip()}:8005/voiceprint/health?key={key()}"
    block = [f"\n{DANH_DAU}", "voiceprint:", f"  url: {url}", "  speakers:"]
    block += [f'    - "{x}"' for x in CA_NHA]
    block += [f"  similarity_threshold: {NGUONG}", f"{DANH_DAU} end", ""]
    backup(CFG)
    CFG.write_text(s.rstrip("\n") + "\n" + "\n".join(block), encoding="utf-8")
    print(f"[1] Da them voiceprint vao .config.yaml (url {url.split('?')[0]})")


def sua_prompt():
    if not PROMPT.exists():
        print("[2] Khong thay data/bon-prompt.txt -> bo qua (nho them quy tac xung ho vao prompt)")
        return
    s = PROMPT.read_text(encoding="utf-8")
    if "\"speaker\"" in s:
        print("[2] bon-prompt.txt da co quy tac nguoi noi -> giu nguyen")
        return
    backup(PROMPT)
    # chen quy tac 8 ngay sau quy tac 7
    m = re.search(r"^7\..*$", s, flags=re.M)
    s = s[: m.end()] + "\n" + QUY_TAC + s[m.end():] if m else s.rstrip() + "\n" + QUY_TAC + "\n"
    PROMPT.write_text(s, encoding="utf-8")
    print("[2] Da them quy tac 8 (xung ho theo nguoi noi) vao bon-prompt.txt")


def sua_rah():
    wd = run(f"docker exec {CONTAINER} pwd").stdout.strip() or "/opt/xiaozhi-esp32-server"
    inner = f"{wd}/core/handle/receiveAudioHandle.py"
    PATCH_DIR.mkdir(exist_ok=True)
    if not RAH.exists():
        r = run(f"docker cp {CONTAINER}:{inner} {RAH}")
        if r.returncode:
            sys.exit("Khong lay duoc receiveAudioHandle.py tu container: " + r.stderr)
        shutil.copy2(RAH, RAH.with_name("receiveAudioHandle.py.goc"))
    s = RAH.read_text(encoding="utf-8")
    if "nhi_last_speaker" not in s:
        a = "if speaker_name not in conn.introduced_speakers:"
        b = "    if speaker_name:\n        conn.current_speaker = speaker_name\n"
        if a not in s or b not in s:
            sys.exit("receiveAudioHandle.py khac phien ban du kien (v0.9.8) -> dung lai, chua sua gi file nay. Gui file cho Claude xem.")
        s = s.replace(a, 'if speaker_name != getattr(conn, "nhi_last_speaker", None):  # NHI: bao ten moi khi doi nguoi noi')
        s = s.replace(b, b + "        conn.nhi_last_speaker = speaker_name  # NHI\n")
        RAH.write_text(s, encoding="utf-8")
    print("[3] Da sua receiveAudioHandle.py (bao ten moi khi doi nguoi noi)")

    c = COMPOSE.read_text(encoding="utf-8")
    line = f"./patches/receiveAudioHandle.py:{inner}"
    if line not in c:
        m = re.search(r"^(\s*)- \./data:.*$", c, flags=re.M)
        if not m:
            sys.exit(f"Khong tim thay cho 'volumes' trong docker-compose.yml. Hay tu them dong:\n      - {line}")
        backup(COMPOSE)
        c = c[: m.end()] + f"\n{m.group(1)}- {line}" + c[m.end():]
        COMPOSE.write_text(c, encoding="utf-8")
    print("    Da gan file sua vao docker-compose.yml")


def go_bo():
    s = CFG.read_text(encoding="utf-8")
    backup(CFG)
    CFG.write_text(re.sub(rf"\n?{DANH_DAU}.*?{DANH_DAU} end\n?", "\n", s, flags=re.S), encoding="utf-8")
    c = COMPOSE.read_text(encoding="utf-8")
    COMPOSE.write_text("\n".join(l for l in c.splitlines() if "patches/receiveAudioHandle.py" not in l) + "\n", encoding="utf-8")
    print("Da go voiceprint khoi .config.yaml va docker-compose.yml (quy tac 8 trong prompt giu nguyen, vo hai).")


if __name__ == "__main__":
    os.chdir(SERVER)
    if "--go" in sys.argv:
        go_bo()
    else:
        sua_config(); sua_prompt(); sua_rah()
    print("\nXong. Khoi dong lai server:  cd ~/xiaozhi-server && docker compose up -d --force-recreate xiaozhi-esp32-server")
