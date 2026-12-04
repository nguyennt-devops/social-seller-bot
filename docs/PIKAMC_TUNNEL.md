# Chạy bot và Cloudflare Tunnel trên PIKAMC

Mô hình: `https://api.example.com` → Cloudflare Tunnel → `cloudflared` trong cùng
container PIKAMC → API local. Bot và connector dùng chung cổng hosting cấp qua `SERVER_PORT`.
Tên miền gốc hoặc các tunnel của dự án khác giữ nguyên.

Máy Windows local chỉ dùng sửa code/chuẩn bị ZIP; development tiếp tục chạy `bot.py`.
Các bước cấu hình Startup, `.env` production và chạy connector dưới đây thực hiện trên
mini server PIKAMC. Không chạy `start_pikamc.py` trên Windows local.

## 1. Tạo tunnel riêng

Trong Cloudflare, vào **Networking → Tunnels → Create a tunnel**, tạo tunnel mới cho bot.
Nếu giao diện có lựa chọn connector, chọn **Cloudflared**. Lấy token từ lệnh cài đặt
Cloudflare hiển thị (phần giá trị sau `--token`, hoặc token trong lệnh service install).
Chỉ cần token; không chạy `sudo`, không chạy `docker run` bên trong mini server.

Nguồn: [Tạo tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/),
[biến TUNNEL_TOKEN](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/).

## 2. Upload mã nguồn

Dừng server trên PIKAMC, upload bản cập nhật và giải nén trực tiếp vào `/home/container`.
Các file sau nằm ngay trong thư mục này, không lồng thêm thư mục dự án:

```text
/home/container/
  start_pikamc.py
  bot.py
  requirements.txt
  app/
  .env
  shopmail.db
  shopmail.api-key
```

Giữ `.env`, database và khóa mã hóa hiện có. ZIP triển khai không chứa các file thật này.
Nếu di chuyển dữ liệu, database và khóa phải đi cùng nhau.

## 3. Cấu hình .env

Giữ token bot, admin, ngân hàng, token Pay2S và các cấu hình khác đang dùng. Thêm/cập nhật:

```dotenv
APP_ENV=production
API_ENABLED=true
API_BASE_URL=https://api.example.com
CLOUDFLARE_TUNNEL_TOKEN=TOKEN_CUA_TUNNEL_MOI
TUNNEL_TRANSPORT_PROTOCOL=http2
```

Thay domain và token bằng giá trị của bạn. Không dán toàn bộ lệnh cài đặt vào trường token.
Không đăng token vào chat hoặc Git. Không cần `API_HOST/API_PORT` ở production.
PIKAMC cung cấp `SERVER_PORT`; nếu không có biến đó, ứng dụng dùng `PORT`, rồi cổng 8000.

## 4. Cấu hình Startup

| Mục trên panel | Giá trị |
|---|---|
| Docker image | Python 3.12 được hosting cung cấp |
| File chạy / PY_FILE | `start_pikamc.py` |
| File requirements | `requirements.txt` |
| Upload tay | Bật nếu triển khai bằng upload ZIP |
| Auto pull | Tắt nếu triển khai bằng upload ZIP |
| Tùy chỉnh lệnh | Tắt |

Nhấn **Lưu → Chạy**. Startup mặc định cài requirements rồi chạy launcher. Launcher tự
tải binary Linux amd64/arm64 chính thức, kiểm tra SHA-256, lưu cache trong `.runtime/`,
chạy bot, đợi `/health` local trả OK rồi khởi chạy connector. Không cần root hoặc systemd.

Binary được ghim ở bản `2026.11.2`, có digest từ
[release chính thức](https://github.com/cloudflare/cloudflared/releases/tag/2026.11.2).
Lần đầu cần truy cập GitHub để tải khoảng 40 MB; lần sau dùng cache đã kiểm tra checksum.
Token được truyền qua biến môi trường `TUNNEL_TOKEN`, không đưa vào command line.
Launcher mặc định dùng `http2` qua TCP để tránh timeout QUIC trên hosting chặn UDP.
`TUNNEL_TRANSPORT_PROTOCOL` có thể đặt `http2`, `quic` hoặc `auto`; Service URL local
vẫn là HTTP như trong bước 5, không phụ thuộc giao thức kết nối tunnel này.
Khi một tiến trình thoát hoặc panel gửi tín hiệu dừng, launcher dừng cả hai tiến trình.

## 5. Gắn hostname

Khi tunnel báo **Healthy**, vào **Routes → Add route → Published application**:

| Trường | Giá trị mẫu |
|---|---|
| Subdomain | `api` |
| Domain | domain của bạn |
| Path | Để trống |
| Service type | HTTP |
| Service URL | `127.0.0.1:25010` nếu SERVER_PORT của bạn là 25010 |
| Additional application settings → HTTP Host Header | hostname đầy đủ, ví dụ `api.example.com` |

Nếu giao diện chỉ có một ô Service URL, nhập `http://127.0.0.1:25010`.
Host Header phải khớp hostname trong `API_BASE_URL` vì production kiểm tra Host.
Địa chỉ localhost chỉ đúng khi connector chạy cùng container với bot, như launcher này.

Nếu Cloudflare báo bản ghi đã tồn tại, xóa riêng CNAME của hostname API đang trỏ tới node
hosting rồi thêm route lại. Giữ nguyên bản ghi tên miền gốc/tunnel của các dự án khác.
Cloudflare sẽ tạo bản ghi trỏ hostname API vào tunnel mới.

## 6. Kiểm tra và cập nhật webhook

Mở `https://api.example.com/health`, kết quả phải là `{"status":"ok"}`.
Kiểm tra `/docs`, sau đó đặt URL Hook trên Pay2S thành:

```text
https://api.example.com/api/webhooks/pay2s
```

Webhook xác thực bằng token Pay2S trong header. Endpoint này cần truy cập được mà không
qua màn hình đăng nhập Cloudflare Access hoặc CAPTCHA; vẫn giữ xác thực token của bot.

## Xử lý lỗi thường gặp

- Tunnel Inactive/1033: kiểm tra token, tiến trình cloudflared và kết nối outbound của hosting.
- QUIC timeout nhưng kiểm tra TCP/HTTP2 PASS: cập nhật launcher, đặt
  `TUNNEL_TRANSPORT_PROTOCOL=http2` trong `.env` và khởi động lại server.
- Không kết nối được Cloudflare: hosting cần cho outbound cổng 7844 TCP khi dùng HTTP/2,
  hoặc UDP khi dùng QUIC, theo
  [yêu cầu kết nối](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/tunnel-with-firewall/).
- HTTP 502: kiểm tra bot đang chạy, Service URL và cổng SERVER_PORT thực tế.
- HTTP 400 Invalid host header: đặt HTTP Host Header đúng hostname trong API_BASE_URL.
- HTTP 403: xem sự kiện Cloudflare Access/WAF của hostname API.
- Missing requirements/bot.py: kiểm tra file được giải nén ngay trong `/home/container`.
- Chỉ thấy launcher dừng: đọc log bot/cloudflared ngay phía trên; launcher dừng cả hai để panel khởi động lại đồng bộ.
