# Nhi-Giong: để Nhi nhận ra ai đang nói

Nhi-Giong là chương trình nhỏ chạy cạnh xiaozhi-server trên máy AWS, ở cổng 8005.
Mỗi lần Nhi nghe một câu, server hỏi Nhi-Giong xem đó là giọng của ai, song song
với lúc chuyển giọng thành chữ, nên Nhi không chậm thêm (mỗi câu mất khoảng 0,05 giây).
Biết người nói rồi, Nhi sẽ xưng "con" với bố mẹ và "em" với anh Kê, anh Ngô.

- Nhẹ: khoảng 170 MB RAM, không cần MySQL như bản gốc của xiaozhi.
- Giọng mẫu và các câu Nhi vừa nghe chỉ nằm trên server của mình (thư mục `~/nhi-giong/data`).
- Dùng được với cả não mới **Nhi-Live** (Gemini Live, cổng 8001) và não cũ (xiaozhi-server, cổng 8000).
  Giọng mẫu dùng chung cho cả hai, dạy một lần là đủ.

---

## Bước 1. Đăng nhập server và xem còn đủ RAM

Mở PowerShell:

```
ssh -i $HOME\.ssh\bon-key.pem ubuntu@52.64.251.253
```

```
free -m
```

Nhìn cột **available** ở dòng **Mem**: cần trên 300. Nếu thấp hơn, chụp màn hình gửi Claude trước.

## Bước 2. Tải và chạy Nhi-Giong

```
mkdir -p ~/nhi-giong && cd ~/nhi-giong
for f in app.py ui.html Dockerfile docker-compose.yml requirements.txt noi_nhi_giong.py nang_cap_nhi_live.sh HUONG-DAN.md; do
  curl -fsSO https://raw.githubusercontent.com/dongchiletuan/xiaozhi-esp32/claude/project-thread-o46g5x/nhi-giong/$f || echo "LOI tai $f"
done
ls
```

Dựng và chạy (lần đầu mất khoảng 2 phút):

```
docker compose up -d --build
docker logs --tail 10 nhi-giong
```

Thấy dòng `Nhi-Giong dang chay. Khoa: ...` là được. Khóa này chỉ dùng trong server
nhà mình, nhưng cũng đừng để lộ khi quay video.

## Bước 3a. Nối Nhi-Giong vào não mới Nhi-Live

```
bash ~/nhi-giong/nang_cap_nhi_live.sh
```

Script sao lưu `nhi_live.py` và `docker-compose.yml` cũ, tải `nhi_live.py` mới, thêm 2 dòng
vào `docker-compose.yml` (các chỉnh sửa trước đây của anh như giọng, Device-Id vẫn giữ nguyên),
rồi dựng lại Nhi-Live.

Cách Nhi-Live làm: khi một người nói được khoảng 1 giây, Nhi-Live hỏi Nhi-Giong xem là ai.
Nếu là người khác với lúc trước, nó báo Gemini "[Người đang nói với Nhi lúc này là Anh Kê.]"
**ngay trong lúc anh Kê còn đang nói**, nên câu trả lời của Nhi đã xưng hô đúng.
Câu quá ngắn (dưới 1 giây, như "Dạ", "Ừ") thì Nhi coi như vẫn là người vừa nói.

## Bước 3b. Nối Nhi-Giong vào não cũ (nên làm luôn, để đổi não lúc nào cũng được)

```
cd ~/xiaozhi-server && python3 ~/nhi-giong/noi_nhi_giong.py
```

Script tự sao lưu trước khi sửa, rồi làm 3 việc:

1. Thêm danh sách cả nhà (bố, mẹ, anh Kê, anh Ngô) vào `data/.config.yaml`.
2. Thêm quy tắc số 8 vào `data/bon-prompt.txt`: xưng hô theo người đang nói.
3. Sửa một chỗ nhỏ trong server để Nhi được báo tên **mỗi khi đổi người nói**.
   Bản gốc chỉ báo tên lần đầu mỗi người xuất hiện, nên khi bố và anh Kê nói xen kẽ,
   Nhi sẽ không biết ai là ai.

Khởi động lại server rồi kiểm tra:

```
docker compose up -d --force-recreate xiaozhi-esp32-server
sleep 8; docker logs xiaozhi-esp32-server 2>&1 | grep -a "声纹" | tail -3
```

Thấy chữ `声纹识别已启用` (nghĩa là "đã bật nhận diện giọng") là được.
Nếu thấy `不可用` hoặc `禁用` thì chụp màn hình gửi Claude.

## Bước 4. Mở trang "Nhi nhớ giọng cả nhà"

Trang này không mở ra Internet. Anh vào bằng một "đường hầm" SSH từ máy tính.

1. Mở **một cửa sổ PowerShell mới** và để nguyên cửa sổ đó trong lúc dùng trang:

   ```
   ssh -i $HOME\.ssh\bon-key.pem -L 8005:localhost:8005 ubuntu@52.64.251.253
   ```

2. Trong cửa sổ đó, lấy khóa:

   ```
   cat ~/nhi-giong/data/.key
   ```

3. Mở Chrome, vào địa chỉ sau, thay `KHOA` bằng khóa vừa lấy:

   ```
   http://localhost:8005/voiceprint/ui?key=KHOA
   ```

## Bước 5. Dạy Nhi nhớ giọng từng người

1. Từng người nói chuyện với Nhi như bình thường, mỗi người **5 đến 6 câu**, câu dài
   một chút (2 đến 5 giây), ví dụ "Nhi ơi, hôm nay ở nhà con đã làm những gì rồi?".
   Đứng ở chỗ hay nói chuyện với Nhi nhất. Lúc này Nhi chưa biết ai, nên sẽ xưng "Nhi".
2. Trên trang, bấm **Tải lại**. Mục 1 hiện các câu Nhi vừa nghe. Bấm ▶ nghe lại,
   chọn đúng người ở cột "Đây là giọng của", rồi bấm **Ghi nhớ**.
   Bỏ qua câu có hai người nói cùng lúc hoặc có nhiều tiếng ồn.
3. Ghi nhớ xong cho cả nhà, bấm **Chấm lại các câu theo giọng mới**. Cột "Nhi đoán"
   hiện tên kèm điểm. Màu xanh (từ 0,50 trở lên) là Nhi chắc chắn.

Không cần khởi động lại gì, giọng mới có hiệu lực ngay.

## Bước 6. Thử

Xem Nhi-Live nhận ra ai (bấm Ctrl+C để thoát):

```
docker logs -f nhi-live 2>&1 | grep -E "Giong|Bao Gemini|Nguoi noi|Nhi:"
```

Dòng `Giong som (1.6 s): Anh Kê 0.60` là Nhi đoán, `Bao Gemini: ...` là lúc Nhi-Live báo cho Gemini.
Nếu thấy Nhi **trả lời hai lần liền** hoặc **cắt ngang lời** ngay khi có dòng `Bao Gemini`,
chép đoạn nhật ký gửi Claude. Trong lúc chờ, tắt nhận giọng cho Nhi-Live bằng cách thêm dòng
`NHI_GIONG_KEY_FILE: /khong-co` vào mục `environment:` của `~/nhi-live/docker-compose.yml`
rồi chạy `cd ~/nhi-live && docker compose up -d`.

- Bố hỏi: "Nhi ơi, con có biết ai đang nói chuyện với con không?"
- Rồi anh Kê nói một câu. Nhi phải xưng "em" với anh Kê.

Mở trang, bấm **Tải lại** để xem Nhi đoán từng câu là ai và được bao nhiêu điểm.

**Chỉnh độ khó tính**: não cũ dùng dòng `similarity_threshold: 0.5` trong `~/xiaozhi-server/data/.config.yaml`.
Nhi-Live dùng dòng `NHI_GIONG_THRESHOLD: "0.5"` (thêm vào mục `environment:` của `~/nhi-live/docker-compose.yml`,
rồi `cd ~/nhi-live && docker compose up -d`).

- Nhi gọi **nhầm người**: thêm mẫu cho hai người bị nhầm. Nếu vẫn nhầm thì nâng lên 0.55 hoặc 0.6.
- Nhi hay **không nhận ra** (xưng "Nhi"): thêm mẫu, hoặc hạ xuống 0.45.
- Sửa xong não cũ thì chạy lại lệnh `docker compose up -d --force-recreate xiaozhi-esp32-server`.

Lưu ý: hai anh em giọng còn trẻ con và giống nhau, nên có thể cần nhiều mẫu hơn bố mẹ.
Giọng các con thay đổi theo tuổi, vài tháng một lần nên thêm vài mẫu mới.

## Gỡ bỏ hoặc xoá dữ liệu

Tắt nhận diện giọng, quay về như cũ:

```
cd ~/xiaozhi-server && python3 ~/nhi-giong/noi_nhi_giong.py --go
docker compose up -d --force-recreate xiaozhi-esp32-server
```

Xoá các câu Nhi vừa nghe (trang chỉ giữ 80 câu gần nhất): `rm ~/nhi-giong/data/recent/*`

Xoá toàn bộ giọng đã nhớ: `rm -r ~/nhi-giong/data/voiceprints.json ~/nhi-giong/data/enrolled`
rồi `cd ~/nhi-giong && docker compose restart`.
