# Backup SQLite tự động lên Cloudflare R2

Bot tích hợp sẵn worker nền (`app/storage/r2_backup.py`) tự động tạo bản sao lưu **an toàn với SQLite WAL** (`sqlite3.Connection.backup()` + `PRAGMA quick_check(1)`), nén `.db.gz` rồi upload thẳng lên **Cloudflare R2** qua chuẩn S3 Signature V4 (không cần cài thêm `boto3`).

## 1. Tạo Bucket & API Token trên Cloudflare R2

1. Vào **Cloudflare Dashboard → R2 Object Storage → Create bucket** (ví dụ: `social-bot-backups`).
2. Vào **Settings → Object lifecycle rules → Add rule**:
   - Đặt quy tắc tự động xóa object sau **7–14 ngày** để luôn gọn trong hạn mức miễn phí 10 GB/tháng.
3. Vào **R2 → Manage R2 API Tokens → Create API Token**:
   - Quyền: **Object Read & Write** (hoặc chỉ định riêng bucket `social-bot-backups`).
   - Lưu lại **Access Key ID**, **Secret Access Key**, và **Account ID** (hoặc S3 Endpoint `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`).

## 2. Cấu hình `.env` trên hosting

Thêm các biến sau vào `.env`:

```dotenv
R2_BACKUP_ENABLED=true
R2_ACCOUNT_ID=your_cloudflare_account_id
R2_BUCKET=social-bot-backups
R2_ACCESS_KEY_ID=your_r2_access_key_id
R2_SECRET_ACCESS_KEY=your_r2_secret_access_key
R2_BACKUP_PREFIX=backups
R2_BACKUP_INTERVAL_HOURS=5
```

- Bot chạy bản backup đầu tiên sau **30 giây** khi khởi động, sau đó lặp lại mỗi **5 giờ** (`R2_BACKUP_INTERVAL_HOURS`).
- Tên file trên R2 có dạng: `backups/shopmail-YYYYMMDD-HHMMSS.db.gz`.
- Toàn bộ file tạm trong container được xóa ngay sau mỗi lượt upload.

## 3. Khôi phục (Restore)

1. Tải file `.db.gz` mới nhất từ R2 về máy và giải nén (`gzip -d shopmail-YYYYMMDD-HHMMSS.db.gz`).
2. Dừng bot trên panel PIKAMC.
3. Xóa `shopmail.db-wal` / `shopmail.db-shm` (nếu có) và upload file `.db` đã giải nén đè lên `/shopmail.db`.
4. Giữ nguyên file `/shopmail.api-key` gốc, sau đó nhấn **Start**.
