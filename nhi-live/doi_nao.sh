#!/bin/bash
# Doi "bo nao" cua Nhi:
#   bash ~/nhi-live/doi_nao.sh live   -> Nhi dung Gemini Live (cong 8001)
#   bash ~/nhi-live/doi_nao.sh cu     -> Nhi ve he thong cu Groq + NVIDIA + Google TTS (cong 8000)
# Sau khi doi: tat/bat lai Nhi de Nhi hoi lai dia chi server.
CFG=~/xiaozhi-server/data/.config.yaml
case "$1" in
  live) FROM=8000; TO=8001 ;;
  cu)   FROM=8001; TO=8000 ;;
  *) echo "Cach dung: bash $0 live   hoac   bash $0 cu"; exit 1 ;;
esac
if grep -q "websocket: *ws://.*:$TO/xiaozhi/v1/" "$CFG"; then
  echo "Nhi da dang o cong $TO roi."
elif grep -q "websocket: *ws://.*:$FROM/xiaozhi/v1/" "$CFG"; then
  cp "$CFG" "$CFG.bak-doinao"
  sed -i "s#\(websocket: *ws://[^ ]*\):$FROM/xiaozhi/v1/#\1:$TO/xiaozhi/v1/#" "$CFG"
  cd ~/xiaozhi-server && docker compose restart xiaozhi-esp32-server
else
  echo "Khong thay dong 'websocket: ws://...:$FROM/xiaozhi/v1/' trong $CFG."
  echo "Hay gui Claude ket qua lenh: grep -n -A4 '^server:' $CFG"
  exit 1
fi
grep -n "websocket:" "$CFG"
echo "Xong. Gio tat/bat lai Nhi (gat cong tac) de Nhi nhan dia chi moi."
