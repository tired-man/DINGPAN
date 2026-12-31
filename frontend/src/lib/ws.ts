"use client";

import { useEffect, useRef, useState } from "react";

export interface LiveWsMessage {
  type: string;
  timestamp: string;
  data: unknown;
}

export function useLiveWebSocket(
  enabled: boolean,
  onMessage: (msg: LiveWsMessage) => void
) {
  const [connected, setConnected] = useState(false);
  const onMessageRef = useRef(onMessage);
  onMessageRef.current = onMessage;

  useEffect(() => {
    if (!enabled || typeof window === "undefined") return;

    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pingTimer: ReturnType<typeof setInterval> | null = null;
    let disposed = false;
    let attempts = 0;

    const resolveWsUrl = (): string => {
      const apiBase = (process.env.NEXT_PUBLIC_API_BASE || "").trim();
      if (apiBase.startsWith("http://") || apiBase.startsWith("https://")) {
        return apiBase.replace(/^http/, "ws").replace(/\/$/, "") + "/ws/live";
      }
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      return `${proto}//${window.location.host}/ws/live`;
    };

    const connect = () => {
      if (disposed) return;
      try {
        ws = new WebSocket(resolveWsUrl());
        ws.onopen = () => {
          if (disposed) return;
          attempts = 0;
          setConnected(true);
          pingTimer = setInterval(() => {
            if (ws && ws.readyState === WebSocket.OPEN) {
              ws.send("ping");
            }
          }, 25000);
        };
        ws.onmessage = (evt) => {
          try {
            const parsed = JSON.parse(evt.data) as LiveWsMessage;
            onMessageRef.current(parsed);
          } catch {
            // ignore non-json frames
          }
        };
        ws.onclose = () => {
          setConnected(false);
          if (pingTimer) clearInterval(pingTimer);
          if (!disposed) {
            attempts = Math.min(attempts + 1, 8);
            const baseDelay = Math.min(30000, 2000 * Math.pow(1.6, attempts - 1));
            const jitter = Math.random() * 800;
            reconnectTimer = setTimeout(connect, baseDelay + jitter);
          }
        };
        ws.onerror = () => {
          ws?.close();
        };
      } catch {
        setConnected(false);
      }
    };

    const handleResume = () => {
      if (disposed) return;
      if (document.visibilityState === "hidden") return;
      if (!ws || ws.readyState === WebSocket.CLOSED) {
        if (reconnectTimer) clearTimeout(reconnectTimer);
        attempts = 0;
        connect();
      }
    };

    connect();
    window.addEventListener("online", handleResume);
    document.addEventListener("visibilitychange", handleResume);

    return () => {
      disposed = true;
      window.removeEventListener("online", handleResume);
      document.removeEventListener("visibilitychange", handleResume);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (pingTimer) clearInterval(pingTimer);
      ws?.close();
    };
  }, [enabled]);

  return { connected };
}
