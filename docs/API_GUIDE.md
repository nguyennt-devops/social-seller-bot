# 📘 Cách mua hàng qua API

Mở **API mua hàng → Hướng dẫn sử dụng** trong bot. Các đường dẫn đã điền sẵn key của bạn; sao chép vào công cụ đang dùng.

**Cần biết:**

- `api_key`: key riêng dùng để mua bằng số dư của bạn. Giữ riêng key này.
- `product_id`: mã sản phẩm muốn mua.
- `quantity`: số lượng muốn mua, từ 1 đến 100. Mua trực tiếp qua bot tối đa 20.000 tài khoản/lượt.
- `order_id`: mã đơn đã mua, dùng để nhận lại hàng.

Trong ví dụ dưới đây, `BASE_URL` là địa chỉ API của shop, `YOUR_API_KEY` là key của bạn. Thay mã sản phẩm `7` theo sản phẩm muốn mua.

## 1. Xem số dư

```http
GET BASE_URL/api/balance?api_key=YOUR_API_KEY
```

## 2. Xem sản phẩm

```http
GET BASE_URL/api/products?api_key=YOUR_API_KEY
```

## 3. Xem số lượng còn lại

```http
GET BASE_URL/api/stock?api_key=YOUR_API_KEY&product_id=7
```

## 4. Mua hàng

```http
GET BASE_URL/api/buy?api_key=YOUR_API_KEY&product_id=7&quantity=1
```

## 5. Xem các đơn đã mua

```http
GET BASE_URL/api/orders?api_key=YOUR_API_KEY
```

## 6. Nhận lại hàng đã mua

```http
GET BASE_URL/api/order?api_key=YOUR_API_KEY&order_id=ORD-20260928-63AB
```

Cần hỗ trợ: gửi mã đơn và mô tả vấn đề cho shop.
