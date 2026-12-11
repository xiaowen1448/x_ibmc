/**
 * 终端风格日志流。
 *
 * 旧版原生前端有四套几乎相同的实现（接口测试 `#test-log`、GPU `#gpu-log`、
 * PXE 服务日志 `#lp-log-output` / `#pxe-log-output`），都是
 * `[HH:MM:SS] [来源] 动作 ✅/❌ — 摘要` + 缩进 JSON 明细（截断 1500 字符），
 * 配色用 VS Code Dark+。这里统一成一份实现。
 */
import { nextTick, ref, type Ref } from 'vue';

export type LogLevel = 'info' | 'ok' | 'err' | 'warn';

export interface LogEntry {
  id: number;
  time: string;
  source: string;
  text: string;
  level: LogLevel;
  detail?: string;
}

export interface UseLogStreamOptions {
  /** 最多保留多少条，默认 500 */
  limit?: number;
  /** 是否自动滚动到底部，默认 true */
  autoScroll?: boolean;
  /** 滚动容器 ref（不传则只在内部记录，由调用方绑定） */
  scrollTarget?: RefLike<HTMLElement | null>;
}

type RefLike<T> = { value: T };

function now(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export interface UseLogStreamReturn {
  entries: Ref<LogEntry[]>;
  append: (entry: {
    source?: string;
    text: string;
    level?: LogLevel;
    detail?: unknown;
  }) => void;
  appendMany: (lines: string[], source?: string) => void;
  clear: () => void;
  scrollToBottom: () => void;
}

export function useLogStream(
  options: UseLogStreamOptions = {},
): UseLogStreamReturn {
  const { limit = 500, autoScroll = true, scrollTarget } = options;
  const entries = ref<LogEntry[]>([]) as Ref<LogEntry[]>;
  let seq = 0;

  function push(entry: LogEntry) {
    entries.value.push(entry);
    if (entries.value.length > limit) {
      entries.value.splice(0, entries.value.length - limit);
    }
    if (autoScroll) void scrollToBottom();
  }

  async function scrollToBottom() {
    await nextTick();
    const el = scrollTarget?.value;
    if (el) el.scrollTop = el.scrollHeight;
  }

  function append(entry: {
    source?: string;
    text: string;
    level?: LogLevel;
    detail?: unknown;
  }) {
    let detail: string | undefined;
    if (entry.detail !== undefined && entry.detail !== null) {
      const raw =
        typeof entry.detail === 'string'
          ? entry.detail
          : JSON.stringify(entry.detail, null, 2);
      detail = raw.length > 1500 ? `${raw.slice(0, 1500)}\n…（已截断）` : raw;
    }
    push({
      id: ++seq,
      time: now(),
      source: entry.source ?? '',
      text: entry.text,
      level: entry.level ?? 'info',
      detail,
    });
  }

  /** 把一段多行文本按行灌进去（PXE / 远端服务日志） */
  function appendMany(lines: string[], source = '') {
    for (const line of lines) {
      if (!line.trim()) continue;
      push({ id: ++seq, time: now(), source, text: line, level: 'info' });
    }
  }

  function clear() {
    entries.value = [];
  }

  return { entries, append, appendMany, clear, scrollToBottom };
}
