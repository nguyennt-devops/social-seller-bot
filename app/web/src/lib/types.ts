export interface Product {
  id: number;
  name: string;
  description: string;
  price: number;
  active: number;
  format: string;
  product_type: string;
  stock: number;
}
export interface Topup {
  id: number;
  reference: string;
  user_id: number;
  amount: number;
  created_at: number;
  expires_at: number;
}
export interface PaymentIssue {
  id: number;
  external_id: string;
  amount: number;
  topup_id: number | null;
  reference: string | null;
  reason: string;
  received_at: number;
  content: string;
  gateway: string;
  account_number: string;
  transaction_number: string;
  resolution: "credit" | "dismiss" | null;
  note: string | null;
  admin_id: number | null;
  resolved_at: number | null;
  resolved_reference: string | null;
  resolved_user_id: number | null;
}
export interface PaymentTarget extends Topup {
  full_name: string;
  username: string;
  status: string;
}
export interface Page<ResponseBody> {
  items: ResponseBody[];
  has_more: boolean;
}
export type TransactionStatus =
  "all" | "success" | "review" | "expired" | "pending" | "closed";
export interface Transaction {
  id: string;
  kind: "topup" | "receipt";
  reference: string | null;
  user_id: number | null;
  full_name: string | null;
  username: string | null;
  amount: number;
  created_at: number;
  expires_at: number | null;
  completed_at: number | null;
  status: Exclude<TransactionStatus, "all">;
  source: "manual" | "request" | "reconciliation" | "pay2s" | "usdt_bep20";
  reason: string;
  payment: PaymentIssue | null;
}
export interface TransactionsData extends Page<Transaction> {
  total: number;
  summary: Record<
    Exclude<TransactionStatus, "all"> | "total" | "credited_amount",
    number
  >;
}
export type RevenuePeriod = "12months" | "7days" | "24hours";
export interface RevenueSeries {
  period: RevenuePeriod;
  points: { key: string; label: string; revenue: number; orders: number }[];
}
export interface Overview {
  admin_id: number;
  shop_name: string;
  stats: {
    products: number;
    active_products: number;
    stock: number;
    pending_topups: number;
    payment_issues: number;
    users: number;
    orders: number;
    revenue: number;
  };
  daily: { day: string; revenue: number; orders: number }[];
  chart?: RevenueSeries;
  settings: {
    environment: string;
    api_base_url: string;
    pay2s_enabled: boolean;
    manual_topups_enabled: boolean;
    bank_name?: string;
    bank_account?: string;
    bank_owner?: string;
    pay2s_gateway?: string;
    bank_topups_enabled?: boolean;
    usdt_bep20_enabled?: boolean;
    usdt_bep20_wallet?: string;
    usdt_vnd_rate?: number;
    max_concurrent_orders: number;
    order_max_export_mb: number;
    inventory_import_max_mb: number;
  };
}
export type View =
  | "overview"
  | "products"
  | "inventory"
  | "orders"
  | "customers"
  | "transactions"
  | "announcements"
  | "settings";

export type CustomerSegment = "all" | "has_balance" | "buyers";

export interface Customer {
  user_id: number;
  username: string;
  full_name: string;
  language: string;
  balance: number;
  total_topup: number;
  total_spent: number;
  orders_count: number;
  created_at: number;
  is_admin: boolean;
}

export interface CustomersData extends Page<Customer> {
  total: number;
  summary: {
    total: number;
    has_balance: number;
    buyers: number;
    total_balance: number;
    total_topup: number;
    total_spent: number;
  };
}

export interface CustomerDetail extends Customer {
  orders: {
    order_id: string;
    product_name: string;
    quantity: number;
    amount: number;
    created_at: number;
    delivered_at: number | null;
  }[];
  topups: {
    id: number;
    reference: string;
    amount: number;
    method: string;
    status: string;
    created_at: number;
    processed_at: number | null;
  }[];
  adjustments: {
    id: number;
    admin_id: number;
    delta: number;
    balance_after: number;
    note: string;
    created_at: number;
  }[];
}

export interface Announcement {
  bold_ranges?: [number, number][];
  id: number;
  text: string;
  has_image: boolean | number;
  created_by: number;
  created_at: number;
  total: number;
  sent: number;
  skipped: number;
  pending: number;
}
