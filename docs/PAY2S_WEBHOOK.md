# Nhận nạp tiền tự động qua Pay2S

Endpoint đã xây cho **Webhook người dùng** của Pay2S (giao dịch ngân hàng):

```http
POST https://YOUR_API_DOMAIN/api/webhooks/pay2s
Authorization: Bearer YOUR_PAY2S_HOOK_TOKEN
Content-Type: application/json
```

Đây là webhook giao dịch ngân hàng được tạo trong dashboard Pay2S, không phải IPN Collection Link hay webhook OAuth. API mua hàng của khách vẫn dùng GET; endpoint này dành riêng cho Pay2S gửi POST.

Nguồn đối chiếu:

- [Tài liệu kỹ thuật Webhook](https://developer.pay2s.vn/docs/webhook/tai-lieu-ky-thuat/)
- [Tạo Hook](https://developer.pay2s.vn/docs/webhook/create-hook/)
- [Phân biệt với IPN thanh toán](https://developer.pay2s.vn/docs/api/instant-payment-notification/)

## Cấu hình

Trong `.env`:

```dotenv
APP_ENV=production
API_ENABLED=true
API_BASE_URL=https://YOUR_API_DOMAIN
PAY2S_WEBHOOK_ENABLED=true
PAY2S_WEBHOOK_TOKEN=TOKEN_LAY_KHI_TAO_HOOK_PAY2S
PAY2S_GATEWAY=ACB
BANK_NAME=ACB
BANK_ACCOUNT=00123456789
BANK_OWNER=TEN CHU TAI KHOAN
MANUAL_TOPUPS_ENABLED=false
```

Thay ngân hàng, tài khoản, chủ tài khoản bằng thông tin nhận tiền thật. `PAY2S_GATEWAY` phải khớp trường `gateway` trong giao dịch, ví dụ `ACB`, `MB`. `BANK_ACCOUNT` phải khớp chính xác chuỗi `accountNumber`; giữ số 0 đầu. Với tài khoản ảo, dùng đúng số được Pay2S gửi trong `accountNumber`.

Trên dashboard Pay2S, tạo Webhook cho tài khoản nhận tiền, chọn **Nhận tiền**, đặt Endpoint là URL ở trên. Sao chép token Hook được Pay2S hiển thị lúc tạo vào `PAY2S_WEBHOOK_TOKEN`; đây là token riêng, không phải API key `sk_...` của khách. Khởi động lại bot sau khi điền cấu hình. Chưa có token/tài khoản thì giữ `PAY2S_WEBHOOK_ENABLED=false`.

Production chỉ cấu hình domain công khai trong `API_BASE_URL`. Cổng nội bộ lấy tự động từ
`SERVER_PORT` hoặc `PORT` do hosting cấp (mặc định 8000); `API_HOST/API_PORT` chỉ dùng cho
development. Đưa endpoint ra domain HTTPS bằng reverse proxy hoặc tunnel, giữ Host đúng
hostname của `API_BASE_URL`. Dùng cùng server và database, không cần tiến trình thanh toán riêng.
Không cần gọi API đăng ký Hook hay lưu mật khẩu tài khoản Pay2S trong bot.

## Luồng nạp tiền

1. Khách chọn Nạp tiền trong bot: 10.000, 50.000, 100.000, 200.000, 500.000 hoặc Số khác (10.000–10.000.000).
2. Bot tạo mã nạp gồm tiền tố `BOT` + 10 ký tự chữ in hoa và số ngẫu nhiên (tổng 13 ký tự), ví dụ `BOTA1B2C3D4E5`, gọi API VietQR của Pay2S rồi gửi ảnh QR cùng thông tin ngân hàng và nội dung chuyển khoản. QR điền sẵn số tiền và nội dung; không có nút mở link thanh toán.
3. Khách chuyển **đúng số tiền và nội dung**.
4. Pay2S gửi giao dịch tới endpoint. Bot kiểm tra token, ngân hàng, tài khoản, chiều tiền vào, mã nạp và số tiền.
5. Nếu khớp một yêu cầu đang chờ và còn hạn **5 phút từ lúc tạo**, bot cộng ví đúng một lần, lưu lịch sử nạp và gửi thông báo cho khách.

Hạn nạp lưu cố định trong `topups.expires_at`, không gia hạn khi mở lại yêu cầu hoặc khởi động server. Từ giây thứ 600, yêu cầu chuyển sang `expired`; tạo lại sẽ có mã mới. Thời điểm kiểm tra là lúc server xử lý webhook, không dựa vào `transactionDate` do ngân hàng gửi. Giao dịch đến sau hạn được lưu `review` với lý do `topup_expired` để admin đối soát ở trang **Giao dịch → Cần đối soát** trên web, không tự cộng ví. QR trong tin nhắn cũ vẫn có thể quét nên khách cần tạo yêu cầu mới khi hết hạn.

### Ảnh QR chuyển khoản

Theo [tài liệu VietQR Pay2S](https://developer.pay2s.vn/docs/vietqr/generate/), bot gọi `POST https://api.pay2s.vn/vietqr/generate` bằng JSON, không gửi token Hook, API key hay chữ ký. Body dùng `accountNo=BANK_ACCOUNT`, `accountName=BANK_OWNER`, `bankCode=PAY2S_GATEWAY` (chế độ thủ công có thể dùng BANK_NAME dạng mã, ví dụ ACB), `amount=số tiền nạp`, `addInfo=mã nạp`, `maskAccount=false`. Không gửi trường `template` để lấy QR không khung.

Chỉ chấp nhận HTTP 200 và `code="00"`, giải mã PNG từ `data.qrDataURL` rồi đặt nguyên ảnh QR trong khung trắng bo góc, viền xanh nhạt và bóng nhẹ trên nền xanh nhạt. Gửi một ảnh PNG tĩnh trực tiếp vào Telegram. `data.qrCode` là dữ liệu QR, không phải link ảnh. Tạo QR không tạo Collection Link và không xác nhận đã thanh toán. Nếu Pay2S lỗi hoặc quá thời gian chờ, bot báo thử lại; mở lại cùng yêu cầu còn hạn giữ mã và hạn ban đầu.

`PAY2S_WEBHOOK_ENABLED=true` tự bật luồng tạo yêu cầu nạp; không cần bật duyệt thủ công. Tạo yêu cầu không cộng số dư. Bot chỉ cộng số tiền đúng bằng yêu cầu nạp; không tự cộng tiền thiếu/thừa hoặc suy ra user từ tên người chuyển.

## Payload Pay2S

Mẫu dữ liệu kiểm thử, không phải giao dịch thật:

```json
{
  "transactions": [
    {
      "id": 10001,
      "gateway": "ACB",
      "transactionDate": "2026-10-16 10:00:00",
      "transactionNumber": "BANK-TXN-10001",
      "accountNumber": "00123456789",
      "content": "CHUYEN TIEN BOTA1B2C3D4E5",
      "transferType": "IN",
      "transferAmount": 20000,
      "checksum": "PAY2S-UNIQUE-TRANSACTION",
      "paymentCode": "BOTA1B2C3D4E5"
    }
  ]
}
```

Mảng `transactions` có từ 1–100 giao dịch, body tối đa 1 MB. Receiver cũng nhận một object giao dịch trực tiếp theo các ví dụ dashboard cũ. `id` nhận số nguyên hoặc chuỗi; số tiền phải là số nguyên dương. Tài khoản giữ dạng chuỗi. Chấp nhận trường bổ sung; không yêu cầu `extraData` hoặc thông tin người chuyển.

Mã nạp được tìm trong `content` hoặc `paymentCode` (nếu có), không phân biệt hoa/thường, và đối chiếu chính xác với `topups.reference`. Chỉ khớp duy nhất mã có tiền tố `BOT` theo sau bởi 10 ký tự gồm cả chữ và số (`BOT[A-Z0-9]{10}`); nếu xuất hiện hai mã khác nhau thì không cộng tự động.

Trên dashboard Pay2S, cấu hình **Cấu trúc mã thanh toán** với Tiền tố `BOT`, Hậu tố chữ và số độ dài cố định `10` ký tự, không khoảng trắng, và bật lọc giao dịch có mã thanh toán để bỏ qua giao dịch ngoài ngay từ Pay2S. Receiver vẫn tự đọc mã từ `content` nên không bắt buộc Pay2S gửi `paymentCode`.

Receiver xác thực bằng token Bearer theo tài liệu User Webhook. `checksum` được dùng làm định danh chống trùng nếu có; không coi trường này là chữ ký HMAC của IPN.

## Xác nhận đã nhận webhook

Sau khi lưu bền vững, endpoint trả **HTTP 200**:

```json
{"success": true}
```

Giao dịch, cập nhật yêu cầu nạp và cộng ví nằm trong cùng transaction database. Chống lặp theo Pay2S `id`, `checksum` (nếu có) hoặc bộ ngân hàng + tài khoản + mã giao dịch ngân hàng. Gửi lại cùng giao dịch hoặc admin duyệt đồng thời không cộng hai lần. Giao dịch khác cùng mã nạp đã được duyệt cũng không cộng thêm.

| Trường hợp | Xử lý |
| --- | --- |
| Đúng giao dịch nạp | Lưu `credited`, cộng ví và duyệt yêu cầu |
| Gửi lại giao dịch đã nhận | ACK thành công, không cộng lại |
| Tiền ra / sai ngân hàng / sai tài khoản | Lưu `ignored`, không cộng |
| Không có mã nạp | Lưu `ignored`, không tự cộng; xuất hiện trong **Giao dịch → Cần đối soát** để đối soát |
| Không tìm thấy yêu cầu / nhiều mã nạp / sai số tiền / yêu cầu bị từ chối | Lưu `review`, không cộng |
| Yêu cầu đã duyệt trước đó | Lưu `already_approved`, không cộng |
| Cùng ID giao dịch nhưng khác số tiền, tài khoản, chiều hoặc mã nạp | HTTP 409, `success=false`, không xử lý batch |
| Token sai/thiếu | HTTP 401, `success=false` |
| Body sai / quá lớn | HTTP 400 / 413, `success=false` |
| Webhook chưa bật hoặc thiếu cấu hình | HTTP 503, `success=false` |
| Lỗi database | Rollback cả batch, HTTP 500, `success=false`, Pay2S có thể gửi lại |

ACK chỉ có nghĩa đã tiếp nhận và lưu giao dịch, không có nghĩa mọi giao dịch đều đã cộng ví. Giao dịch `review` cần shop đối soát. Không sửa payload rồi gửi lại cùng ID: sửa nghiệp vụ sau khi đối soát thay vì coi đó là giao dịch mới.

Bot chạy bằng `bot.py` gửi thông báo Telegram sau khi lưu khoản nạp. Nếu Telegram không gửi được, tiền vẫn trong ví; khách dùng `/balance` để kiểm tra. Bản này không có hàng đợi gửi lại thông báo. Nếu chạy `api.py` riêng, webhook vẫn cộng ví nhưng không gửi thông báo Telegram.

## Kiểm tra vận hành

Admin mở **Giao dịch → Cần đối soát** trên web để xem các giao dịch cần kiểm tra; các nhóm khác trong trang Giao dịch hiển thị cả khoản nạp thành công, yêu cầu chờ thanh toán và hết hạn. Kiểm tra chi tiết ngân hàng, nhập mã nạp để xác minh khách và số tiền, rồi đối soát cộng ví hoặc đóng không cộng ví. Số tiền phải khớp yêu cầu, đúng tài khoản/ngân hàng nhận và chưa được cộng; giao dịch sai số tiền cần một yêu cầu có số tiền khớp của đúng khách. Không sửa số tiền giao dịch. Cả hai thao tác yêu cầu ghi chú và lưu lịch sử quản trị viên/thời gian ở `payment_issue_resolutions`. Nguyên nhân và mã nạp gốc được giữ để Pay2S gửi lại an toàn. Gửi `/admin` trong chat riêng để lấy key đăng nhập web (tin nhắn tự xóa sau 60 giây).

Giữ token Hook trong `.env`, không gửi cho khách. Access log Uvicorn đã tắt; không ghi token/raw payload ngân hàng vào log. Chưa đăng ký Hook hoặc thử giao dịch thật nếu chưa điền tài khoản và token Pay2S thật.
