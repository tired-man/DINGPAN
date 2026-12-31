"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  FolderSync,
  Image as ImageIcon,
  Upload,
  X,
} from "lucide-react";
import { apiFetch, downloadBlob } from "@/lib/api";

interface DiffItem {
  symbol: string;
  name: string;
  market: string;
  industry?: string;
  mismatch?: boolean;
  mismatch_reason?: string;
  existing_group_tag?: string;
  existing_notes?: string;
  group_tag?: string;
  is_auction_core?: boolean;
}

interface DiffResponse {
  to_add: DiffItem[];
  already_exists: DiffItem[];
  only_in_current: DiffItem[];
  unrecognized: Array<{ raw: string; reason: string }>;
  current_core_count: number;
  max_core_count: number;
  remaining_core_slots: number;
  vision_available?: boolean;
  message?: string;
}

interface WatchlistSyncModalProps {
  open: boolean;
  onClose: () => void;
  onSynced: () => void;
}

export function WatchlistSyncModal({ open, onClose, onSynced }: WatchlistSyncModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [mode, setMode] = useState<"text" | "image" | "export">("text");
  const [pasteText, setPasteText] = useState("");
  const [parsing, setParsing] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [diff, setDiff] = useState<DiffResponse | null>(null);
  const [selectedAdd, setSelectedAdd] = useState<Record<string, boolean>>({});
  const [groupTag, setGroupTag] = useState("同花顺导入");
  const [markCore, setMarkCore] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      if (!dlg.open) dlg.showModal();
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open]);

  // Progressive fallback for browsers without native `closedby="any"`
  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    const handleClose = () => onClose();
    dlg.addEventListener("close", handleClose);

    if (!("closedBy" in HTMLDialogElement.prototype)) {
      let pressedOutside = false;
      const outside = (e: PointerEvent) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      const onDown = (e: PointerEvent) => {
        pressedOutside = outside(e);
      };
      const onUp = (e: PointerEvent) => {
        if (pressedOutside && outside(e)) dlg.close();
      };
      dlg.addEventListener("pointerdown", onDown);
      dlg.addEventListener("pointerup", onUp);
      return () => {
        dlg.removeEventListener("close", handleClose);
        dlg.removeEventListener("pointerdown", onDown);
        dlg.removeEventListener("pointerup", onUp);
      };
    }

    return () => dlg.removeEventListener("close", handleClose);
  }, [onClose]);

  function applyDiffResult(res: DiffResponse) {
    setDiff(res);
    const sel: Record<string, boolean> = {};
    for (const item of res.to_add) {
      sel[item.symbol] = true;
    }
    setSelectedAdd(sel);
    if (res.message) setFeedback(res.message);
  }

  async function handleParseTextOrFile(file?: File) {
    setParsing(true);
    setError("");
    setFeedback("");
    try {
      const fd = new FormData();
      if (file) fd.append("file", file);
      if (pasteText.trim()) fd.append("text", pasteText.trim());
      const res = await apiFetch<DiffResponse>("/api/watchlist/import/parse", {
        method: "POST",
        body: fd,
      });
      applyDiffResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "解析失败");
    } finally {
      setParsing(false);
    }
  }

  async function handleImageUpload(file: File) {
    setParsing(true);
    setError("");
    setFeedback("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiFetch<DiffResponse>("/api/watchlist/import/image", {
        method: "POST",
        body: fd,
      });
      applyDiffResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "截图识别失败");
    } finally {
      setParsing(false);
    }
  }

  async function handleCommit() {
    if (!diff) return;
    const chosen = diff.to_add.filter((x) => selectedAdd[x.symbol]);
    if (chosen.length === 0) {
      setError("请至少勾选一只待新增股票");
      return;
    }
    setCommitting(true);
    setError("");
    try {
      const res = await apiFetch<{
        added_count: number;
        skipped_existing_count: number;
        core_limit_warning: string | null;
      }>("/api/watchlist/import/commit", {
        method: "POST",
        body: JSON.stringify({
          items: chosen.map((x) => ({
            symbol: x.symbol,
            name: x.name,
            market: x.market,
          })),
          group_tag: groupTag.trim() || "同花顺导入",
          mark_auction_core: markCore,
          delete_missing: false,
        }),
      });
      setFeedback(
        `合并完成：新增 ${res.added_count} 只，跳过已存在 ${res.skipped_existing_count} 只。` +
          (res.core_limit_warning ? ` ${res.core_limit_warning}` : "")
      );
      setDiff(null);
      setPasteText("");
      onSynced();
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交合并失败");
    } finally {
      setCommitting(false);
    }
  }

  const checkedCount = diff ? diff.to_add.filter((x) => selectedAdd[x.symbol]).length : 0;
  const willExceedCore =
    markCore && diff ? diff.current_core_count + checkedCount > diff.max_core_count : false;

  return (
    <dialog
      ref={dialogRef}
      id="watchlist-sync-dialog"
      aria-labelledby="watchlist-sync-title"
      {...({ closedby: "any" } as Record<string, string>)}
      className="w-[min(94vw,980px)] rounded-lg"
    >
      <div className="panel shadow-2xl flex flex-col max-h-[88vh] overflow-hidden">
        {/* Header */}
        <div className="panel-header px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FolderSync className="w-4 h-4 text-amber-400" />
            <h1 id="watchlist-sync-title" className="text-sm font-bold text-slate-100">
              外部自选股同步中心（兼容同花顺文件 / 剪贴板 / AI 截图识别）
            </h1>
          </div>
          <button
            type="button"
            onClick={() => dialogRef.current?.close()}
            aria-label="关闭同步弹窗"
            className="p-1 rounded hover:bg-terminal-hover text-slate-400 hover:text-slate-100"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Mode Tabs */}
        <div className="px-4 pt-3 border-b border-terminal-border flex items-center gap-2 text-xs">
          <button
            type="button"
            onClick={() => setMode("text")}
            className={`px-3 py-2 border-b-2 font-medium inline-flex items-center gap-1.5 ${
              mode === "text"
                ? "border-sky-400 text-sky-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileSpreadsheet className="w-3.5 h-3.5" />
            文件 / 剪贴板导入 (.txt/.csv/.xlsx/.blk)
          </button>
          <button
            type="button"
            onClick={() => setMode("image")}
            className={`px-3 py-2 border-b-2 font-medium inline-flex items-center gap-1.5 ${
              mode === "image"
                ? "border-sky-400 text-sky-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <ImageIcon className="w-3.5 h-3.5" />
            AI 截图识别导入
          </button>
          <button
            type="button"
            onClick={() => setMode("export")}
            className={`px-3 py-2 border-b-2 font-medium inline-flex items-center gap-1.5 ${
              mode === "export"
                ? "border-sky-400 text-sky-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Download className="w-3.5 h-3.5" />
            反向导出 & 通达信/本地脚本
          </button>
        </div>

        {/* Body */}
        <div className="p-4 overflow-y-auto space-y-4">
          {error && (
            <div role="alert" className="text-xs text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded px-3 py-2">
              {error}
            </div>
          )}
          {feedback && (
            <div className="text-xs text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded px-3 py-2 flex items-center gap-1.5">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>{feedback}</span>
            </div>
          )}

          {mode === "text" && (
            <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
              <div className="md:col-span-5 border border-dashed border-terminal-border rounded-md p-4 bg-terminal-bg flex flex-col items-center justify-center text-center gap-2">
                <Upload className="w-6 h-6 text-sky-400" />
                <div className="text-xs font-medium text-slate-200">
                  上传同花顺 / 通达信自选导出文件
                </div>
                <p className="text-[11px] text-terminal-muted">
                  支持同花顺 .txt/.csv/.xlsx 及通达信 .blk 板块文件（自动兼容 UTF-8 与 GBK/GB18030 防乱码）
                </p>
                <label className="mt-1 px-3 py-1.5 rounded bg-sky-600/20 hover:bg-sky-600/30 border border-sky-500/40 text-sky-300 text-xs cursor-pointer">
                  选择本地文件
                  <input
                    type="file"
                    accept=".txt,.csv,.xlsx,.blk"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handleParseTextOrFile(f);
                      e.target.value = "";
                    }}
                  />
                </label>
              </div>

              <div className="md:col-span-7 flex flex-col gap-2">
                <label htmlFor="watchlist-paste-area" className="text-xs text-slate-300">
                  或直接粘贴任意文本（支持 6 位 A 股/ETF 代码、通达信 7 位码如 1588710 及股票简称）：
                </label>
                <textarea
                  id="watchlist-paste-area"
                  rows={4}
                  value={pasteText}
                  onChange={(e) => setPasteText(e.target.value)}
                  placeholder="示例：588710, 600519 贵州茅台, 300750, 1588000, 中际旭创"
                  className="w-full rounded bg-terminal-bg border border-terminal-border p-2.5 text-xs text-slate-100 font-mono focus:outline-none focus:border-sky-400"
                />
                <div className="flex justify-end">
                  <button
                    id="parse-watchlist-btn"
                    type="button"
                    disabled={parsing || !pasteText.trim()}
                    onClick={() => handleParseTextOrFile()}
                    className="px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white text-xs font-medium"
                  >
                    {parsing ? "核验解析中..." : "解析并生成三栏差异预览"}
                  </button>
                </div>
              </div>
            </div>
          )}

          {mode === "image" && (
            <div className="border border-dashed border-terminal-border rounded-md p-6 bg-terminal-bg text-center space-y-2.5">
              <ImageIcon className="w-7 h-7 text-amber-400 mx-auto" />
              <div className="text-xs font-medium text-slate-200">
                上传手机 / 电脑同花顺或通达信自选列表截图（调用 LLM_FAST_MODEL 视觉识别）
              </div>
              <p className="text-[11px] text-terminal-muted">
                识别后自动与本地 A 股全市场代码映射表交叉核验，代码/简称不一致项将高亮标注待人工确认。
              </p>
              <label className="inline-block px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-medium cursor-pointer">
                {parsing ? "视觉识别中..." : "选择自选截图 (.png / .jpg)"}
                <input
                  type="file"
                  accept="image/*"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) handleImageUpload(f);
                    e.target.value = "";
                  }}
                />
              </label>
            </div>
          )}

          {mode === "export" && (
            <div className="space-y-3">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-2">
                  <div className="text-xs font-semibold text-slate-100">导出纯 6 位代码 .txt</div>
                  <p className="text-[11px] text-terminal-muted">
                    一行一个 6 位代码，可直接通过同花顺 / 通达信 PC 端“导入自选板块”功能无损导回。
                  </p>
                  <button
                    type="button"
                    onClick={() => downloadBlob("/api/watchlist/export/txt", "dingpan_watchlist_codes.txt")}
                    className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-medium inline-flex items-center gap-1.5"
                  >
                    <Download className="w-3.5 h-3.5" />
                    下载 .txt 代码表
                  </button>
                </div>

                <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-2">
                  <div className="text-xs font-semibold text-slate-100">导出完整自选 .csv (UTF-8 BOM)</div>
                  <p className="text-[11px] text-terminal-muted">
                    包含分组标签、竞价核心标记、策略覆盖与备注，Excel/WPS 双击打开中文无乱码。
                  </p>
                  <button
                    type="button"
                    onClick={() => downloadBlob("/api/watchlist/export/csv", "dingpan_watchlist.csv")}
                    className="px-3 py-1.5 rounded bg-terminal-elevated hover:bg-terminal-hover border border-terminal-border text-slate-100 text-xs font-medium inline-flex items-center gap-1.5"
                  >
                    <Download className="w-3.5 h-3.5" />
                    下载 .csv 明细表
                  </button>
                </div>
              </div>

              <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-1.5">
                <div className="text-xs font-semibold text-slate-200">
                  本地自动监听同步脚本（零抓包 · 仅新增模式）
                </div>
                <p className="text-[11px] text-terminal-muted">
                  在本地电脑运行以下命令，监听同花顺导出文件或通达信 T0002/blocknew/ZXG.blk 变化并自动增量同步：
                </p>
                <pre className="text-[11px] font-mono bg-[#070a0f] border border-terminal-border rounded p-2.5 text-sky-300 overflow-x-auto">
{`python scripts/local_watchlist_sync.py --watch "C:\\new_tdx\\T0002\\blocknew\\ZXG.blk" --api http://localhost:8000 --group "通达信同步"`}
                </pre>
              </div>

              <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-1.5">
                <div className="text-xs font-semibold text-slate-200">
                  通达信 (TDX) 行情桥接网关（本地 vipdoc + 可选 pytdx 实时行情）
                </div>
                <p className="text-[11px] text-terminal-muted">
                  在安装通达信的电脑运行桥接服务，并将地址配置为后端 TDX_GATEWAY_URL（支持 Tailscale / 反向代理直连云端）：
                </p>
                <pre className="text-[11px] font-mono bg-[#070a0f] border border-terminal-border rounded p-2.5 text-emerald-300 overflow-x-auto">
{`python scripts/tdx_bridge.py --tdx-dir "C:\\new_tdx" --host 0.0.0.0 --port 8765 --token your-secret`}
                </pre>
              </div>
            </div>
          )}

          {/* 3-Column Diff Preview */}
          {diff && (
            <div className="space-y-3 border-t border-terminal-border pt-3">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {/* Column 1: To Add */}
                <div className="bg-terminal-bg border border-sky-500/30 rounded-md overflow-hidden flex flex-col">
                  <div className="px-3 py-2 bg-sky-500/10 border-b border-sky-500/20 text-xs font-semibold text-sky-300 flex justify-between">
                    <span>本次新增（默认勾选）</span>
                    <span className="font-mono">{checkedCount}/{diff.to_add.length}</span>
                  </div>
                  <div className="max-h-56 overflow-y-auto divide-y divide-[#18212d]">
                    {diff.to_add.length === 0 ? (
                      <div className="p-3 text-xs text-terminal-muted">无新标的</div>
                    ) : (
                      diff.to_add.map((item) => (
                        <label
                          key={item.symbol}
                          className={`px-3 py-2 flex items-start gap-2 text-xs cursor-pointer hover:bg-terminal-hover/50 ${
                            item.mismatch ? "bg-amber-500/10" : ""
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={Boolean(selectedAdd[item.symbol])}
                            onChange={(e) =>
                              setSelectedAdd((prev) => ({
                                ...prev,
                                [item.symbol]: e.target.checked,
                              }))
                            }
                            className="mt-0.5"
                          />
                          <div className="min-w-0">
                            <div>
                              <span className="font-mono text-sky-300 mr-1.5">{item.symbol}</span>
                              <span className="text-slate-100 font-medium">{item.name}</span>
                              <span className="text-[10px] text-terminal-muted ml-1">({item.market})</span>
                            </div>
                            {item.mismatch && (
                              <div className="text-[10px] text-amber-300 flex items-center gap-1 mt-0.5">
                                <AlertTriangle className="w-3 h-3 shrink-0" />
                                <span>{item.mismatch_reason}</span>
                              </div>
                            )}
                          </div>
                        </label>
                      ))
                    )}
                  </div>
                </div>

                {/* Column 2: Already Exists */}
                <div className="bg-terminal-bg border border-terminal-border rounded-md overflow-hidden flex flex-col">
                  <div className="px-3 py-2 bg-terminal-elevated border-b border-terminal-border text-xs font-semibold text-slate-300 flex justify-between">
                    <span>已存在（跳过保留原备注）</span>
                    <span className="font-mono">{diff.already_exists.length}</span>
                  </div>
                  <div className="max-h-56 overflow-y-auto divide-y divide-[#18212d]">
                    {diff.already_exists.length === 0 ? (
                      <div className="p-3 text-xs text-terminal-muted">无重复标的</div>
                    ) : (
                      diff.already_exists.map((item) => (
                        <div key={item.symbol} className="px-3 py-2 text-xs">
                          <span className="font-mono text-slate-400 mr-1.5">{item.symbol}</span>
                          <span className="text-slate-200">{item.name}</span>
                          <div className="text-[10px] text-terminal-muted">
                            保留分组：{item.existing_group_tag}
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>

                {/* Column 3: Only in Current */}
                <div className="bg-terminal-bg border border-terminal-border rounded-md overflow-hidden flex flex-col">
                  <div className="px-3 py-2 bg-terminal-elevated border-b border-terminal-border text-xs font-semibold text-slate-300 flex justify-between">
                    <span>仅当前工具存在（默认不删）</span>
                    <span className="font-mono">{diff.only_in_current.length}</span>
                  </div>
                  <div className="max-h-56 overflow-y-auto divide-y divide-[#18212d]">
                    {diff.only_in_current.length === 0 ? (
                      <div className="p-3 text-xs text-terminal-muted">无差异留存标的</div>
                    ) : (
                      diff.only_in_current.map((item) => (
                        <div key={item.symbol} className="px-3 py-2 text-xs">
                          <span className="font-mono text-slate-400 mr-1.5">{item.symbol}</span>
                          <span className="text-slate-200">{item.name}</span>
                          <span className="text-[10px] text-terminal-muted ml-1.5">{item.group_tag}</span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>

              {/* Merge Controls */}
              <div className="flex flex-wrap items-center justify-between gap-3 bg-terminal-bg border border-terminal-border rounded-md p-3">
                <div className="flex flex-wrap items-center gap-3 text-xs">
                  <div className="flex items-center gap-1.5">
                    <label htmlFor="sync-group-tag" className="text-slate-300">来源分组标签:</label>
                    <input
                      id="sync-group-tag"
                      type="text"
                      value={groupTag}
                      onChange={(e) => setGroupTag(e.target.value)}
                      className="bg-terminal-surface border border-terminal-border rounded px-2 py-1 text-xs text-slate-100 w-32"
                    />
                  </div>
                  <label className="inline-flex items-center gap-1.5 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={markCore}
                      onChange={(e) => setMarkCore(e.target.checked)}
                    />
                    <span>
                      加入竞价核心池（剩余 {diff.remaining_core_slots}/{diff.max_core_count} 名额）
                    </span>
                  </label>
                </div>

                <button
                  id="commit-watchlist-diff-btn"
                  type="button"
                  disabled={committing || checkedCount === 0}
                  onClick={handleCommit}
                  className="px-4 py-1.5 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white text-xs font-semibold"
                >
                  {committing ? "合并写入中..." : `确认增量导入 ${checkedCount} 只标的`}
                </button>
              </div>

              {willExceedCore && (
                <div className="text-[11px] text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded px-3 py-1.5">
                  ⚠ 勾选数量超过竞价核心池上限（≤ {diff.max_core_count} 只），超出部分将自动以普通自选股入库，不会触发接口风控。
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </dialog>
  );
}
