import { defineConfig } from "vite";
import type { PreviewServer, ViteDevServer } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

function redirectAdminRoot(server: ViteDevServer | PreviewServer) {
  server.middlewares.use((request, response, next) => {
    const url = new URL(request.originalUrl ?? "/", "http://localhost");
    if (url.pathname !== "/admin") return next();
    response.writeHead(307, { Location: `/admin/${url.search}` });
    response.end();
  });
}

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "admin-root-redirect",
      configureServer: redirectAdminRoot,
      configurePreviewServer: redirectAdminRoot,
    },
  ],
  base: "/admin/",
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
    },
  },
});
