import { useEffect, useState } from "react";

/** 值停下来 150 毫秒才更新：按住方向键连续换股时不逐只取数。 */
export function useSettled<T>(value: T): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), 150);
    return () => window.clearTimeout(t);
  }, [value]);
  return v;
}
