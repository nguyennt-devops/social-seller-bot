import {
  Boxes,
  CreditCard,
  LayoutDashboard,
  Megaphone,
  Package,
  ShoppingBag,
  Settings,
  Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { View } from "./types";
export const navigation: {
  id: View;
  label: string;
  description: string;
  icon: LucideIcon;
}[] = [
  {
    id: "overview",
    label: "Tổng quan",
    description: "Một góc nhìn rõ ràng về hoạt động cửa hàng.",
    icon: LayoutDashboard,
  },
  {
    id: "products",
    label: "Sản phẩm",
    description: "Sắp xếp danh mục, cập nhật giá và trạng thái hiển thị.",
    icon: Package,
  },
  {
    id: "inventory",
    label: "Kho tài nguyên",
    description: "Theo dõi tồn kho và bổ sung tài khoản cho cửa hàng.",
    icon: Boxes,
  },
  {
    id: "orders",
    label: "Đơn hàng",
    description: "Tra cứu đơn mua và theo dõi tình trạng giao hàng.",
    icon: ShoppingBag,
  },
  {
    id: "customers",
    label: "Khách hàng",
    description: "Quản lí danh sách khách hàng, số dư ví và lịch sử giao dịch.",
    icon: Users,
  },
  {
    id: "transactions",
    label: "Giao dịch",
    description: "Theo dõi toàn bộ giao dịch nạp tiền và đối soát thanh toán.",
    icon: CreditCard,
  },
  {
    id: "announcements",
    label: "Thông báo",
    description: "Soạn và gửi thông báo đến toàn bộ khách hàng trên Telegram.",
    icon: Megaphone,
  },
  {
    id: "settings",
    label: "Cấu hình",
    description: "Thông tin vận hành và cấu hình đang được áp dụng.",
    icon: Settings,
  },
];
export const currentView = (): View => {
  const pathname = location.pathname.replace(/\/+$/, "");
  const route =
    pathname === "/admin"
      ? location.hash.slice(1)
      : pathname.slice("/admin/".length);
  return route === "topups" || route === "issues"
    ? "transactions"
    : (navigation.find((item) => item.id === route)?.id ?? "overview");
};
export const viewPath = (view: View) => `/admin/${view}`;
