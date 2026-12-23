/** 顶部菜单当前该亮哪一项。量化策略是财务筛选的一个页签，单独占一个入口；个股页归在财务筛选。 */
export function navKey(path: string, search: string): string {
  const head = path.split("/")[1] ?? "";
  if (head === "screen") return new URLSearchParams(search).get("tab") === "quant" ? "quant" : "screen";
  if (head === "stock") return "screen";
  return head || "home";
}
