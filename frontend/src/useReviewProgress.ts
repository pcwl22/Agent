import { onUnmounted, ref } from "vue";

type ReviewProgressMode = "sync" | "job";

const initialSteps = [
  { key: "upload", label: "读取文件", done: false },
  { key: "parse", label: "解析条款", done: false },
  { key: "rules", label: "规则检测", done: false },
  { key: "llm", label: "AI 初审", done: false },
  { key: "report", label: "生成报告", done: false },
];

export function useReviewProgress() {
  const progressTimers: number[] = [];
  const reviewProgress = ref({
    active: false,
    title: "准备审查",
    current: "upload",
    percent: 0,
    steps: initialSteps.map((step) => ({ ...step })),
  });

  function resetProgress() {
    clearProgressTimers();
    reviewProgress.value = {
      active: false,
      title: "准备审查",
      current: "upload",
      percent: 0,
      steps: reviewProgress.value.steps.map((step) => ({ ...step, done: false })),
    };
  }

  function startReviewProgress(mode: ReviewProgressMode) {
    clearProgressTimers();
    setProgress("upload", 8, mode === "job" ? "正在提交后台审查任务" : "正在上传合同");
    progressTimers.push(window.setTimeout(() => setProgress("parse", 26, "正在解析合同条款"), 350));
    progressTimers.push(window.setTimeout(() => setProgress("rules", 48, "正在执行规则检测"), 900));
    progressTimers.push(window.setTimeout(() => setProgress("llm", 72, "正在执行 AI 初审"), 1500));
    progressTimers.push(window.setTimeout(() => setProgress("report", 88, "正在生成审查报告"), 2400));
  }

  function setProgress(current: string, percent: number, title: string) {
    reviewProgress.value = {
      active: true,
      title,
      current,
      percent,
      steps: reviewProgress.value.steps.map((step) => ({
        ...step,
        done: progressOrder(step.key) < progressOrder(current),
      })),
    };
  }

  function finishProgress(title = "审查完成") {
    reviewProgress.value = {
      active: true,
      title,
      current: "report",
      percent: 100,
      steps: reviewProgress.value.steps.map((step) => ({ ...step, done: true })),
    };
    // 收尾 timer 必须登记:否则 1.2s 内发起下一次审查时,旧 timer 不会被
    // startReviewProgress 清掉,会把新进度条清零;组件卸载时也无法回收。
    progressTimers.push(window.setTimeout(resetProgress, 1200));
  }

  function clearProgressTimers() {
    while (progressTimers.length) {
      const timer = progressTimers.pop();
      if (timer !== undefined) window.clearTimeout(timer);
    }
  }

  onUnmounted(clearProgressTimers);

  return {
    reviewProgress,
    resetProgress,
    startReviewProgress,
    setProgress,
    finishProgress,
  };
}

function progressOrder(key: string): number {
  return ["upload", "parse", "rules", "llm", "report"].indexOf(key);
}
