# Dữ liệu mẫu trên bản chính

Từ ngày 15/11/2026, dùng trang quản trị chính **http://127.0.0.1:8000/admin**
và API key admin hiện tại để hoàn thiện UI. Không còn server UI demo riêng ở cổng 8001.

Dữ liệu mẫu được nhập thêm vào `shopmail.db`, gồm 24 sản phẩm, 120 khách hàng,
250 đơn hàng, hơn 15.000 tài khoản kho và các nhóm giao dịch nạp tiền/đối soát.
Sản phẩm, tài khoản, số dư, API key và phiên đăng nhập cũ được giữ nguyên.
ID sản phẩm, đơn hàng và phiếu nạp được ánh xạ lại để không đụng dữ liệu có sẵn.
Lịch sử thao tác của admin giả được gắn với admin cấu hình trên bản chính.

Email mẫu thuộc `example.com`/`example.org`; thông tin đăng nhập chứa tiền tố
`DEMO_ONLY`/`demo_`. Các giao dịch mô phỏng có mã `DEMO-P2S-…`/`DEMO-TXN-…`.
Đích nhận của giao dịch mẫu khớp cấu hình bản chính để có thể thử luồng đối soát;
việc nhập dữ liệu không gọi Telegram hay dịch vụ thanh toán.

Database và khóa mã hóa trước khi nhập được sao lưu cùng nhau trong
`backups/before-main-ui-demo-20261115-033028-083351/`.
Các thư mục demo cũ cũng được chuyển vào bản sao lưu này.
Chi tiết nhập dữ liệu nằm tại `.runtime/main-ui-import-result.json`.

Chạy và build như bình thường:

```powershell
cd D:\seller_bot\app\web
npm run build
cd D:\seller_bot
python -B api.py
```

Nếu API đã chạy, chỉ cần tải lại `/admin`. Chủ dự án sẽ tự reset database sau khi
hoàn thiện toàn bộ UI; quá trình build không tự nhập lại hay xóa dữ liệu mẫu.

`app/demo.py` chỉ còn các hàm sinh fixture cho kiểm thử, không khởi động server riêng.
Không sao chép database/khóa của fixture để thay thế database và khóa chính.
