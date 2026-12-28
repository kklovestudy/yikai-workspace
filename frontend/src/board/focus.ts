/** 滚到某张图，并让它的边框亮一下，一眼看出跳到了哪张。 */
export function focusPanel(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  // 目标在收起的分组里时先展开
  for (let p = el.parentElement; p; p = p.parentElement) if (p instanceof HTMLDetailsElement) p.open = true;
  el.scrollIntoView({ behavior: "smooth" });
  el.classList.remove("flash");
  void el.offsetWidth; // 连续点同一张时重新播放
  el.classList.add("flash");
  window.setTimeout(() => el.classList.remove("flash"), 1500);
}
