/**
 * 统一轮询。
 *
 * 旧版原生前端散落 5 处 setInterval（tasks/records 3s、GPU 2s、logpull 3s、
 * pxe-local 日志 2s、provision 5s），且都要靠 `currentView` 手动判断。
 * 这里收敛成一个 composable：组件卸载自动清理，`enabled` 可响应式开关。
 */
import { onUnmounted, ref, watch, type Ref } from 'vue';

export interface UsePollingOptions {
  /** 轮询间隔（毫秒） */
  interval: number;
  /** 是否启用，默认 true；传 ref 可响应式控制 */
  enabled?: Ref<boolean> | boolean;
  /** 立即执行一次，默认 true */
  immediate?: boolean;
  /** 出错后的行为：'continue' 继续轮询（默认），'stop' 停止 */
  onError?: 'continue' | 'stop';
}

export interface UsePollingReturn {
  /** 是否正在轮询 */
  active: Ref<boolean>;
  /** 手动触发一次 */
  run: () => Promise<void>;
  /** 暂停 / 恢复 */
  pause: () => void;
  resume: () => void;
  /** 停止并清理定时器 */
  stop: () => void;
}

export function usePolling(
  fn: () => void | Promise<void>,
  options: UsePollingOptions,
): UsePollingReturn {
  const { interval, immediate = true, onError = 'continue' } = options;
  const enabledOption = options.enabled;

  const active = ref(false);
  let timer: ReturnType<typeof setInterval> | null = null;
  let stopped = false;

  const isEnabled = () => {
    if (typeof enabledOption === 'boolean') return enabledOption;
    return enabledOption?.value ?? true;
  };

  async function run() {
    if (stopped) return;
    try {
      await fn();
    } catch (error) {
      if (onError === 'stop') {
        stop();
        throw error;
      }
      console.warn('[usePolling] 轮询执行失败：', error);
    }
  }

  function clear() {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  }

  function start() {
    if (stopped || timer !== null || !isEnabled()) return;
    active.value = true;
    timer = setInterval(() => void run(), interval);
  }

  function stop() {
    stopped = true;
    clear();
    active.value = false;
  }

  function pause() {
    clear();
    active.value = false;
  }

  function resume() {
    if (stopped) return;
    if (isEnabled()) start();
  }

  watch(
    () => isEnabled(),
    (enabled) => {
      if (enabled) {
        resume();
      } else {
        clear();
        active.value = false;
      }
    },
  );

  if (immediate) void run();
  start();

  onUnmounted(stop);

  return { active, run, pause, resume, stop };
}
