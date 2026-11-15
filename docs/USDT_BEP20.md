# Luồng nạp USDT BEP-20

## Tạo yêu cầu và đối soát

1. Yêu cầu nạp mới hết hạn sau 5 phút, áp dụng cho ngân hàng và USDT BEP-20/BSC.
   Lưu số VND được cộng, tỷ giá và ví nhận tại thời điểm tạo yêu cầu.
   Yêu cầu đã phát hành giữ nguyên `expires_at` đã lưu; mở lại không gia hạn.
   Tin nhắn thông tin nạp (ảnh QR hoặc văn bản) được lên lịch xóa theo đúng
   `expires_at` cho cả ngân hàng và USDT. Lịch lưu trong database, được xử lý
   sau restart và thử lại nếu Telegram tạm lỗi; lịch sử nạp vẫn được giữ.
2. Tính USDT bằng số nguyên, làm tròn lên đến 3 chữ số thập phân. Nếu trùng số
   tiền đang giữ, tăng từng 0,001 USDT, tối đa thêm 0,999 USDT (1.000 mức tiền
   ứng viên cho mỗi số tiền gốc). Ví dụ: `10.000`, `10.001`, `10.002` USDT.
   Số VND được cộng vẫn là mệnh giá đã chọn. Cấp số tiền trong transaction SQLite
   để các yêu cầu tạo đồng thời không nhận trùng số tiền.
   Yêu cầu cũ có 2 chữ số thập phân giữ nguyên và vẫn đối soát được chính xác;
   `10.00` và `10.000` được xem là cùng giá trị khi kiểm tra số tiền đã giữ.
3. Giữ số tiền của yêu cầu vừa hết hạn thêm 10 phút để hạn chế nhầm với chuyển muộn.
   Thời gian theo dõi bổ sung này không gia hạn thời gian được phép chuyển tiền.
4. Scanner chỉ chạy khi có yêu cầu chờ hoặc yêu cầu hết hạn trong 10 phút gần nhất.
5. Chỉ đọc log Transfer của contract `0x55d398326f99059ff775485246999027b3197955`
   trên chain 56, tới đúng ví nhận và đã có ít nhất 12 xác nhận.
6. Dùng timestamp thực của block. Điều kiện tự cộng là đúng ví đã lưu, đúng số
   tiền tới từng wei, và `created_at <= timestamp < expires_at`. Chuyển đúng hạn
   vẫn được cộng nếu scanner đọc sau khi yêu cầu hết hạn.
7. Trong một transaction SQLite `BEGIN IMMEDIATE`: ghi receipt, duyệt yêu cầu,
   cập nhật balance và total_topup. Khóa chống lặp là `bep20:tx_hash:log_index`.
   Các log khác nhau trong cùng transaction blockchain được xử lý riêng.
8. Gửi thông báo Telegram sau commit. Lỗi thông báo không hoàn tác tiền đã cộng.

## Scanner và hiệu năng

- `app/payments/qr.py` tập trung tạo QR thanh toán: `generate_bank_qr()` gọi
  Pay2S theo số tiền và mã nạp; `generate_usdt_qr()` tạo QR địa chỉ ví và dùng
  cache. Hai luồng dùng chung phần đóng khung và xuất PNG, dùng `PaymentQRError`
  để trả lỗi an toàn cho người dùng. Module `usdt_qr.py` cũ đã được xóa.
- QR chỉ chứa địa chỉ ví: giữ ảnh PNG của ví hiện tại trong bộ nhớ, dùng lại
  cho các yêu cầu nạp. Đổi địa chỉ sẽ tạo ảnh mới và thay cache cũ. Các yêu cầu
  đồng thời cùng ví chỉ render một lần; restart hoặc reload sẽ tạo lại khi cần.
- Tái sử dụng HTTP session trong vòng đời watcher.
- Chỉ gọi `https://bsc-rpc.publicnode.com` qua JSON-RPC, không có URL dự phòng.
  Không cần tài khoản hoặc API key. Cấu hình `BSCSCAN_API_KEY` cũ đã được bỏ.
- Kiểm tra `eth_chainId=56`, dùng `eth_blockNumber` lấy block hiện tại; chỉ đọc
  tới block đã có ít nhất 12 xác nhận.
- Dùng `eth_getLogs` lọc contract, topic Transfer và ví nhận, chia khoảng quét
  thành các đoạn tối đa 450 block.
- Dùng `eth_getBlockByNumber` lấy timestamp thực và đối chiếu hash block với log.
  Cache header trong mỗi lần quét để nhiều log cùng block chỉ đọc header một lần.
  Không dùng thời gian ước lượng hoặc nonce thay logIndex.
- Nếu RPC lỗi, dữ liệu thiếu, hash thay đổi hoặc kết quả có nguy cơ bị cắt,
  hủy lần quét và giữ con trỏ để thử lại. Chỉ xử lý khi toàn bộ khoảng quét thành công.
- Khi khởi động quét lại 5.000 block. Những vòng sau quét tiếp từ con trỏ,
  lặp lại 12 block để đối soát lại các block gần con trỏ.
  Chỉ cập nhật con trỏ sau commit thành công hoặc hoàn tất một lần quét rỗng hợp lệ.
- Có index phục vụ tìm yêu cầu theo phương thức, số USDT và thời gian tạo.
- Cờ bật/tắt lưu trong settings được ưu tiên; nếu chưa có thì dùng cấu hình môi trường.

## Giới hạn cần biết

- Con trỏ hiện nằm trong bộ nhớ. Sau restart không tự backfill ngoài 5.000 block;
  chuyển khoản rất cũ hoặc sự cố dài cần đối soát bổ sung.
- Yêu cầu cũ chưa có snapshot ví (`usdt_wallet IS NULL`) không tự cộng theo ví
  hiện tại. Tạo yêu cầu mới hoặc xử lý thủ công sau kiểm tra.
- Đổi ví nhận không tự quét ví cũ. Các yêu cầu đã phát hành cho ví cũ cần được
  theo dõi và đối soát riêng.
- Ví dùng chung và số lẻ không xác thực được người gửi. Người khác biết số tiền
  vẫn có thể thanh toán yêu cầu đó; chuyển sai số tiền cần quản trị đối soát.
- 12 xác nhận là chính sách của ứng dụng, không phải bảo đảm tuyệt đối trước reorg sâu.
- PublicNode hiện cung cấp endpoint công khai miễn phí; không có cam kết miễn phí
  hoặc khả dụng vĩnh viễn. Nếu endpoint lỗi, watcher ghi log và thử lại ở vòng sau;
  không đánh dấu một lần gọi lỗi là quét rỗng thành công.
- Chưa có hàng đợi thử lại thông báo Telegram sau khi cộng tiền.

## Kiểm tra

`python -m unittest discover -s tests -p test_usdt_bep20.py`

Test dùng database tạm và mock PublicNode, không gửi giao dịch hoặc gọi dịch vụ thanh toán thật.
Bao gồm chống cộng lặp khi chạy đồng thời, nhiều log cùng hash, số lẻ nhỏ hơn cent,
thời gian hết hạn, đổi ví, lọc contract và số xác nhận, chia khoảng block, lỗi RPC,
reorg, log thiếu dữ liệu và giữ nguyên con trỏ khi có lỗi.

`python -m unittest discover -s tests -p test_publicnode_scanner.py`

Test mạng thật chạy riêng, chỉ đọc blockchain:

`python -B tests/manual_publicnode.py --report .runtime/publicnode-report.json`

Tham chiếu API:

- https://bsc.publicnode.com/
- https://ethereum.org/developers/docs/apis/json-rpc/
