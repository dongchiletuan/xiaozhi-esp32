#!/bin/bash
# Cap nhat Nhi-Live de Nhi nhan ra ai dang noi (dung Nhi-Giong).
# Chay tren server:  bash ~/nhi-giong/nang_cap_nhi_live.sh
set -e
cd ~/nhi-live
STAMP=$(date +%Y%m%d-%H%M%S)
URL=https://raw.githubusercontent.com/dongchiletuan/xiaozhi-esp32/claude/project-thread-o46g5x/nhi-live
cp nhi_live.py nhi_live.py.bak-$STAMP
cp docker-compose.yml docker-compose.yml.bak-$STAMP
curl -fsS -o nhi_live.py.moi $URL/nhi_live.py && mv nhi_live.py.moi nhi_live.py
echo "Da tai nhi_live.py moi (ban cu: nhi_live.py.bak-$STAMP)"
# Them 2 dong vao docker-compose.yml neu chua co (giu nguyen cac chinh sua cua anh)
python3 - <<'PY'
import re
p = "docker-compose.yml"
s = open(p, encoding="utf-8").read()
if "host.docker.internal" not in s:
    s = re.sub(r"^(\s*)volumes:", r'\1extra_hosts:\n\1  - "host.docker.internal:host-gateway"\n\1volumes:', s, count=1, flags=re.M)
if "/app/giong" not in s:
    s = re.sub(r"^(\s*)- \.\./xiaozhi-server/data:/app/data:ro.*$", r"\g<0>\n\1- ../nhi-giong/data:/app/giong:ro", s, count=1, flags=re.M)
open(p, "w", encoding="utf-8").write(s)
print("Da sua docker-compose.yml")
PY
grep -n -A1 "extra_hosts\|/app/giong" docker-compose.yml
docker compose up -d --build
sleep 3
docker logs --tail 5 nhi-live
echo "Xong. Neu muon quay lai ban cu: cp nhi_live.py.bak-$STAMP nhi_live.py && cp docker-compose.yml.bak-$STAMP docker-compose.yml && docker compose up -d --build"
