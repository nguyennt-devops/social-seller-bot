# Social Account Store

Bot Telegram dự kiến: **@nguyennt_store_bot**. Python 3.11+ / aiogram 3 / FastAPI / SQLite. Telegram dùng long polling; API HTTP chạy cùng tiến trình.

Luồng chính dựa trên ảnh tham khảo: menu → ví VND → danh sách sản phẩm → nhập số lượng → xác nhận tổng tiền → nhận file TXT. Giao diện có 7 mục hoạt động: Sản phẩm, Số dư, Nạp tiền, Lịch sử mua, Hướng dẫn, Bảo hành, API mua hàng.

Mã nguồn được chia trong `app/` theo Telegram, API, kho TXT, thanh toán và database; `bot.py` và `api.py` là hai điểm chạy. Xem [cấu trúc code và hướng dẫn phát triển](docs/DEVELOPMENT.md) để tìm nơi sửa từng tính năng.

## Chạy trên Windows

Tạo bot trong **@BotFather**, chọn username `nguyennt_store_bot` nếu còn khả dụng và lấy token. Username thực tế do BotFather quản lý; đặt tên trong code không đăng ký được username Telegram. Admin dùng **ID số của tài khoản Telegram cá nhân**, không phải username hay bot ID.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Điền `BOT_TOKEN`, `ADMIN_IDS` trong `.env`. Có thể thêm `SUPPORT_USERNAME` của người hỗ trợ, lời chào và chính sách bảo hành. Không cần bật thanh toán để khởi động bot.

Chi tiết sản phẩm hiển thị tên, giá, format và số lượng còn. `SUPPORT_USERNAME` dùng làm liên hệ admin, `WARRANTY_TEXT` dùng cho nội dung bảo hành. Trang có các nút Hướng dẫn / Bảo hành, Mua ngay / API và Quay lại. Hướng dẫn API từ trang sản phẩm điền đúng mã sản phẩm đang xem; nút Quay lại đưa về sản phẩm đó.

Điền `SUPPORT_USERNAME` trong `.env` bằng username Telegram của người hỗ trợ (không cần `@`).
Bot tự tạo link `https://t.me/<username>` có thể bấm trong các trang sản phẩm, hướng dẫn,
bảo hành, nạp tiền, giao đơn hàng, API và thông báo lỗi. Tài khoản hỗ trợ chỉ lấy từ cấu hình;
để trống sẽ ẩn dòng liên hệ admin. Khởi động lại bot sau khi đổi cấu hình.

```powershell
.\.venv\Scripts\python.exe -B bot.py
```

Mở chat riêng với bot và gửi `/start`. Mỗi admin cũng cần `/start` để bot có thể gửi thông báo. Chỉ chạy **một tiến trình** polling cho mỗi token. Nếu bot đã dùng webhook, gỡ webhook của ứng dụng cũ trước khi chạy.

`bot.py` đồng thời mở API tại `http://127.0.0.1:8000`, tài liệu tại `http://127.0.0.1:8000/docs`.  Cần port API còn trống; nếu port bị chiếm, tiến trình sẽ dừng trước khi mở polling. Có thể chạy API riêng bằng `.\.venv\Scripts\python.exe -B api.py`, nhưng không chạy cùng lúc với API tích hợp trên cùng port. Cờ `-B` tránh tạo cache `__pycache__` trong project.

Nếu dùng VS Code/Cursor và thấy import báo đỏ, mở đúng thư mục project, nhấn `Ctrl+Shift+P` → **Python: Select Interpreter** → chọn `.venv\Scripts\python.exe`. Project có sẵn cấu hình `.vscode/settings.json` và `pyrightconfig.json` cho môi trường này; nếu editor đã lưu Python khác thì cần chọn lại thủ công.

## Lệnh khách hàng

| Lệnh | Chức năng |
| --- | --- |
| `/start` | Menu chính và lời chào Social Account Store |
| `/menu`, `/buy` | Sản phẩm, giá VND, số lượng tồn, trạng thái hết hàng |
| `/balance` | Số dư, tổng nạp và tổng chi |
| `/topup` | Mệnh giá 10.000, 50.000, 100.000, 200.000, 500.000 và Số khác |
| `/history` | Đơn đã thanh toán, tải lại hàng và lịch sử nạp tiền |
| `/api` | Xem API key cố định của tài khoản |
| `/apidocs` | Endpoint, request mẫu và mã sản phẩm |
| `/cancel` | Hủy thao tác nhập số lượng / số tiền / nhập kho |
| `/language` | Chọn Tiếng Việt hoặc English; lưu riêng cho từng tài khoản |
| `/id` | Xem ID tài khoản Telegram hiện tại |

Mua trực tiếp trong bot: từ 1 đến 20.000 tài khoản/lượt và cần đủ hàng. Mua qua API: từ 1 đến 100 tài khoản/lần và cần đủ hàng. Phiếu xác nhận trong bot có hiệu lực 10 phút, kiểm tra lại giá và tồn kho khi thanh toán. Bấm lại cùng phiếu sẽ nhận lại đơn cũ, không trừ ví thêm. `/cancel` hủy nhập liệu; phiếu xác nhận đã gửi vẫn có hiệu lực tới khi hết hạn.

Mỗi user chỉ có một lượt mua hoặc tải lại hàng đang xử lý trên cả Telegram và API.
Yêu cầu trùng nhận thông báo bận, không xếp hàng để tự mua sau và không trừ ví.
Khóa được lưu trong SQLite dùng chung giữa các tiến trình, tự hết hạn nếu tiến trình dừng đột ngột.
Lỗi hoặc hủy thao tác sẽ giải phóng khóa; nếu giao file thất bại sau khi thanh toán,
khách dùng `/history` để tải lại đơn đã mua.

Cấu hình tải trong `.env` (các tiến trình dùng cùng database phải dùng cùng cấu hình):

```dotenv
MAX_CONCURRENT_ORDERS=1
ORDER_PROCESSING_TIMEOUT=300
ORDER_MAX_EXPORT_MB=40
ORDER_ZIP_THRESHOLD_MB=10
```

Mặc định toàn server xử lý tối đa một lượt mua/tải hàng, thời gian tối đa 300 giây.
Giới hạn 40 MiB được kiểm tra trên dung lượng TXT UTF-8 trước khi trừ tiền; đơn vượt mức
bị từ chối để khách giảm số lượng. Bot đọc từng lô 500 tài khoản và xuất ra file tạm trên
đĩa, gửi một TXT; nếu TXT lớn hơn 10 MiB thì gửi một ZIP chứa TXT đó, không chia nhiều file.
File tạm được xóa sau khi gửi hoặc gặp lỗi/hủy. API vẫn trả JSON, không chuyển sang ZIP.
Các giới hạn này giảm tải, chưa phải cam kết hiệu năng của một gói hosting cụ thể.

Bot lưu đơn trước khi gửi file; nếu Telegram gửi file lỗi hoặc bot dừng giữa chừng, dùng `/history` để lấy lại cùng đơn. Chỉ chủ đơn được tải hàng. Bot chỉ xử lý chat riêng.

Khi mở trang mới, bot dọn các tin nhắn menu, hướng dẫn, ví và QR nạp tiền trước đó,
đồng thời xóa input của người dùng (lệnh, số lượng, số tiền hoặc file nhập kho) sau khi
đã đọc/xử lý để trả lời. Bot giữ lại tin nhắn giao đơn hàng và file TXT đã mua. Danh sách trang tạm được lưu trong
database nên vẫn dọn tiếp sau khi khởi động lại. Các bảng cũ chưa được ghi nhận trước bản
cập nhật này sẽ được dọn khi người dùng bấm lại vào chúng. Nếu Telegram không cho xóa
một tin nhắn cũ, bot gỡ các nút của tin nhắn đó khi có thể và vẫn mở trang mới.

Mã đơn hiển thị dạng `ORD-YYYYMMDD-XXXX`, ví dụ `ORD-20260928-63AB`. Ngày theo múi giờ Việt Nam (UTC+7), hậu tố gồm 4 chữ in hoa và số ngẫu nhiên, có kiểm tra trùng. Mã được lưu cố định cùng đơn; bấm lại cùng phiếu xác nhận Telegram trả cùng mã. Mỗi lần gọi API buy thành công tạo đơn mới. Khi khởi động lại, đơn cũ chưa có mã được bổ sung theo ngày mua ban đầu, giữ ID và liên kết tài khoản đã giao.

Trường mã đơn được đặt tên `order_id` trong database, API và tài liệu. Khi khởi động lại, cột tên cũ tự đổi tên, giữ nguyên các mã ORD đã cấp. `orders.id` và khóa liên kết `inventory.order_id` vẫn là ID số phục vụ lưu kho; API trả `order_id` dạng ORD cho khách.

## Quản lý sản phẩm và kho

Trong chat admin, dùng `/admin_admin` để xem các lệnh:

Menu lệnh `/` mặc định dành cho user. Khi người dùng nhắn tin hoặc bấm nút trong chat riêng,
bot kiểm tra `users.role`: tài khoản có role `admin` chỉ thấy các lệnh quản trị, các tài khoản
khác nhận menu user. Database khởi tạo một admin duy nhất từ `ADMIN_IDS`; sau khi sửa ID này,
khởi động lại bot và tương tác với bot để cập nhật menu. Mỗi thao tác quản trị vẫn kiểm tra quyền riêng.

Bot mặc định dùng tiếng Việt, kể cả với tài khoản cũ. Chọn **🌐 Ngôn Ngữ** trong menu chính
hoặc gõ `/language` để đổi giữa **🇻🇳 Tiếng Việt** và **🇺🇸 English**. Lựa chọn được lưu trong
database và giữ qua lần khởi động lại. Cả admin và user đều có lệnh `/language`; các lệnh
quản trị và mua hàng còn lại vẫn tách riêng theo quyền. Nội dung giao diện, mô tả lệnh và
thông báo nạp tiền theo ngôn ngữ đã chọn; tên/mô tả sản phẩm và nội dung tự cấu hình của
shop giữ nguyên.

```text
/addproduct_admin Hotmail Trust Graph New|Thông tin và điều kiện sử dụng sản phẩm|120|email-hotmail-graph
/addproduct_admin Hotmail Trust Graph+SMTP|Thông tin và điều kiện sử dụng sản phẩm|150|hotmail-smtp
/products_admin
/stock_admin
/import_admin 1
/format_admin 1 Email|EmailPassword|RefreshToken|ClientId|EmailRecovery
/type_admin 1 email-hotmail-graph
/price_admin 1 120
/active_admin 1 0
/active_admin 1 1
```

Giá là số nguyên tính bằng VND, hiển thị không kèm ký hiệu tiền tệ (ví dụ: 120 hoặc 10.000). Không tạo sản phẩm hay tồn kho giả khi khởi động; hai lệnh đầu là ví dụ để tự thêm sản phẩm theo ảnh.

Quyền tài khoản được lưu trong cột `users.role`. Khi khởi tạo database, đúng một tài khoản có `user_id` bằng ID duy nhất trong `ADMIN_IDS` được tạo với role `admin`; các tài khoản khác mặc định là `user`. Role không có lệnh thay đổi trong bot, kể cả admin. API key của tài khoản admin cũng được tạo sẵn để dùng cho admin API sau này.

Sau `/import_admin ID`, gửi file `.txt` UTF-8. Mỗi tài khoản một dòng, các trường ngăn bằng `|`, không có dòng tiêu đề. Thứ tự và số trường phải khớp `format` của sản phẩm mà bot hiển thị khi nhập kho. File mẫu cho Hotmail 5 trường: [examples/inventory.txt](examples/inventory.txt).

Ví dụ với format `Email|EmailPassword|RefreshToken|ClientId|EmailRecovery`:

```text
demo@example.com|password|refresh_token|client_id|recovery@example.com
```

Giữ dấu `|` cho trường trống, kể cả trường cuối. Nếu format có `PasswordRecovery`, trường này trống được lưu NULL. Các trường không có trong format để trống trong database. Giữ nguyên số 0 đầu của 2FA và khoảng trắng trong mật khẩu/token; username và email được bỏ khoảng trắng đầu/cuối. Format nhập kho cần có Username hoặc Email. Không dùng dấu `|` hoặc ký tự xuống dòng bên trong một trường.

Mỗi lần nhập tối đa 2 MB / 5.000 dòng. File có dòng lỗi sẽ bị từ chối trước khi ghi kho. Trong cùng sản phẩm, bot bỏ qua username trùng không phân biệt hoa thường; khi username trống thì dùng email để kiểm tra trùng, kể cả tài khoản đã bán. Các username khác nhau được dùng chung email liên kết; các sản phẩm khác nhau có kho độc lập.

### Format sản phẩm và file giao hàng

Mỗi sản phẩm có trường `format` riêng. Bot giao file `<order_id>.txt` UTF-8, không có tiêu đề, mỗi tài khoản một dòng, các giá trị cách nhau bằng `|` theo đúng format. Format được lưu cùng đơn; thay format sản phẩm sau này không làm đổi file khi khách tải lại đơn cũ.

Ví dụ **Hotmail Trusted Graph API**, giá **150**:

```text
Email|EmailPassword|RefreshToken|ClientId|EmailRecovery
```

Ánh xạ vào kho: `email|email_password|refresh_token|client_id|email_recovery`. File giao hàng có dạng:

```text
mail@example.com|password|refresh_token|client_id|recovery@example.com
```

Đặt format qua `/format_admin PRODUCT_ID Email|Password|...`. Chấp nhận tên trường ở dạng CamelCase hoặc snake_case; `ID`/`Login` tương ứng `username`, `Pass` tương ứng `password`, `2FA` tương ứng `two_fa`, `PasswordRecovery` tương ứng `recovery_password`. Format không được lặp trường hoặc chứa tên không thuộc kho. Giá trị trống vẫn giữ vị trí cột; dữ liệu trong cột xuất TXT không được chứa dấu `|` hoặc xuống dòng.

Sản phẩm và đơn cũ tự bổ sung format mặc định gồm đủ 9 trường khi cập nhật database. Mỗi sản phẩm có `product_type`; khi nhập kho, giá trị này được chụp vào từng dòng `inventory` để giữ đúng loại tại thời điểm nhập. File nhập kho và file giao cho khách đều là TXT, dùng cùng format của sản phẩm. API products trả thêm `format` và `product_type`; API buy/order trả format của chính đơn đó cùng dữ liệu `accounts` dạng JSON.

Ngoài 9 trường tài khoản, bảng `inventory` vẫn có `id`, `product_id`, `order_id` để quản lý tồn kho và giao hàng; các cột nội bộ này không gửi cho khách.

Khi khởi động lại bot, database kho cũ được tự chuyển trong một transaction: giữ ID và liên kết đơn hàng, đưa `login` cũ vào cả `username` và `email`, giữ nguyên `password`. Vì nội dung `extra` cũ không có cấu trúc cố định, bot không tự đoán nó thành 2FA/token/mật khẩu phụ; các trường mới còn lại để trống. File giao/tải lại dùng format đã lưu trong đơn. Nếu chuyển đổi lỗi, transaction rollback giữ nguyên bảng kho cũ.

## Nạp tiền và Pay2S

Đã có endpoint nhận **Webhook người dùng Pay2S**: `POST /api/webhooks/pay2s`, xác thực bằng token Hook qua header Bearer. Giao dịch tiền vào khớp tài khoản, ngân hàng, mã nạp và số tiền sẽ được tự cộng ví một lần. Hướng dẫn cấu hình: [Pay2S Webhook](docs/PAY2S_WEBHOOK.md).

Mặc định `PAY2S_WEBHOOK_ENABLED=false` và `MANUAL_TOPUPS_ENABLED=false`: chưa mở nhận nạp thật. Để bật Pay2S, điền token Hook, ngân hàng/tài khoản nhận và domain HTTPS theo tài liệu. Màn hình nạp nhúng ảnh từ API VietQR Pay2S, điền sẵn số tiền và mã nạp; không có nút mở link thanh toán. Yêu cầu có hạn 10 phút từ lúc tạo; giao dịch được nhận sau hạn chuyển sang chờ đối soát, không tự cộng ví. Chưa tích hợp Collection Link, IPN thanh toán hoặc OAuth của Pay2S.

Có thể dùng riêng chế độ duyệt thủ công trong `.env`, rồi khởi động lại:

```dotenv
MANUAL_TOPUPS_ENABLED=true
BANK_NAME=
BANK_ACCOUNT=
BANK_OWNER=
```

Có thể để cả ba trường ngân hàng trống khi thử nội bộ, hoặc điền đủ cả ba để hiển thị thông tin chuyển khoản. Khách chọn mệnh giá để tạo yêu cầu; nội dung chuyển khoản là mã ngẫu nhiên 13 ký tự chữ in hoa và số, ví dụ `A1B2C3D4E5F6G`, không tiền tố, có kiểm tra trùng. Mã được lưu trong `topups.reference`; mỗi lần mở lại cùng yêu cầu đang chờ giữ nguyên mã. Mã `NAP<ID>` đã cấp trước cập nhật vẫn được giữ để nhận các giao dịch đang chuyển.

Tạo yêu cầu không tự cộng tiền vào ví. Dùng `/pending_admin` để xem danh sách, `/approve_admin ID` để cộng số tiền yêu cầu sau khi đối soát đúng số tiền/nội dung/tài khoản, `/reject_admin ID` để từ chối. ID trong lệnh quản trị là ID số nội bộ hiển thị trong lệnh gợi ý. Hai admin duyệt đồng thời cũng chỉ cộng ví một lần. Có lưu ID người duyệt và thời gian xử lý. Yêu cầu trùng user/số tiền đang chờ dùng lại yêu cầu cũ; tối đa 5 yêu cầu chờ mỗi user.

Khi bật Pay2S, bot tự cho tạo yêu cầu nạp mà không cần bật chế độ thủ công. Admin dùng `/paymentissues_admin` để xem giao dịch cần đối soát. Database lưu giao dịch trước khi trả `{"success":true}`; Pay2S gửi lặp hoặc admin duyệt cùng lúc cũng chỉ cộng một lần. Cách xử lý sai số tiền, tài khoản, giao dịch không khớp và lỗi nhận webhook được mô tả trong tài liệu Pay2S.

## API mua hàng

Hướng dẫn dành cho khách hàng: [Cách mua hàng qua API](docs/API_GUIDE.md). Trong bot, **Hướng dẫn sử dụng** hiển thị trọn một tin nhắn với 6 đường dẫn GET đã điền key của user, cách chọn sản phẩm/số lượng và nhận lại hàng; mở bằng `/apidocs`. Bản web và Markdown dùng key minh họa; key thật chỉ điền trong chat riêng có bảo vệ nội dung. Hướng dẫn khách hàng không hiển thị JSON mẫu dài, thông tin lưu trữ hay cấu hình hệ thống.

Mỗi tài khoản được gắn một API key cố định dạng `sk_...` ngay lần `/start` đầu tiên. Mở **API mua hàng** hoặc `/api` để xem lại key; gửi lại `/start`, mở menu hoặc tài liệu đều giữ nguyên key, kể cả sau khi khởi động lại bot. Không có nút cấp lại/reset key. Nút cũ còn trong lịch sử chat cũng chỉ hiển thị lại key cố định.

Database lưu SHA-256 để xác thực và bản key đã mã hóa để hiển thị lại. Khóa mã hóa API key được lưu trong `settings` với key `API_KEY_ENCRYPTION_KEY`, không cần file riêng. Khi sao lưu hoặc chuyển server, sao lưu database; nếu mất khóa trong settings, bot báo lỗi thay vì tự đổi key đã cấp. Key được hiển thị trong tin nhắn riêng có bảo vệ nội dung. Đơn API dùng chung ví, kho và `/history` với Telegram.

Bảng `settings` trong database lưu các cấu hình nhạy cảm và ảnh hưởng logic gồm bot token, admin ID,
Cloudflare Tunnel token, Pay2S và thông tin ngân hàng. Các giá trị trong `.env` được dùng để bootstrap hoặc cập nhật; khi
database đã có settings, bot có thể dùng chúng nếu các biến này không còn trong `.env`. `DB_PATH`,
tên shop, host/port API và các cấu hình vận hành vẫn chỉ nằm trong `.env`.

Với database cũ chỉ lưu hash của key `sk_live_...`, bot không thể khôi phục key gốc. Lần `/start` hoặc mở API đầu tiên sau nâng cấp sẽ cấp một key `sk_...` thay thế; từ đó giữ nguyên key. Tool đang dùng key cũ cần cập nhật một lần. Ví và lịch sử đơn vẫn thuộc cùng tài khoản Telegram.

Môi trường development dùng `.env.example`, cho phép cấu hình host/port trên máy local:

```dotenv
APP_ENV=development
API_HOST=127.0.0.1
API_PORT=8000
API_BASE_URL=http://127.0.0.1:8000
```

Môi trường production dùng `.env.production.example` làm mẫu. Phần API trong `.env` chỉ cần:

```dotenv
APP_ENV=production
API_BASE_URL=https://api.ten-mien-cua-ban.com
```

Production bỏ qua `API_HOST` và `API_PORT`, tự lắng nghe trên giao diện mạng container và
lấy cổng từ `SERVER_PORT` do hosting cấp; nếu không có thì dùng `PORT`, sau cùng là cổng
nội bộ 8000. Trên PIKAMC, giữ nguyên cổng được panel cấp, không ghi lại cổng đó trong `.env`.
Mọi link cho khách và server trong Swagger dùng duy nhất `API_BASE_URL`. API production
chỉ nhận Host đúng hostname của base URL; request bằng hostname khác nhận HTTP 400.
Proxy/tunnel cần giữ Host công khai (Cloudflare Tunnel có thể đặt HTTP Host Header bằng hostname đó).

`API_BASE_URL` production phải là URL HTTPS công khai, không chứa cổng nội bộ, `/api`,
`/docs`, query hoặc thông tin đăng nhập. Tài liệu web ở `<API_BASE_URL>/docs`, webhook
Pay2S ở `<API_BASE_URL>/api/webhooks/pay2s`. Domain vẫn cần DNS và proxy HTTPS hoặc tunnel:
đặt base URL không tự tạo đường kết nối tới container. Kiểm tra Host không thay thế
firewall; cổng nội bộ vẫn tồn tại để proxy/tunnel chuyển tiếp tới tiến trình API.

Tất cả endpoint dùng **GET**, với `api_key` và thông số trực tiếp trên URL:

| Endpoint | Ví dụ sau BASE_URL |
| --- | --- |
| Số dư | `/api/balance?api_key=YOUR_API_KEY` |
| Sản phẩm | `/api/products?api_key=YOUR_API_KEY` |
| Kho một sản phẩm | `/api/stock?api_key=YOUR_API_KEY&product_id=7` |
| Mua tài khoản | `/api/buy?api_key=YOUR_API_KEY&product_id=7&quantity=1` |
| Lịch sử | `/api/orders?api_key=YOUR_API_KEY` |
| Lấy lại đơn | `/api/order?api_key=YOUR_API_KEY&order_id=ORD-20260928-63AB` |

`api_key` xác định tài khoản và ví. `product_id` là ID lấy từ danh sách sản phẩm; `quantity` từ 1–100; `order_id` là mã đơn server trả về. Products trả toàn bộ sản phẩm đang bán trong một lần gọi. Orders hỗ trợ `offset` và `limit` (mặc định 0/20, tối đa 100 dòng/trang). Buy hỗ trợ thêm `max_unit_price` để giới hạn đơn giá VND.

Response chỉ gồm dữ liệu cần cho từng chức năng:

| API | Các trường trả về |
| --- | --- |
| balance | `balance` |
| products | `items` chứa toàn bộ sản phẩm đang bán, mỗi sản phẩm gồm `id`, `name`, `price`, `stock`, `format`, `product_type` |
| stock | `product_id`, `stock` |
| buy / order | `order_id`, `product_id`, `product_name`, `quantity`, `amount`, `format`, `accounts` |
| orders | `items` (mỗi đơn gồm `order_id`, `product_id`, `product_name`, `quantity`, `amount`), `has_more` |

`accounts` của sản phẩm có `product_type` chứa `email` chỉ gồm `email`, `email_password`, `refresh_token`, `client_id`, `email_recovery`, `recovery_password`; các loại khác giữ đủ 9 trường tài khoản. `has_more` chỉ dùng trong lịch sử đơn để biết có trang tiếp theo. Giá và số dư tính bằng VND. OpenAPI có schema riêng cho từng response.

Mua thành công trả HTTP 200. Mỗi lần gọi buy thành công tạo một đơn mới và trừ ví; nếu mất kết nối, kiểm tra lịch sử trước khi mua lại. Lấy lại đơn không trừ thêm tiền.

Admin API để tạo/cập nhật sản phẩm và nhập kho được mô tả tại [Admin API](docs/ADMIN_API.md). API này
dùng header `X-Admin-API-Key` và chỉ chấp nhận API key của tài khoản có role `admin`.

Ví dụ PowerShell:

```powershell
$shopBase = 'http://127.0.0.1:8000'
$shopSecureKey = Read-Host 'API key lấy từ Telegram' -AsSecureString
$shopKey = [uri]::EscapeDataString([System.Net.NetworkCredential]::new('', $shopSecureKey).Password)
Invoke-RestMethod "$shopBase/api/products?api_key=$shopKey"
Invoke-RestMethod "$shopBase/api/stock?api_key=$shopKey&product_id=7"
Invoke-RestMethod "$shopBase/api/buy?api_key=$shopKey&product_id=7&quantity=1"
```

Mọi response có `Cache-Control: no-store` và `Referrer-Policy: no-referrer`; access log Uvicorn đã tắt. Reverse proxy cũng cần tránh ghi query chứa key vào log. `/health`, `/docs`, `/openapi.json` không yêu cầu key. Lỗi nghiệp vụ và thông số không hợp lệ chỉ trả `error.code` / `error.message`: 401 key sai/thiếu, 402 thiếu tiền, 404 không tìm thấy, 409 hết hàng/vượt giá, 422 thông số chưa đúng. Không trả dữ liệu nhập lỗi hoặc chi tiết kiểm tra nội bộ.

## Phạm vi còn lại so với bot mẫu

- Giao diện hiện bằng tiếng Việt; chưa có chuyển ngôn ngữ.
- Bảo hành hiện là nội dung hướng dẫn/liên hệ cấu hình được, chưa có luồng đổi mail tự động.
- Trạng thái nhập liệu lưu trong RAM; khi bot khởi động lại, chọn lại chức năng. Ví, kho, phiếu xác nhận và đơn hàng lưu trong SQLite.
- Chưa kiểm thử trực tiếp với Telegram nếu chưa có token thật.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

Các test dùng database tạm, HTTP client nội bộ và Telegram session giả lập, không gửi tin nhắn ra ngoài. Kiểm tra GET với query params, xác thực key, kho từng sản phẩm, mua đồng thời qua API/Telegram, tạo đơn mới mỗi lần buy, chống bấm lặp phiếu Telegram, key cố định qua khởi động lại, chuyển đổi dữ liệu cũ và quyền tải đơn. Ruff và cấu hình Pyright dùng chung cho toàn bộ package `app/`; lệnh kiểm tra được ghi trong [hướng dẫn phát triển](docs/DEVELOPMENT.md).

## Docker / VPS

Mini server PIKAMC có thể chạy bot và Cloudflare Tunnel cùng container bằng
`start_pikamc.py`. Xem [hướng dẫn triển khai PIKAMC](docs/PIKAMC_TUNNEL.md) để cấu hình
tunnel riêng, token trong `.env`, Startup và hostname HTTPS.

Tạo `.env` từ `.env.production.example`, điền token, admin và domain HTTPS trước khi chạy:

```sh
docker compose up -d --build
docker compose logs -f bot
```

Compose lấy token từ `.env`, luôn dùng production và dùng volume `shop_data` để lưu SQLite.
Cổng nội bộ lấy từ `SERVER_PORT`, `PORT`, hoặc mặc định 8000; chỉ map ra loopback của host
để reverse proxy HTTPS chuyển tiếp. `API_HOST/API_PORT` không được dùng trong Compose.
Chỉ chạy một instance. Dừng bot trước khi chuyển database sang nơi khác; khi cần sao lưu
trong lúc chạy, dùng SQLite Backup API thay vì chỉ copy file `.db` đang có WAL.

Database chứa thông tin tài khoản giao cho khách; giữ database, bản sao lưu và `.env` trong phạm vi quản trị. Các file này và TXT dữ liệu ngoài thư mục examples đã được loại khỏi Git/Docker build context; hai file requirements vẫn được giữ để cài đặt.

File nhập Hotmail gốc được giữ tại `data/imports/hotmail.txt`; thư mục `data/` không được đưa vào Git hoặc Docker image. `.runtime/` chứa log và cache công cụ kiểm tra code. `backups/` chứa các bản sao lưu database và khóa API để khôi phục khi cần.

### API account fields by product type

When a product `product_type` contains `email` (for example `email-hotmail-graph`), `/api/buy` and `/api/order` return only `email`, `email_password`, `refresh_token`, `client_id`, `email_recovery`, and `recovery_password` inside each account. Other product types keep the complete account response for backward compatibility. The product type is copied to inventory rows when stock is imported, so an existing order keeps the response contract it had at import time.
