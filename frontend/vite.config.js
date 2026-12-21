import fs from "node:fs";
import path from "node:path";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

function readEnvFlag(name) {
  if (process.env[name] !== undefined) return process.env[name];
  try {
    const envPath = path.resolve(__dirname, "../.env");
    if (!fs.existsSync(envPath)) return "";
    const line = fs
      .readFileSync(envPath, "utf-8")
      .split(/\r?\n/)
      .find((l) => l.trim().startsWith(`${name}=`));
    return line ? line.split("=").slice(1).join("=").trim() : "";
  } catch {
    return "";
  }
}

const httpsOn = ["1", "true", "yes"].includes(readEnvFlag("HTTPS_ENABLED").toLowerCase());
const certFile = path.resolve(__dirname, "..", readEnvFlag("HTTPS_CERT_FILE") || "certs/server.crt");
const keyFile = path.resolve(__dirname, "..", readEnvFlag("HTTPS_KEY_FILE") || "certs/server.key");
const httpsConfig =
  httpsOn && fs.existsSync(certFile) && fs.existsSync(keyFile)
    ? { cert: fs.readFileSync(certFile), key: fs.readFileSync(keyFile) }
    : undefined;
const backendOrigin = `${httpsOn ? "https" : "http"}://127.0.0.1:${readEnvFlag("PORT") || "5001"}`;

// Dev server proxies API + Socket.IO to the Flask backend on :5001, so the
// frontend code can use same-origin relative paths in both dev and prod
// (prod is served by Flask itself from dist/).
export default defineConfig({
  // comments: false strips template `<!-- ... -->` notes from the rendered DOM
  // (Vue keeps them as comment nodes in dev by default — they show up in F12).
  // Source comments are untouched; only browser output is cleaned, dev + prod.
  plugins: [vue({ template: { compilerOptions: { comments: false } } })],
  server: {
    port: 5173,
    https: httpsConfig,
    proxy: {
      "/api": { target: backendOrigin, changeOrigin: true, secure: false },
      "/socket.io": {
        target: backendOrigin,
        ws: true,
        changeOrigin: true,
        secure: false,
        configure(proxy) {
          // Vite logs every proxy-socket error in red. A client disconnect
          // (refresh, login reconnect) aborts the upstream write; that is the
          // same close as the backend, not a failed API call. Keep
          // ECONNREFUSED and anything else visible.
          proxy.on("proxyReqWs", (_proxyReq, _req, socket) => {
            const emit = socket.emit.bind(socket);
            socket.emit = (event, ...args) => {
              const code = args[0] && args[0].code;
              if (
                event === "error" &&
                (code === "ECONNABORTED" || code === "ECONNRESET" || code === "EPIPE")
              ) {
                return false;
              }
              return emit(event, ...args);
            };
          });
        },
      },
    },
  },
  build: { outDir: "dist" },
});
