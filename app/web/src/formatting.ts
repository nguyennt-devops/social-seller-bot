const moneyFormatter = new Intl.NumberFormat("vi-VN", {
  maximumFractionDigits: 0,
});
const numberFormatter = new Intl.NumberFormat("vi-VN");
const timestampFormatter = new Intl.DateTimeFormat("vi-VN", {
  timeZone: "Asia/Bangkok",
  dateStyle: "short",
  timeStyle: "short",
});

export const formatMoney = (value: number): string =>
  moneyFormatter.format(value);
export const formatNumber = (value: number): string =>
  numberFormatter.format(value);
export const formatTitleCase = (value: string) =>
  value.replace(
    /\p{L}[\p{L}\p{M}\p{N}]*/gu,
    (word) => word.charAt(0).toLocaleUpperCase("vi-VN") + word.slice(1),
  );
export const formatTimestamp = (value: number) =>
  timestampFormatter.format(new Date(value * 1000));
export const getErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
