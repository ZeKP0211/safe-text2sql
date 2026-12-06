/**
 * 展示层格式化：耗时、时间、数量。
 *
 * 只做纯函数转换，不读全局状态，方便复用与测试。
 */

const EMPTY = "—";

/** 耗时：小于 1 秒按毫秒，否则按秒；缺值显示占位符。 */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return EMPTY;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

/** 时间：当天只显示时分，跨天补上日期，避免历史列表被长串日期撑开。 */
export function formatTime(at: number | null | undefined): string {
  if (at === null || at === undefined || !Number.isFinite(at)) return EMPTY;
  const date = new Date(at);
  const now = new Date();
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();

  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  if (sameDay) return `${hh}:${mm}`;

  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${month}-${day} ${hh}:${mm}`;
}

/** 完整时间戳，用于快照横幅这类需要精确时间的场合。 */
export function formatDateTime(at: number | null | undefined): string {
  if (at === null || at === undefined || !Number.isFinite(at)) return EMPTY;
  return new Date(at).toLocaleString("zh-CN", { hour12: false });
}

/** 数量：千分位；缺值（如 blocked 记录没有行数）显示占位符。 */
export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  return value.toLocaleString("zh-CN");
}
