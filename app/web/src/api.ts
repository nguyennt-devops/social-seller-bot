export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

export async function verifyAdmin(key: string): Promise<void> {
  const result = await request<{
    verified?: boolean;
    role?: string;
    admin_id?: number;
  }>("/auth/verify", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}` },
  });
  if (
    result?.verified !== true ||
    result.role !== "admin" ||
    !Number.isSafeInteger(result.admin_id) ||
    result.admin_id! <= 0
  ) {
    throw new ApiError(
      "Không xác minh được quyền admin. Truy cập bị chặn.",
      403,
    );
  }
}

export async function restoreAdminSession(signal: AbortSignal): Promise<void> {
  const result = await request<{
    verified: boolean;
    role: string;
    admin_id: number;
  }>("/auth/session", { signal });
  if (
    result?.verified !== true ||
    result.role !== "admin" ||
    !Number.isSafeInteger(result.admin_id) ||
    result.admin_id <= 0
  ) {
    throw new ApiError(
      "Phiên quản trị không hợp lệ. Vui lòng đăng nhập lại.",
      401,
    );
  }
}

export async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("X-Bot-Manager-Request", "1");
  if (typeof options.body === "string" && !headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api/admin${path}`, {
      ...options,
      headers,
      credentials: "same-origin",
      signal: options.signal
        ? AbortSignal.any([options.signal, AbortSignal.timeout(30000)])
        : AbortSignal.timeout(30000),
      cache: "no-store",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError")
      throw error;
    throw new Error(
      "Chưa kết nối được với máy chủ. Vui lòng kiểm tra kết nối và thử lại.",
    );
  }
  const body = await response.json().catch(() => null);
  if (!response.ok)
    throw new ApiError(
      body?.error?.message ?? "Thao tác chưa thành công. Vui lòng thử lại.",
      response.status,
    );
  return body as T;
}

export const money = (value: number) =>
  new Intl.NumberFormat("vi-VN", {
    maximumFractionDigits: 0,
  }).format(value);
export const number = (value: number) =>
  new Intl.NumberFormat("vi-VN").format(value);
export const titleCase = (value: string) =>
  value.replace(
    /\p{L}[\p{L}\p{M}\p{N}]*/gu,
    (word) => word.charAt(0).toLocaleUpperCase("vi-VN") + word.slice(1),
  );
export const time = (value: number) =>
  new Date(value * 1000).toLocaleString("vi-VN", {
    timeZone: "Asia/Bangkok",
    dateStyle: "short",
    timeStyle: "short",
  });
export const message = (error: unknown) =>
  error instanceof Error ? error.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
