export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code?: string,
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

export async function request<ResponseBody>(
  path: string,
  options: RequestInit = {},
): Promise<ResponseBody> {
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
      body?.error?.code,
    );
  return body as ResponseBody;
}

function attachmentFilename(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const encoded = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1].trim());
    } catch {
      return fallback;
    }
  }
  const quoted = header.match(/filename="([^"]+)"/i);
  if (quoted) return quoted[1];
  const plain = header.match(/filename=([^;]+)/i);
  return plain ? plain[1].trim() : fallback;
}

export async function downloadAdminFile(
  path: string,
  fallback: string,
  options: RequestInit = {},
): Promise<number | undefined> {
  const headers = new Headers(options.headers);
  headers.set("X-Bot-Manager-Request", "1");
  if (typeof options.body === "string" && !headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api/admin${path}`, {
      ...options,
      credentials: "same-origin",
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(60000),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError")
      throw error;
    throw new Error(
      "Chưa kết nối được với máy chủ. Vui lòng kiểm tra kết nối và thử lại.",
    );
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      body?.error?.message ?? "Thao tác chưa thành công. Vui lòng thử lại.",
      response.status,
      body?.error?.code,
    );
  }
  const exportedHeader = response.headers.get("x-exported-count");
  const exportedCount = exportedHeader ? Number(exportedHeader) : undefined;
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = attachmentFilename(
    response.headers.get("content-disposition"),
    fallback,
  );
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
  return Number.isFinite(exportedCount) ? exportedCount : undefined;
}
