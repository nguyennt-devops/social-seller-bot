import type {
  PaymentIssue,
  Transaction,
  TransactionsData,
  TransactionStatus,
} from "../src/types";

export function paymentTransaction(
  values: Partial<PaymentIssue> &
    Pick<PaymentIssue, "id" | "external_id" | "amount">,
): Transaction {
  const payment: PaymentIssue = {
    topup_id: null,
    reference: null,
    reason: "missing_reference",
    received_at: Date.now() / 1000,
    content: "Demo payment",
    gateway: "ACB",
    account_number: "123456789",
    transaction_number: `BANK-${values.id}`,
    resolution: null,
    note: null,
    admin_id: null,
    resolved_at: null,
    resolved_reference: null,
    resolved_user_id: null,
    ...values,
  };
  return {
    id: `receipt:${payment.id}`,
    kind: "receipt",
    reference: payment.resolved_reference || payment.reference,
    user_id: payment.resolved_user_id || (payment.topup_id ? 123456 : null),
    full_name:
      payment.topup_id || payment.resolved_user_id ? "Demo Customer" : null,
    username: null,
    amount: payment.amount,
    created_at: payment.received_at,
    expires_at: null,
    completed_at: payment.resolved_at,
    status:
      payment.resolution === "credit"
        ? "success"
        : payment.resolution === "dismiss"
          ? "closed"
          : "review",
    source: payment.resolution === "credit" ? "reconciliation" : "pay2s",
    reason: payment.reason,
    payment,
  };
}

export function transactionResponse(
  items: Transaction[],
  url: URL,
): TransactionsData {
  const summary = {
    total: items.length,
    success: 0,
    review: 0,
    expired: 0,
    pending: 0,
    closed: 0,
    credited_amount: 0,
  };
  items.forEach((item) => {
    summary[item.status] += 1;
    if (item.status === "success") summary.credited_amount += item.amount;
  });
  const normalize = (value: string) =>
    value
      .toLocaleLowerCase("vi")
      .normalize("NFD")
      .replace(/\p{Diacritic}/gu, "")
      .replace(/đ/g, "d");
  const status = url.searchParams.get("status") as TransactionStatus | null;
  const query = normalize(url.searchParams.get("q") || "");
  const filtered = items.filter(
    (item) =>
      (!status || status === "all" || item.status === status) &&
      normalize(
        `${item.reference} ${item.full_name} ${item.user_id} ${item.payment?.external_id}`,
      ).includes(query),
  );
  const offset = Number(url.searchParams.get("offset") || 0);
  const pageSize = Number(url.searchParams.get("limit") || 20);
  return {
    items: filtered.slice(offset, offset + pageSize),
    total: filtered.length,
    has_more: offset + pageSize < filtered.length,
    summary,
  };
}
