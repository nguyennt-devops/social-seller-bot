# Phát triển dự án

## Cấu trúc code

```text
bot.py                         Chạy Telegram và API cùng tiến trình
api.py                         Chạy API riêng
app/
  config.py                    Đọc và kiểm tra cấu hình .env
  constants.py                 Hạn mức, thời gian hiệu lực, múi giờ
  errors.py                    Lỗi nghiệp vụ có thể hiển thị cho khách
  identifiers.py               Sinh mã đơn và mã nạp
  api_keys.py                  Mã hóa, giải mã và băm API key
  runtime.py                   Khởi động, dừng và phối hợp các dịch vụ
  api/
    application.py             Tạo FastAPI, xử lý lỗi và header chung
    admin.py                   Xác thực phiên và các route quản trị
    admin_schemas.py           Kiểm tra dữ liệu đầu vào quản trị
    announcements.py           API soạn và theo dõi thông báo toàn bộ khách
    announcement_images.py     Kiểm tra, chuẩn hóa ảnh thông báo
    schemas.py                 Kiểu dữ liệu trả về
    public.py                  Sáu API mua hàng dùng GET
    webhooks.py                Nhận và xác thực webhook Pay2S
    guide.py                   Nội dung hướng dẫn API
  telegram/
    shop.py                    Kết nối các nhóm chức năng
    context.py                 Cấu hình và database dùng chung
    routing.py                 Đăng ký lệnh, nút bấm và trạng thái nhập liệu
    middleware.py              Quyền chat riêng, nhận diện khách và xử lý lỗi
    states.py                  Trạng thái nhập số lượng, số tiền và file kho
    ui.py                      Hàm hiển thị, bàn phím và định dạng tiền/ngày
    handlers/
      accounts.py              Trang chủ, ví, API key và tài liệu
      catalog.py               Danh sách và chi tiết sản phẩm
      orders.py                Mua hàng, giao TXT và lịch sử đơn
      payments.py              Tạo yêu cầu nạp, QR và lịch sử nạp
      admin.py                 /admin cấp key web, tin nhắn tự xóa sau 60 giây
      navigation.py            Điều hướng, trợ giúp và hủy thao tác
  inventory/
    models.py                  Chín trường dữ liệu của một tài khoản
    formats.py                 Ánh xạ format sản phẩm và xuất TXT
    txt.py                     Kiểm tra, đọc file TXT nhập kho
  payments/
    pay2s.py                   Payload giao dịch và nhận diện mã nạp
    qr.py                      Gọi VietQR Pay2S và tạo khung ảnh tĩnh
  storage/
    database.py                Truy vấn và giao dịch nghiệp vụ
    schema.py                  Định nghĩa bảng và index SQLite
    migrations.py              Nâng cấp database cũ khi khởi động
    overview.py                Truy vấn thống kê và doanh thu dashboard
    settings.py                Áp dụng cấu hình thanh toán đã lưu lên mặc định
    reconciliation.py          Đối soát giao dịch và ghi nhận quyết định quản trị
    transactions.py            Tổng hợp sổ giao dịch và tìm kiếm
    usdt.py                    Ghi nhận giao dịch USDT trong transaction
    restocks.py                Lưu hàng đợi thông báo nhập kho và danh sách nhận
    announcements.py           Lưu nội dung, ảnh và tiến độ gửi từng phần thông báo
tests/                         Kiểm thử với database tạm và Telegram giả lập
examples/                      File nhập kho mẫu
```

`bot.py` và `api.py` chỉ là điểm chạy. Code nghiệp vụ nằm trong `app/`; không đặt xử lý nghiệp vụ mới vào hai file này.

Các handler chỉ nhận yêu cầu, xác thực và gọi nghiệp vụ. Đặt truy vấn thống kê trong
`storage/overview.py`, quy tắc chọn cấu hình thanh toán trong `storage/settings.py`,
và schema đầu vào quản trị trong `api/admin_schemas.py`. `Database` tiếp tục giữ ranh giới
transaction của ví, kho và đơn hàng; khởi tạo bằng `await database.initialize()`.

`telegram/restocks.py` gửi hàng đợi nhập kho sau commit. Chỉ luồng upload của admin
bật `announce_restock`; seeding và nhập kho nội bộ giữ mặc định tắt. Không gọi Telegram
bên trong transaction nhập kho. Đăng ký khách nhận tin khi họ nhắn tin riêng với bot;
kiểm thử thông báo bằng bot giả, không phát tin tới khách thật.

Worker này luân phiên xử lý thông báo nhập kho và các phần tin do
`telegram/announcements.py` tạo. Khi dừng, worker hoàn tất lần gửi đang chạy và
ghi tiến độ trước khi đóng kết nối. Trang soạn nằm trong `web/src/announcements/`;
gửi lại cùng bản soạn phải giữ `request_id` để server chống tạo trùng.

Frontend chia thành `components/` (đăng nhập, modal, sản phẩm), `dashboard/` và
`settings/`. `navigation.ts` quản lý đường dẫn; `api.ts` quản lý HTTP và xác thực;
`formatting.ts` quản lý cách hiển thị số, tiền, ngày và lỗi. Import trực tiếp từ module
sở hữu chức năng, tránh thêm file tổng hợp chỉ để xuất lại các thành phần.

## Quy ước đặt tên và dọn code

- Dùng `snake_case` cho Python, `camelCase` cho biến/hàm TypeScript và `PascalCase`
  cho component/kiểu dữ liệu. Tên phải nói rõ dữ liệu hoặc hành động.
- Viết đầy đủ `configuration`, `database`, `connection`, `cursor`, `transaction`,
  `product`, `reference`, `index`, `event`; không dùng `cfg`, `db`, `conn`, `cur`,
  `tx` hay ký tự đơn làm tên biến. Dùng tên hàm rõ mục đích như `translate`,
  `formatMoney`, `formatTimestamp`, `getErrorMessage`.
- Giữ tên bắt buộc của thư viện và giao thức: `self`, `cls`, `init=False` của
  dataclass, `ref` của React, ID, API, HTTP, SQL, QR, USDT và tên trường webhook.
  Biến `_` dành cho giá trị cố ý bỏ qua.
- Khi đổi tên, cập nhật cả nơi gọi và kiểm thử. Tên trường JSON, tham số URL,
  cột SQLite và biến môi trường là hợp đồng bên ngoài, không đổi theo tên biến nội bộ.
- Chỉ xóa hàm không còn nơi gọi sau khi kiểm tra cả decorator, callback, đăng ký
  route và kiểm thử. Migration dữ liệu cũ vẫn cần được giữ.
- Nội bộ dùng `Config.database_path`, `Config.application_environment`,
  `BotContext.configuration` và `BotContext.database`. Biến môi trường tương ứng
  vẫn là `DB_PATH` và `APP_ENV`.

## Chạy và kiểm tra

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m ruff check .
.\.venv\Scripts\python.exe -B -m ruff format --check .
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

Kiểm tra frontend từ `app/web`:

```powershell
npm run typecheck
npm run format:check
npm run build
npm test -- --project=desktop --project=mobile
```

Dùng `npm run format` để định dạng frontend và `ruff format .` để định dạng Python.

Để định dạng code sau khi sửa:

```powershell
.\.venv\Scripts\python.exe -B -m ruff format .
```

Chạy bot bằng `.\.venv\Scripts\python.exe -B bot.py`. Chạy API riêng bằng `.\.venv\Scripts\python.exe -B api.py`; không chạy hai API cùng port. Kiểm thử dùng database tạm, không chuyển tiền hay mua hàng trên database thật.

## Thêm hoặc sửa tính năng

Với `APP_ENV=development` (mặc định), chạy `bot.py` hoặc `api.py` sẽ tự theo dõi
file Python trong `app/`, các entrypoint và `.env`. Khi lưu thay đổi, tiến trình cũ
được dừng và chờ thoát rồi mới chạy tiến trình mới, tránh hai bot polling cùng token.
Thay đổi database, log, cache và thư mục frontend không kích hoạt reload.
Production không bật cơ chế này. Đặt `DEV_RELOAD=false` để tắt khi cần debug.
Tiến trình giám sát vẫn chờ sửa code nếu tiến trình con lỗi, kể cả lỗi cú pháp.
Lần đầu nâng cấp từ bản chưa có cơ chế này, chạy lại lệnh bot/API một lần.

Để frontend cập nhật ngay khi sửa React/CSS, chạy `npm run dev` trong `app/web`
và mở `http://127.0.0.1:5173/admin/`; Vite proxy API về cổng 8000. Trang `/admin`
do FastAPI phục vụ dùng bản build, cần `npm run build` sau khi sửa frontend.

- **Telegram:** thêm phương thức vào nhóm handler tương ứng, đăng ký trong `telegram/routing.py`. Nếu có nhóm chức năng mới, tạo handler và khởi tạo trong `telegram/shop.py`. Các nhóm dùng cùng `BotContext` để đọc cấu hình và database.
- **API mua hàng:** thêm route trong `api/public.py`, định nghĩa response trong `api/schemas.py`. Dùng dependency xác thực có sẵn. Quy tắc trừ ví và giao kho phải nằm trong database để Telegram và API dùng cùng logic.
- **Thanh toán:** quy tắc đọc payload ở `payments/pay2s.py`, nhận webhook ở `api/webhooks.py`, đối chiếu và cộng ví ở `storage/database.py`. Chỉ ACK sau khi lưu giao dịch thành công; thông báo Telegram diễn ra sau commit.
- **Database:** thêm định nghĩa cho database mới ở `storage/schema.py` và bước nâng cấp database cũ ở `storage/migrations.py`. Khi thay hạn mức tiền, kiểm tra cả hằng số và CHECK constraint của SQLite.
- **TXT:** việc đọc file ở `inventory/txt.py`; ánh xạ cột và xuất file ở `inventory/formats.py`. Mỗi sản phẩm lưu format riêng. Đơn hàng giữ bản format tại thời điểm mua để tải lại đúng hàng.

## Các quy tắc cần giữ

Thao tác mua phải cập nhật kho, tạo đơn và trừ ví trong cùng transaction `BEGIN IMMEDIATE`. Xác nhận lại cùng phiếu Telegram phải trả đơn cũ; mỗi lần gọi API buy thành công là một đơn mới.

Webhook trùng không được cộng tiền lần nữa. Mã nạp mới có hạn 5 phút cho cả ngân hàng và USDT BEP-20/BSC, không gia hạn khi mở lại. API key của khách phải được giữ cố định qua khởi động lại. Không ghi token, API key, nội dung file kho hoặc thông tin đăng nhập của tài khoản bán vào log.

Đường dẫn mặc định của `.env`, database và khóa mã hóa được tính từ thư mục gốc dự án trong `app/config.py`. Refactor hoặc chuyển module không được làm bot tạo database hay khóa mới ở một thư mục khác.

Database thật, `.env`, khóa `.api-key` và các bản sao lưu không thuộc mã nguồn. Khi sao lưu hoặc chuyển server, luôn giữ database cùng khóa mã hóa. Các bước migration cũ vẫn cần để khôi phục và nâng cấp dữ liệu từ bản sao lưu.

## Đồng bộ SQLite từ PIKAMC

Đặt `scripts/sync_shop_db.py` trên hosting. Tạo bản sao từ thư mục gốc nhìn thấy qua SFTP, nơi có `shopmail.db`. Dùng `--db` nếu `DB_PATH` của hosting trỏ tới vị trí khác.

```sh
python scripts/sync_shop_db.py snapshot
```

Tác vụ tạo `backups/local-sync/shopmail.db` bằng SQLite Backup API trong khi bot chạy. Có thể chạy tác vụ theo lịch nếu hosting cho chạy lệnh Python định kỳ. [SQLite Backup API](https://www.sqlite.org/backup.html)

Từ root dự án trên Windows, chạy lệnh sau với username SFTP trên panel và đăng nhập qua OpenSSH trong terminal.

```powershell
python scripts/sync_shop_db.py pull USERNAME_SFTP
```

Lệnh in đường dẫn tới bản sao mới trong `.runtime/dev-snapshots/`. Đặt `DB_PATH` trong `.env` local theo đường dẫn đó. Script ghép DB với `shopmail.api-key` gốc đã có ở root local. Dùng `--key` nếu file khóa ở vị trí khác. Chạy bot local với token bot dành cho phát triển.

Nếu hosting chỉ có SFTP và DB nằm tại `/shopmail.db`, chạy `pull USERNAME_SFTP --live`. Script kiểm tra dấu hiệu SQLite đang ghi và chỉ giữ bản local khi hai lần tải về cho nội dung giống nhau. Dùng bản sao do lệnh `snapshot` tạo nếu hosting ghi liên tục.
