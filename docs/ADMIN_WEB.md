# Trang quản trị web

## Trang gửi thông báo

Mở **Thông báo** tại `/admin/announcements` để soạn và gửi đến toàn bộ khách đã
tương tác với bot; admin được loại khỏi danh sách nhận. Trang hiển thị số khách nhận,
ô nhập nội dung, ảnh đính kèm, bản xem trước kiểu Telegram và 20 lượt gửi gần nhất.
Kết quả tự cập nhật với số đã gửi, đang chờ và không gửi được.

- Có thể gửi riêng văn bản, riêng ảnh hoặc cả hai. Bôi đen một đoạn rồi bấm **In đậm**
  để bật hoặc tắt định dạng. Nội dung dán từ nguồn có chữ đậm giữ định dạng này
  khi clipboard cung cấp HTML. Phần xem trước hiển thị chữ đậm và giữ xuống dòng.
- Nội dung tối đa 12.000 ký tự; ảnh JPG/PNG/WebP tối đa 8 MB, 20 triệu điểm ảnh.
  Server kiểm tra ảnh thật, sửa hướng ảnh và chuyển thành JPEG trước khi xếp hàng.
- Ảnh xuất hiện trước nội dung. Nếu nội dung dài hơn giới hạn chú thích ảnh,
  phần còn lại được gửi thành các tin liên tiếp; mỗi phần được lưu tiến độ riêng.
- Bấm **Gửi thông báo** để xếp lịch. Khác thông báo nhập kho, thông báo thủ công
  không có ngưỡng 1.000 tài khoản. Danh sách người nhận được chốt tại thời điểm gửi.
- Gửi lỗi giữ nguyên bản soạn và ảnh để thử lại. Mã yêu cầu chống tạo trùng khi
  thử lại cùng nội dung; sửa bản soạn tạo một yêu cầu gửi mới.
- Chế độ demo chỉ cho xem trước. Các test dùng Telegram giả, không phát tin thật.

API quản trị: `GET /api/admin/announcements`, `POST /api/admin/announcements`
(JSON gồm `request_id` UUID, `text`, `image_data_url` hoặc `null`) và
`GET /api/admin/announcements/{id}/image`. Mọi endpoint yêu cầu quyền admin,
và gửi bằng cookie vẫn kiểm tra nguồn yêu cầu/header chống CSRF. Ảnh và hàng đợi
được lưu trong database, không cần cấu hình thư mục upload hay dịch vụ bên ngoài.
Worker chia sẻ với thông báo nhập kho, gửi có giới hạn tốc độ và lưu lại tiến độ
khi restart. Trường hợp tiến trình dừng ngay sau khi Telegram nhận tin nhưng trước
khi lưu trạng thái vẫn có thể khiến phần tin đó được gửi lại.

## Thông báo Telegram khi bổ sung kho

Mặc định, hệ thống tự động gửi thông báo khi một lần nhập thêm được **từ 1.000
tài khoản mới**. Dòng trùng không được tính. Trong hộp nhập kho, tick **Gửi thông báo
nhập hàng** để gửi khi thêm được ít nhất một tài khoản. Khi ô trống, server áp dụng
ngưỡng tự động 1.000.

Thông báo gồm tên sản phẩm, số lượng vừa thêm, tồn kho sau nhập và giá tại thời điểm
nhập; nút **🛒 Mua ngay** mở bước chọn số lượng của đúng sản phẩm. Nội dung không
chứa tài khoản/mật khẩu trong file kho và hiển thị theo ngôn ngữ của khách.

Danh sách nhận gồm khách đã tương tác với bot tại thời điểm nhập, không gửi cho admin.
Khách hàng có sẵn trong `users` được đồng bộ vào danh sách nhận khi khởi động;
khách mới được ghi nhận ngay khi nhắn tin riêng với bot. Thông báo và danh sách nhận lưu cùng transaction nhập
kho trong `restock_notifications` và `restock_deliveries`, được xử lý nền có giới
hạn tốc độ, bỏ qua khách chặn bot và thử lại khi Telegram tạm lỗi hoặc giới hạn tốc độ.
Khởi động lại tiếp tục các lượt gửi chưa hoàn tất. Telegram không hỗ trợ khóa chống
lặp cho `sendMessage`: nếu tiến trình dừng sau khi Telegram nhận tin nhưng trước khi
lưu trạng thái thành công, người nhận đó có thể nhận lại tin khi tiếp tục.

Worker chạy cùng bot/API; API riêng cũng tự mở phiên gửi Telegram bằng `BOT_TOKEN`.
Chế độ demo không tạo hoặc gửi thông báo. Tải TXT không tự thêm người mới vào danh
sách nhận của một lần nhập đã hoàn tất.

## Cấu hình nạp ngân hàng

Vào **Cấu hình → Cấu hình nạp ngân hàng** để chỉnh tên ngân hàng, số tài khoản,
tên chủ tài khoản, mã ngân hàng/Pay2S và bật/tắt tạo yêu cầu nạp ngân hàng mới.
Có bản xem trước và nút lưu riêng. Thông tin lưu trong database, được ưu tiên
so với cấu hình môi trường và áp dụng ngay cho bot, QR và đối soát webhook.

API dành cho quản trị viên: `PATCH /api/admin/settings/bank`. Khi bật nhận nạp
phải điền đủ bốn trường thông tin. Số tài khoản là chuỗi để giữ số 0 đầu.
Token webhook vẫn nằm trong cấu hình dịch vụ và không được gửi ra web.

Mỗi yêu cầu lưu tài khoản nhận và mã ngân hàng tại lúc tạo. Đổi cấu hình tạo
yêu cầu mới với thông tin mới; yêu cầu đã phát hành giữ tài khoản nhận cũ cho
đối soát và không bị gia hạn. Tắt nhận nạp chỉ ngăn tạo yêu cầu mới, không chặn
webhook đối soát các yêu cầu đã phát hành. Lịch sử giao dịch vẫn được giữ.

Pay2S xác nhận tự động khi đã cấu hình webhook và kết nối tài khoản nhận trên
Pay2S. Nếu webhook chưa bật, quản trị viên đối soát và duyệt nạp thủ công.

Giao diện tiếng Việt viết bằng React, TypeScript và Tailwind CSS, build bằng Vite.
FastAPI phục vụ bản build tại `/admin`, dùng chung database và các hàm nghiệp vụ với bot.
Các trang dùng URL `/admin/overview`, `/admin/products`, `/admin/inventory`,
`/admin/transactions`, `/admin/settings`. Menu chuyển trang bằng History API;
mở link trực tiếp, tải lại và nút Back/Forward đều hoạt động. Link `/admin` và
bookmark cũ dạng `/admin#overview` tự chuyển sang đường dẫn mới tương ứng.

## Chạy cùng bot

Cần Node.js 22.12 trở lên (hoặc Node.js 24/26) để build frontend:

```powershell
cd app/web
npm ci
npm run build
cd ../..
.\.venv\Scripts\python.exe -B bot.py
```

Đặt `API_ENABLED=true`. Nếu bot đang chạy, khởi động lại để nhận API và lệnh mới.
Mở `http://127.0.0.1:8000/admin` ở môi trường mặc định; khi production, dùng
`API_BASE_URL` kèm `/admin`. Docker tự build frontend ở stage Node trước khi đóng gói Python.

Trong chat riêng với bot, gửi `/admin` bằng tài khoản thuộc `ADMIN_IDS`.
Bot trả đường dẫn và key đăng nhập trong tin nhắn tự xóa sau 60 giây. Lịch xóa lưu trong database để tiếp tục sau khi khởi động lại; lỗi Telegram được thử lại. Key vẫn dùng bình thường sau khi tin nhắn bị xóa. Dán key vào trang web để mở dashboard.
Key chỉ gửi một lần bằng header `Authorization: Bearer ...` khi xác minh. Server tạo
cookie phiên `bot_manager_session` có **HttpOnly**, **SameSite=Strict**, hạn **30 ngày**;
production dùng thêm **Secure**. Cookie chứa mã phiên ngẫu nhiên; database chỉ lưu hash
của mã phiên, không lưu API key thô trong cookie hoặc localStorage/sessionStorage.
Tải lại trang hoặc mở lại trình duyệt trên cùng domain sẽ tự khôi phục đăng nhập qua
`GET /api/admin/auth/session`. Phiên vẫn còn khi server reload hoặc khởi động lại.
Đăng xuất gọi `POST /api/admin/auth/logout`, thu hồi phiên trong database và xóa cookie.
Thu hồi key, bỏ Telegram ID khỏi `ADMIN_IDS` hoặc hết hạn phiên sẽ mất quyền truy cập.
Các thao tác dùng cookie yêu cầu header chống CSRF và kiểm tra Origin.
Màn hình **Bot Manager** gửi key tới `POST /api/admin/auth/verify` bằng header Bearer.
Chỉ sau khi server trả `verified: true`, `role: admin` và Telegram ID admin hợp lệ,
web mới mở giao diện quản lý và tải dữ liệu. Key sai trả 401; key của user thường
trả 403. Giao diện xóa key nhập sai, hiển thị “Truy cập bị chặn” và không gửi
yêu cầu tải dữ liệu quản trị. Lỗi kết nối hoặc phản hồi verify không hợp lệ cũng
không mở giao diện. Server kiểm tra key và danh sách `ADMIN_IDS` trên mọi yêu cầu
quản trị; nếu bị từ chối ở bất kỳ thao tác nào, web xóa trạng thái quản trị và
quay về màn hình xác minh.

## Chức năng

Dữ liệu tự đồng bộ ngầm sau mỗi 5 giây khi trang đang hiển thị và có mạng, gồm
tổng quan, sản phẩm, tồn kho và lịch sử giao dịch nạp tiền. Các lượt tải không chồng nhau;
lượt tải ngầm giữ nguyên dữ liệu đang xem, ô tìm kiếm, bộ lọc, trang và biểu mẫu đang nhập.
Sau thao tác lưu, nhập kho hoặc xử lý giao dịch lỗi, web tải lại ngay. Nếu trang phân trang
không còn bản ghi do người khác xử lý, web tự lùi về trang trước còn dữ liệu.
Khi ẩn tab hoặc mất mạng, web dừng tải; khi quay lại tab/cửa sổ hoặc có mạng trở lại,
web cập nhật ngay. Lỗi máy chủ giữ dữ liệu cũ và tự thử lại với khoảng chờ tăng dần,
tối đa 30 giây. Phiên hết hạn hoặc bị thu hồi sẽ quay về màn hình xác minh.
Đây là polling, thay đổi từ bot hoặc phiên quản trị khác thường hiển thị trong khoảng
5 giây cộng thời gian trả lời API. Nút Làm mới vẫn dùng được khi cần cập nhật ngay.

- Tổng quan: doanh thu, số đơn, khách hàng, tồn kho và doanh thu theo ngày (UTC+7).
  Biểu đồ có ô chọn **12 Tháng**, **7 Ngày** (mặc định), **24 Giờ**; dữ liệu được
  gộp theo tháng/ngày/giờ Việt Nam, tính cả kỳ hiện tại. Các kỳ không có đơn được
  hiển thị bằng 0. Đổi khoảng thời gian tải ngầm và giữ lựa chọn khi chuyển trang.
- Sản phẩm: tạo mới; sửa giá, format, product type và ẩn/hiện; tìm kiếm, lọc trạng thái.
- Đơn hàng hỗ trợ tìm theo mã đơn, khách hàng hoặc sản phẩm, lọc theo trạng thái giao và xem chi tiết từng đơn mua.
  Chọn **Bảo hành** trên đơn mua để tạo đơn thay thế miễn phí từ kho cùng sản phẩm.
  Tồn kho phải lớn hơn số lượng bảo hành. Tổng số lượng bảo hành không vượt số lượng đã mua.
  Nếu Telegram chưa xác nhận giao hàng, mở chi tiết đơn thay thế và chọn **Gửi lại đơn bảo hành**.
- Kho tài nguyên cho phép xem tồn theo sản phẩm và nhập file TXT UTF-8. Giới hạn dung lượng mặc định là 10 MB. Đổi dung lượng bằng khóa `config.inventory_import_max_mb` trong bảng `settings`, với giá trị là số nguyên dương tính theo MB. Trang Cấu hình và form nhập kho hiển thị giá trị từ API.
  Mỗi tài khoản một dòng, không có tiêu đề; trường trống vẫn giữ dấu `|`.
  Tài khoản trùng trong cùng sản phẩm được bỏ qua. Nếu format đã đổi trong lúc chọn file,
  API từ chối nhập để người quản trị tải lại danh mục.
  File TXT tải về giữ thứ tự của các trường có dữ liệu theo format sản phẩm và bỏ các trường trống.
  Khi dùng file đã tải để nhập lại, thêm dấu `|` vào đúng vị trí các trường trống theo format.
  Có thể xóa toàn bộ tồn chưa bán của một sản phẩm. Tài khoản đã bán và lịch sử đơn được giữ lại.
- Giao dịch: hiển thị toàn bộ lịch sử nạp tiền, gồm giao dịch ngân hàng và yêu cầu
  chưa thanh toán. Bốn chỉ số tổng hợp gồm tổng tiền đã nạp, số giao dịch thành công,
  cần đối soát và hết hạn. Bộ lọc có Tất cả, Thành công, Cần đối soát, Hết hạn,
  Chờ thanh toán và Đã đóng; tìm theo mã nạp, khách hàng, Telegram ID hoặc mã giao dịch.
  Tìm tên không phân biệt dấu và chữ hoa/thường; phân trang 20 bản ghi.
  Yêu cầu đã có giao dịch ghi nhận không hiển thị trùng. Tổng tiền đã nạp chỉ tính
  khoản đã cộng ví; giao dịch bị bỏ qua hoặc webhook gửi lại không làm tăng tổng này.
  Hết hạn là yêu cầu chưa nhận thanh toán; khoản tiền đến sau hạn vẫn cần đối soát.
  Link cũ `#topups` và `#issues` đều mở trang `#transactions`.
  Thành công, chờ thanh toán và hết hạn chỉ xem chi tiết; chỉ nhóm Cần đối soát có
  thao tác xử lý. Các trường hợp cần đối soát gồm sai số tiền, không tìm thấy mã,
  thiếu mã, nhiều mã, tiền đến sau hạn hoặc yêu cầu đã bị từ chối.
  Xem số tiền thực nhận, nội dung chuyển khoản, mã ngân hàng và tài khoản nhận;
  nhập mã nạp để kiểm tra khách hàng trước khi xác nhận cộng ví.
  Chỉ cộng khi số tiền khớp, đúng ngân hàng/tài khoản nhận và yêu cầu chưa được cộng.
  Với giao dịch sai số tiền, cần mã nạp của đúng khách có số tiền khớp; không sửa
  số tiền giao dịch hoặc cộng chênh lệch. Có thể đối soát yêu cầu đã hết hạn/từ chối.
  Hoặc đóng giao dịch không cộng ví; cả hai thao tác đều yêu cầu ghi chú và xác nhận.
  Lịch sử lưu kết quả, mã nạp đối soát, người xử lý, thời gian và lý do lỗi gốc.
  Transaction bảo đảm một giao dịch/yêu cầu chỉ cộng ví một lần khi thao tác đồng
  thời với admin khác hoặc webhook; thông tin gốc vẫn cho phép Pay2S gửi lại an toàn.
  Khi chạy cùng bot, khách nhận thông báo sau khi đối soát cộng ví.
- Cấu hình bot: chỉ xem môi trường, địa chỉ API, trạng thái thanh toán và giới hạn tài nguyên.
  Thay đổi cấu hình vận hành qua `.env` rồi khởi động lại. Không hiển thị token/khóa bí mật.

## Phát triển giao diện

Chạy API trên cổng 8000 rồi chạy frontend với Vite ở terminal khác:

```powershell
cd app/web
npm ci
npm run dev
```

Mở `http://127.0.0.1:5173/admin/`. Vite proxy `/api` về `http://127.0.0.1:8000`;
sửa `vite.config.ts` nếu API dùng cổng khác. Cấu trúc frontend:

- `src/App.tsx`: phối hợp phiên đăng nhập, đồng bộ dữ liệu và các màn hình quản trị.
- `src/navigation.ts`: danh sách màn hình và ánh xạ đường dẫn.
- `src/Transactions.tsx`, `src/transactions.css`: lịch sử nạp tiền, bộ lọc, chỉ số và chi tiết.
- `src/components/`: đăng nhập, modal, bảng, biểu mẫu sản phẩm và thành phần dùng chung.
- `src/dashboard/`: các thành phần trình bày của trang tổng quan.
- `src/settings/`: màn hình cấu hình và biểu mẫu USDT.
- `src/api.ts`: HTTP client và xác minh phiên quản trị.
- `src/formatting.ts`: định dạng tiền, số, thời gian, tiêu đề và thông báo lỗi.
- `src/types.ts`: kiểu dữ liệu chia sẻ giữa các màn hình.
- `src/styles.css`: Tailwind và các quy tắc trình bày dùng chung.
- `src/responsive.css`: menu dưới cho điện thoại, bảng dạng thẻ, vùng chạm và biểu mẫu thích ứng.
- `src/desktop.css`: cỡ chữ, khoảng cách và bảng tối ưu cho laptop/desktop; chữ nội dung 14–16 px, tiêu đề khu vực 18 px và tiêu đề trang 32 px.

## Kiểm tra

```powershell
cd app/web
npm run typecheck
npm run format:check
npm run build
npx playwright install chromium
npm test
```

Playwright kiểm tra toàn bộ luồng quản trị ở desktop, tablet, điện thoại 320/390/430 px
và chế độ xoay ngang với API giả lập; không dùng dữ liệu cửa hàng. Trên điện thoại,
menu cố định ở cạnh dưới và danh sách hiển thị dạng thẻ để không cần kéo ngang.
Các ô nhập có cỡ chữ 16 px và nút thao tác tối thiểu 44 px; biểu mẫu cuộn được
trong màn hình, vẫn truy cập được nút lưu và đóng.

Để dùng điện thoại, mở domain HTTPS của bot kèm `/admin`. Địa chỉ `127.0.0.1`
trên điện thoại trỏ về chính điện thoại, không phải máy đang chạy bot.
`tests/test_admin_api.py`, `tests/test_transactions.py` và `tests/test_payment_reconciliation.py` kiểm tra API và SQLite thật trong thư mục tạm: phân quyền,
nhập trùng, sai format, giới hạn file, duyệt đồng thời và lỗi thông báo Telegram.
API quản trị nằm dưới `/api/admin`, không đưa vào Swagger mua hàng của khách.

Admin chỉ có `/admin` trong menu Telegram; toàn bộ chức năng quản trị còn lại chỉ thực hiện trên web.
