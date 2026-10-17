# Admin API

Admin API dùng API key của tài khoản admin trong bảng `api_keys`. Gửi key qua header:

```http
X-Admin-API-Key: sk_...
```

Key của user thường bị từ chối. Tài khoản admin được tạo từ `ADMIN_IDS` khi database khởi tạo.

## Tạo sản phẩm

```http
POST /api/admin/products
Content-Type: application/json
X-Admin-API-Key: sk_...

{
  "name": "Hotmail Graph",
  "description": "Tài khoản Hotmail Graph",
  "price": 150,
  "format": "Email|EmailPassword|RefreshToken|ClientId|EmailRecovery",
  "product_type": "email-hotmail-graph"
}
```

## Cập nhật sản phẩm

```http
PATCH /api/admin/products/1
Content-Type: application/json
X-Admin-API-Key: sk_...

{
  "price": 180,
  "active": true,
  "description": "Mô tả mới"
}
```

## Nhập một dòng kho

```http
POST /api/admin/products/1/inventory/line
Content-Type: application/json
X-Admin-API-Key: sk_...

{"line":"mail@example.com|password|refresh|client|recovery@example.com"}
```

## Nhập file TXT

Gửi nội dung file TXT UTF-8 dạng raw body, không có dòng tiêu đề:

```sh
curl -X POST \
  -H "X-Admin-API-Key: sk_..." \
  -H "Content-Type: text/plain" \
  --data-binary @inventory.txt \
  https://api.example.com/api/admin/products/1/inventory/file
```

File dùng format của sản phẩm, tối đa 2 MB và 5.000 tài khoản. Response trả `added` và `skipped`.
