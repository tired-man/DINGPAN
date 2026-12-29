import http from "node:http";
import net from "node:net";
import { URL } from "node:url";
import next from "next";

const dev = process.env.NODE_ENV !== "production";
const hostname = process.env.HOSTNAME || "0.0.0.0";
const port = parseInt(process.env.PORT || "3000", 10);
const backendUrl = new URL(process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000");

const app = next({ dev, hostname, port });
const handle = app.getRequestHandler();

app.prepare().then(() => {
  const server = http.createServer((req, res) => {
    handle(req, res);
  });

  // Same-origin WebSocket proxy for /ws/* -> backend (supports local, Tailscale & single-port proxies)
  server.on("upgrade", (req, socket, head) => {
    const reqUrl = req.url || "/";
    if (!reqUrl.startsWith("/ws/")) {
      socket.destroy();
      return;
    }

    const targetHost = backendUrl.hostname;
    const targetPort = parseInt(backendUrl.port || (backendUrl.protocol === "https:" ? "443" : "80"), 10);

    const proxySocket = net.connect(targetPort, targetHost, () => {
      const headers = Object.entries(req.headers)
        .filter(([k]) => k.toLowerCase() !== "host")
        .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v ?? ""}`)
        .join("\r\n");

      const upgradeReq =
        `GET ${reqUrl} HTTP/1.1\r\n` +
        `Host: ${targetHost}:${targetPort}\r\n` +
        `${headers}\r\n\r\n`;

      proxySocket.write(upgradeReq);
      if (head && head.length > 0) {
        proxySocket.write(head);
      }
      proxySocket.pipe(socket);
      socket.pipe(proxySocket);
    });

    proxySocket.on("error", () => {
      socket.destroy();
    });
    socket.on("error", () => {
      proxySocket.destroy();
    });
  });

  server.listen(port, hostname, () => {
    console.log(`> DINGPAN Frontend ready on http://${hostname}:${port} (WS/API -> ${backendUrl.origin})`);
  });
});
