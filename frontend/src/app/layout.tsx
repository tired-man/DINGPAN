import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "DINGPAN · A股实时市场分析、集合竞价监控与策略复盘终端",
  description:
    "整合A股实时快讯、情绪周期、资金流向、早/尾盘集合竞价监控、多策略LLM走势推演与历史胜率归因的量化研究平台。",
};

export const viewport: Viewport = {
  colorScheme: "dark",
  themeColor: "#090d12",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN" className="dark">
      <body className="min-h-screen bg-terminal-bg text-terminal-text font-sans selection:bg-sky-500/30">
        {children}
      </body>
    </html>
  );
}
