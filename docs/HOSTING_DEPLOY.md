# Kết Nối & Triển Khai Hosting (PIKAMC)

Tài liệu dùng nhanh cho các lượt làm việc tiếp theo để kết nối SFTP, kéo dữ liệu production và đẩy bản build sạch lên hosting PIKAMC.

> **Bảo mật:** Không lưu mật khẩu, `BOT_TOKEN`, `PAY2S_WEBHOOK_TOKEN` hay `CLOUDFLARE_TUNNEL_TOKEN` vào tài liệu này hoặc Git. Xác thực SFTP dùng SSH key đã cấu hình sẵn trên máy local.

---

## 1. Thông tin kết nối SFTP

| Tham số | Giá trị |
|---|---|
| Host | `meteor.pikamc.vn` |
| Port | `2023` |
| SFTP Username | `userOq4bZlt1.b1df300f` |
| Remote root | `/` (`/home/container`) |
| Xác thực | SSH key trên máy local (`-o BatchMode=yes`) |
| Domain API | `https://api.nguyennt.store` |

### Kiểm tra kết nối & danh sách file trên hosting

```powershell
"ls -la /`n" | sftp -P 2023 -o BatchMode=yes -o ConnectTimeout=10 -b - "userOq4bZlt1.b1df300f@meteor.pikamc.vn"
```

---

## 2. Kéo DB, `.env` và `.api-key` từ hosting về `production/`

> **Lưu ý SQLite WAL:** Trước khi tải trực tiếp `/shopmail.db`, kiểm tra `ls -la /` đảm bảo **không có** `/shopmail.db-wal` hay `/shopmail.db-journal` đang mở (tạm dừng bot trên panel PIKAMC nếu cần, hoặc chạy `python scripts/sync_shop_db.py snapshot` trên hosting).

```powershell
$ErrorActionPreference = 'Stop'
$root = "d:\project\social-bot"
$prod = "$root\production"
$remote = "userOq4bZlt1.b1df300f@meteor.pikamc.vn"
$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("social-bot-sftp-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage -Force | Out-Null

try {
    $batch = @"
ls -ln /shopmail.db
get /shopmail.db shopmail.db
get /shopmail.api-key shopmail.api-key
get /.env .env
ls -ln /shopmail.db
"@
    Push-Location $stage
    try {
        $out = $batch | sftp -P 2023 -o BatchMode=yes -o ConnectTimeout=15 -b - $remote 2>&1 | Out-String
    } finally {
        Pop-Location
    }

    $meta = ($out -split "`r?`n") | Where-Object { $_ -match '^-.*\s/shopmail\.db$' }
    if ($meta.Count -lt 2 -or $meta[0] -ne $meta[-1]) {
        throw "Remote shopmail.db changed during transfer; aborting."
    }

    & "$root\.venv\Scripts\python.exe" -B -c "
import sqlite3, pathlib
db = pathlib.Path(r'$stage\shopmail.db')
con = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
assert con.execute('PRAGMA quick_check(1)').fetchone() == ('ok',)
con.close()
print('INTEGRITY_OK', db.stat().st_size)
"

    Remove-Item -LiteralPath "$prod\shopmail.db-wal", "$prod\shopmail.db-shm" -Force -ErrorAction SilentlyContinue
    Copy-Item -LiteralPath "$stage\shopmail.db" -Destination "$prod\shopmail.db" -Force
    Copy-Item -LiteralPath "$stage\shopmail.api-key" -Destination "$prod\shopmail.api-key" -Force
    Copy-Item -LiteralPath "$stage\.env" -Destination "$prod\.env" -Force
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}
```

Hoặc dùng script có sẵn khi muốn lưu snapshot riêng vào `.runtime/dev-snapshots/`:

```powershell
& ".venv\Scripts\python.exe" -B scripts/sync_shop_db.py pull userOq4bZlt1.b1df300f --key production/shopmail.api-key --live
```

---

## 3. Build lại thư mục `production/` sạch từ mã nguồn gốc

1. Build lại frontend:
   ```powershell
   Set-Location "d:\project\social-bot\app\web"
   npm run build
   Remove-Item "d:\project\social-bot\app\web\tsconfig.tsbuildinfo" -Force -ErrorAction SilentlyContinue
   ```
2. Gói `production/` chỉ chứa các file runtime cần thiết (tuyệt đối **không** gồm `__pycache__`, `.runtime`, `tests`, `app/web/src`, `app/web/e2e`, `app/web/node_modules`):
   - `start_pikamc.py`, `bot.py`, `api.py`, `requirements.txt`, `Dockerfile`, `compose.yaml`, `.dockerignore`, `README.md`
   - `docs/`, `scripts/sync_shop_db.py`
   - `app/` (mã Python + `app/locales/` + duy nhất `app/web/dist/`)
   - `.env`, `shopmail.db`, `shopmail.api-key` (giữ bản mới nhất từ hosting)
3. Kiểm tra trước khi đẩy:
   ```powershell
   & ".venv\Scripts\ruff.exe" check --no-cache production/app production/start_pikamc.py production/bot.py production/api.py
   ```

---

## 4. Đẩy `production/` lên hosting qua SFTP

### 4.1. Đẩy toàn bộ (khi hosting vừa xóa sạch folder cũ)

```powershell
$ErrorActionPreference = 'Stop'
$prod = "d:\project\social-bot\production"
$remote = "userOq4bZlt1.b1df300f@meteor.pikamc.vn"

$commands = New-Object System.Collections.Generic.List[string]
Get-ChildItem -Path $prod -Recurse -Directory | ForEach-Object {
    $rel = $_.FullName.Substring($prod.Length + 1).Replace('\', '/')
    $commands.Add("-mkdir `"/$rel`"")
}
Get-ChildItem -Path $prod -Recurse -Force -File | ForEach-Object {
    $rel = $_.FullName.Substring($prod.Length + 1).Replace('\', '/')
    $commands.Add("put `"$rel`" `"/$rel`"")
}
$commands.Add("ls -la /")

Push-Location $prod
try {
    (($commands -join "`n") + "`n") | sftp -P 2023 -o BatchMode=yes -o ConnectTimeout=15 -b - $remote
} finally {
    Pop-Location
}
```

### 4.2. Chỉ đẩy cập nhật mã nguồn (giữ nguyên DB, `.env`, `.api-key` đang chạy trên hosting)

Lọc bỏ `.env`, `shopmail.db*`, `shopmail.api-key` trước khi `put`:

```powershell
$exclude = @(".env", "shopmail.db", "shopmail.db-wal", "shopmail.db-shm", "shopmail.api-key")
# Dùng cùng script mục 4.1 nhưng thêm điều kiện: Where-Object { $exclude -notcontains $_.Name }
```

---

## 5. Checklist sau khi đẩy lên hosting

1. Dừng server cũ (nếu đang chạy) trước khi ghi đè file, sau đó nhấn **Start** trên panel PIKAMC.
2. Kiểm tra console panel:
   - Launcher `start_pikamc.py` tải/xác minh SHA-256 `cloudflared`, báo `Local API is ready. Starting Cloudflare Tunnel (http2)...`.
   - Tunnel báo **Healthy** trên Cloudflare Zero Trust.
3. Kiểm tra nhanh endpoint công khai:
   - `GET https://api.nguyennt.store/health` → `{"status":"ok"}`
   - Mở `https://api.nguyennt.store/admin` đăng nhập kiểm tra dữ liệu và trạng thái server.
