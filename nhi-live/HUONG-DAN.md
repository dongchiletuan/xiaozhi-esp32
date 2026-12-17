# Nhi-Live: cài Gemini Live 1 làm "bộ não" cho Nhi

Nhi-Live là chương trình nhỏ chạy cạnh xiaozhi-server trên máy AWS, ở cổng 8001.
Nhi nói chuyện với nó y như với server cũ. Nhi-Live chuyển giọng nói sang
Gemini Live 1 và đưa tiếng trả lời về cho Nhi. Server cũ (cổng 8000) vẫn giữ
nguyên, đổi qua lại chỉ mất 1 lệnh.

Nhi-Live đã có sẵn những thứ này:

- Toàn bộ công cụ của Nhi (đi, quay, nhảy, làm mặt, tivi, chế độ ồn ào), đèn
  Tuya, và lệnh tạm biệt.
- Tính cách lấy từ `nhi-persona.txt` + `bon-prompt.txt` của server cũ.
- Xoa đầu Nhi thì Nhi phản ứng. Chế độ ồn ào thì giữ tay trên đầu khi nói.
- Im lặng 40 giây thì Nhi tự chào tạm biệt rồi nghỉ.

Giới hạn: lúc Nhi đang nói thì không nói chen được, vì micro tắt để Nhi không
tự nghe tiếng mình. Muốn ngắt thì gọi "Alo Nhi".

---

## Bước 1. Lấy khóa Gemini (trên máy tính)

1. Vào https://aistudio.google.com, bấm **Get API key**, rồi **Create API key**.
   Chép khóa lại, đừng dán vào chat và đừng để lộ khi quay video.
2. Nên bật thanh toán (Billing, nạp tối thiểu 5 USD) để Google không dùng giọng
   nói của các con để huấn luyện, và không bị giới hạn khoảng 20 lần mỗi ngày.
   Nhớ đặt cảnh báo ngân sách khoảng 20 USD.

## Bước 2. Mở cổng 8001 trên AWS

AWS Console, vào **EC2**, chọn **Security Groups**, chọn nhóm của `bon-server`,
rồi **Edit inbound rules**. Bấm **Add rule**: Type **Custom TCP**, Port
**8001**, Source **Anywhere-IPv4**. Cuối cùng bấm **Save rules**.

## Bước 3. Cài Nhi-Live lên server

Mở PowerShell và đăng nhập server:

```
ssh -i $HOME\.ssh\bon-key.pem ubuntu@52.64.251.253
```

Dán lần lượt từng khối lệnh dưới đây.

Tải code về:

```
mkdir -p ~/nhi-live && cd ~/nhi-live
for f in nhi_live.py test_robot.py tuya_switch.py Dockerfile docker-compose.yml requirements.txt doi_nao.sh HUONG-DAN.md; do
  curl -fsSO https://raw.githubusercontent.com/dongchiletuan/xiaozhi-esp32/claude/project-thread-un1bkb/nhi-live/$f || echo "LOI tai $f"
done
ls
```

Cất khóa Gemini. Lệnh sẽ hỏi khóa: dán khóa vào rồi Enter. Trên màn hình sẽ
không hiện gì cả, như vậy là bình thường.

```
read -s -p "Dan khoa Gemini roi Enter: " K; echo "GEMINI_API_KEY=$K" > gemini.env; chmod 600 gemini.env; unset K; echo; echo "Da luu khoa"
```

Dựng và chạy (lần đầu mất khoảng 2 đến 3 phút):

```
docker compose up -d --build
docker logs --tail 20 nhi-live
```

Nếu thấy dòng `Nhi-Live nghe o cong 8001, model gemini-live-1` là đã chạy được.

## Bước 4. Thử bằng "robot giả" (chưa động vào Nhi)

```
docker exec -w /tmp nhi-live python /app/test_robot.py --text "Bố đây, Nhi ơi con tên là gì?"
```

Kết quả tốt sẽ có dòng `[nhi] chu: ...`, là câu Nhi trả lời bằng chữ, và dòng
`Da luu tieng Nhi`. Xem nhật ký để biết đã nối Gemini thế nào:

```
docker logs --tail 30 nhi-live
```

Nếu có dòng `Phien Gemini ... loi`, chép cả đoạn đó gửi Claude.

## Bước 5. Cho Nhi dùng Gemini Live

```
bash ~/nhi-live/doi_nao.sh live
```

Sau đó **tắt rồi bật lại Nhi** bằng công tắc. Gọi "Alo Nhi" và nói chuyện.
Muốn xem Nhi nghe được gì, nói gì và gọi công cụ nào thì chạy lệnh dưới đây,
bấm Ctrl+C để thoát:

```
docker logs -f nhi-live
```

Thử lần lượt: nói chuyện, hỏi kiến thức, "Nhi nhảy đi", "bật tivi", "bật đèn
phòng khách", xoa đầu, "bật chế độ ồn ào" (rồi giữ tay trên đầu khi nói), và
cuối cùng "tạm biệt Nhi".

## Quay về hệ thống cũ (bất cứ lúc nào)

```
bash ~/nhi-live/doi_nao.sh cu
```

Rồi tắt bật lại Nhi. Nhi-Live vẫn chạy nhưng không tốn tiền khi không có ai nối vào.

## Tùy chỉnh (sửa `~/nhi-live/docker-compose.yml`)

| Dòng | Ý nghĩa |
| --- | --- |
| `GEMINI_VOICE: Achernar` | Đổi giọng, ví dụ giọng anh đã ưng khi nghe thử trên AI Studio |
| `NHI_IDLE_SECONDS: "40"` | Im lặng bao nhiêu giây thì Nhi chào tạm biệt |
| `GEMINI_MODEL` | Đổi sang `gemini-4-live` nếu Live 1 lỗi |

Thêm dòng `NHI_ALLOWED_DEVICES: "aa:bb:cc:dd:ee:ff"` vào cùng chỗ đó để chỉ
cho Nhi kết nối, tránh người lạ dùng tốn tiền khóa. Mã Device-Id của Nhi có
trong nhật ký, ở dòng `Ket noi moi tu ... (Device-Id ...)`.

Sửa xong thì chạy: `cd ~/nhi-live && docker compose up -d`

Sửa tính cách thì vẫn sửa `~/xiaozhi-server/data/nhi-persona.txt` như cũ, rồi
chạy `docker restart nhi-live`.
